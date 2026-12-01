"""Versioned CSV contract shared by the updater and the static catalogue."""
import csv
import io
import json
import re
from datetime import datetime

FIELDS = ('prices.0', 'prices.1', 'prices.2', 'garage', 'date', 'stage', 'expenses')
VALUE_COLUMNS = ('studio_usd', 'one_bed_usd', 'two_bed_usd', 'garage_usd', 'delivery', 'stage', 'expenses')
HEADERS = ['schema_version', 'version', 'snapshot_created_at', 'id', 'name'] + list(VALUE_COLUMNS)
for _field in FIELDS:
    HEADERS += [_field.replace('.', '_') + '_' + suffix for suffix in ('status', 'checked_at', 'attempted_at')]
HEADERS += ['source_url', 'source_list_date', 'availability_total', 'availability_status', 'availability_checked_at', 'last_attempt_at', 'refresh_status', 'refresh_message']

def field_value(project, field):
    return project['prices'][int(field[-1])] if field.startswith('prices.') else project.get(field)

def iso_date(value):
    if not value:
        return ''
    try:
        if re.fullmatch(r'\d{2}\.\d{2}\.\d{4}', value):
            return datetime.strptime(value, '%d.%m.%Y').strftime('%Y-%m-%dT00:00:00Z')
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            return datetime.strptime(value, '%Y-%m-%d').strftime('%Y-%m-%dT00:00:00Z')
        datetime.fromisoformat(value.replace('Z', '+00:00'))
        return value
    except (ValueError, TypeError):
        raise ValueError('Некорректная дата в CSV: ' + str(value))

def dumps(projects, meta):
    buffer = io.StringIO(newline='')
    writer = csv.DictWriter(buffer, fieldnames=HEADERS, lineterminator='\r\n')
    writer.writeheader()
    for p in projects:
        state = p.get('refreshState', {})
        row = dict(schema_version='1', version=meta['version'], snapshot_created_at=meta['snapshotCreatedAt'],
                   id=p['id'], name=p['name'], source_url=p['links'][0]['url'],
                   last_attempt_at=state.get('attemptedAt', p.get('refreshedAt', '')),
                   refresh_status=state.get('status', 'baseline'), refresh_message=state.get('message', ''),
                   source_list_date=state.get('sourceListDate', ''), availability_total=p.get('availability', {}).get('availableTotal'),
                   availability_status=p.get('availability', {}).get('status', 'unknown'),
                   availability_checked_at=p.get('availability', {}).get('checkedAt', ''))
        for field, column in zip(FIELDS, VALUE_COLUMNS):
            value = field_value(p, field)
            row[column] = '' if value is None else value
            check = p.get('fieldChecks', {}).get(field, {})
            prefix = field.replace('.', '_')
            row[prefix + '_status'] = check.get('status', 'retained')
            row[prefix + '_checked_at'] = iso_date(check.get('checkedAt', p.get('checked', '')))
            row[prefix + '_attempted_at'] = iso_date(check.get('attemptedAt', ''))
        # All source text is inert in HTML and must also stay inert when opened in Excel.
        for k, v in row.items():
            if isinstance(v, str) and v[:1] in ('=', '+', '@', '\t', '\r'):
                row[k] = "'" + v
        writer.writerow(row)
    return '\ufeff' + buffer.getvalue()

def loads(text, baseline, *, allow_subset=False):
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff'), newline=''))
    if reader.fieldnames != HEADERS:
        raise ValueError('Столбцы CSV не совпадают со схемой 1. Используйте файл, созданный update_data.py.')
    rows = list(reader)
    # Historical snapshots may predate additions to the catalogue. The default
    # still requires a complete current snapshot, so a truncated upload fails.
    if not rows or len(rows) > len(baseline) or (not allow_subset and len(rows) != len(baseline)):
        raise ValueError('Количество проектов в CSV не совпадает с каталогом.')
    expected = {p['id']: p for p in baseline}
    seen = set()
    out = []
    meta = None
    for row in rows:
        if None in row or any(v is None for v in row.values()):
            raise ValueError('Повреждённая строка CSV.')
        if row['schema_version'] != '1':
            raise ValueError('Неизвестная версия схемы CSV.')
        pid = int(row['id'])
        if pid not in expected or pid in seen:
            raise ValueError('Неизвестный или повторный ID проекта.')
        seen.add(pid)
        p = json.loads(json.dumps(expected[pid], ensure_ascii=False))
        if row['name'] != p['name'] or row['source_url'] != p['links'][0]['url']:
            raise ValueError('Название или источник проекта не совпадает с каталогом.')
        current_meta = {'version': row['version'], 'snapshotCreatedAt': iso_date(row['snapshot_created_at']), 'schemaVersion': 1}
        if not current_meta['version'] or (meta and meta != current_meta):
            raise ValueError('В CSV смешаны разные версии данных.')
        meta = current_meta
        p['fieldChecks'] = {}
        for field, column in zip(FIELDS, VALUE_COLUMNS):
            v = row[column]
            if field.startswith('prices.') or field == 'garage':
                if v and not re.fullmatch(r'\d{1,8}(?:\.\d{1,2})?', v):
                    raise ValueError('Цена должна быть числом USD без разделителей тысяч.')
                value = float(v) if v else (None if field == 'garage' else 0)
                if isinstance(value, float) and value.is_integer():
                    value = int(value)
                if value is not None and not 0 <= value <= 10000000:
                    raise ValueError('Цена выходит за допустимые пределы.')
            else:
                value = v
                if len(value) > 500:
                    raise ValueError('Слишком длинное текстовое поле.')
            if field == 'date' and value and not re.fullmatch(r'(?:0[1-9]|1[0-2])\.20\d{2}', value):
                raise ValueError('Срок сдачи должен иметь формат ММ.ГГГГ.')
            prefix = field.replace('.', '_')
            status = row[prefix + '_status']
            if status not in ('confirmed', 'retained', 'unavailable'):
                raise ValueError('Неизвестный статус проверки поля.')
            p['fieldChecks'][field] = dict(status=status, checkedAt=iso_date(row[prefix + '_checked_at']),
                                          attemptedAt=iso_date(row[prefix + '_attempted_at']), source=row['source_url'])
            if field.startswith('prices.'):
                p['prices'][int(field[-1])] = value
            else:
                p[field] = value
        if row['refresh_status'] not in ('baseline', 'ok', 'partial', 'error'):
            raise ValueError('Неизвестный статус обновления.')
        p['refreshState'] = dict(status=row['refresh_status'], message=row['refresh_message'][:2000], attemptedAt=iso_date(row['last_attempt_at']), sourceListDate=row['source_list_date'][:100])
        if row['availability_total'] and not re.fullmatch(r'\d{1,5}', row['availability_total']):
            raise ValueError('Неверное количество доступных квартир.')
        if row['availability_status'] not in ('confirmed', 'retained', 'unknown'):
            raise ValueError('Неизвестный статус количества квартир.')
        p['availability'] = dict(availableTotal=int(row['availability_total']) if row['availability_total'] else None, status=row['availability_status'], checkedAt=iso_date(row['availability_checked_at']), source=row['source_url'])
        p['garageVerified'] = p['fieldChecks']['garage']['status'] == 'confirmed'
        p['dateVerified'] = p['fieldChecks']['date']['status'] == 'confirmed'
        out.append(p)
    return out, meta
