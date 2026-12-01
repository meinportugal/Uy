"""Conservative public-source refresh. Standard library only, no storage side effects.

Only fixed PROP pages, the INGAR Agora page and allowlisted Mamba project pages are read.
The multi-project OX homepage requires manual review and is never price-parsed.
Missing/unrecognized fields retain the previous value with its own evidence date.
Tax status and ANV evidence are deliberately never modified by this reader.
"""
from __future__ import annotations

import copy
import datetime as dt
import html as html_lib
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

MAX_BYTES = 2_500_000
TIMEOUT_SECONDS = 22
MONTHS = dict(zip('enero febrero marzo abril mayo junio julio agosto setiembre octubre noviembre diciembre'.split(), [f'{i:02}' for i in range(1, 13)]))
MONTHS['septiembre'] = '09'
ALIASES = {'nostrum-uruguay': ['Nostrum Uruguay'], 'rosso': ['Rosso'], 'gala-beat': ['Gala Rock'], 'br-2158': ['BR2158', 'BR 2158']}
FIELDS = ('prices.0', 'prices.1', 'prices.2', 'garage', 'date', 'stage', 'expenses')
MONEY = r'(?:\d{1,3}(?:[., \u00a0]\d{3})+(?:[.,]\d{1,2})?|\d{4,9}(?:[.,]\d{1,2})?|\d{1,3}(?:[.,]\d{1,2})?)'
OX_MANUAL_MESSAGE = 'Для OX требуется ручная проверка: общий сайт содержит несколько проектов; цены и сроки автоматически не сопоставляются'
BR_MANUAL_URL = 'https://www.delrey.com.uy/d/93749-BR2158-en-Cord%C3%B3n'
BR_MANUAL_MESSAGE = 'BR2158: цены квартир опубликованы в отдельных объявлениях; требуется ручная сверка'


def now_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def normalize(text):
    import unicodedata
    text = ''.join(c for c in unicodedata.normalize('NFD', str(text or '')) if unicodedata.category(c) != 'Mn')
    return re.sub(r'[^a-z0-9]+', ' ', text.lower()).strip()


def visible_text(html):
    text = re.sub(r'<!--.*?-->', ' ', html, flags=re.S)
    text = re.sub(r'<(script|style|nav|footer)\b[^>]*>.*?</\1\s*>', ' ', text, flags=re.I | re.S)
    return re.sub(r'\s+', ' ', html_lib.unescape(re.sub(r'<[^>]*>', ' ', text))).strip()


def attribute(tag, name):
    match = re.search(r'\b' + re.escape(name) + r'\s*=\s*(["\'])(.*?)\1', tag, re.I | re.S)
    return html_lib.unescape(match[2]) if match else None


def canonical_url(url):
    p = urllib.parse.urlsplit(url)
    return f'{p.scheme}://{p.netloc}{p.path.rstrip("/")}'


def source_url(project):
    raw = project.get('links', [{}])[0].get('url', '')
    p = urllib.parse.urlsplit(raw)
    allowed = (p.hostname == 'prop.com.uy' and re.fullmatch(r'/proyectos/[a-z0-9-]+/?', p.path)) or (p.hostname == 'ingar.com.uy' and p.path.rstrip('/') == '/proyecto/agora-constituyente') or (p.hostname == 'www.mambapropiedades.uy' and p.path.rstrip('/') in ('/obra-nueva/city-garden', '/obra-nueva/br-2158')) or (p.hostname == 'oxdesarrollos.uy' and p.path in ('', '/')) or raw == BR_MANUAL_URL
    if not (p.scheme == 'https' and not p.username and not p.password and not p.query and not p.fragment and p.port in (None, 443) and allowed):
        raise ValueError('Источник отсутствует в разрешённом списке')
    return raw


def parse_money(token):
    text = re.sub(r'[\s\u00a0\u202f]', '', str(token).strip())
    if not re.fullmatch(r'\d+(?:[.,]\d+)*', text):
        return None
    if '.' in text and ',' in text:
        decimal = '.' if text.rfind('.') > text.rfind(',') else ','
        other = ',' if decimal == '.' else '.'
        if not re.fullmatch(r'\d{1,3}(?:' + re.escape(other) + r'\d{3})+' + re.escape(decimal) + r'\d{1,2}', text):
            return None
        text = text.replace(other, '').replace(decimal, '.')
    elif '.' in text or ',' in text:
        separator = '.' if '.' in text else ','
        groups = text.split(separator)
        if len(groups) == 2 and len(groups[1]) <= 2:
            text = groups[0] + '.' + groups[1]
        elif len(groups[0]) <= 3 and all(len(g) == 3 for g in groups[1:]):
            text = ''.join(groups)
        else:
            return None
    value = round(float(text), 2)
    return int(value) if value.is_integer() else value


def amounts(text, prefix=''):
    pattern = prefix + r'\s*(?:USD|U\$S|US\$)\s*(' + MONEY + r')(?![\d.,])'
    return [v for m in re.finditer(pattern, text, re.I) if (v := parse_money(m[1])) is not None]


def one_value(values, label):
    unique = set(values)
    if len(unique) > 1:
        raise ValueError('Неоднозначные значения поля «' + label + '»')
    return next(iter(unique)) if unique else None


def value_at(project, field):
    return project.get('prices', [0, 0, 0])[int(field[-1])] if field.startswith('prices.') else project.get(field)


def previous_date(project, field):
    check = project.get('fieldChecks', {}).get(field, {})
    value = check.get('checkedAt') or project.get('checked')
    if value and re.fullmatch(r'\d{2}\.\d{2}\.\d{4}', value):
        return dt.datetime.strptime(value, '%d.%m.%Y').date().isoformat()
    return value


def available_count(html, primary, project, url):
    """Only explicit project-level availability, never planned homes or priced types."""
    values = []
    # These two labels explicitly identify a current total, unlike typology headers.
    for pattern in (r'\bDisponibles hoy\s*:?\s*(\d{1,4})\b', r'(?<![\d.,])(\d{1,4})\s+disponibles hoy\b'):
        values.extend(int(m[1]) for m in re.finditer(pattern, primary, re.I))
    if urllib.parse.urlsplit(url).hostname == 'www.mambapropiedades.uy':
        # Mamba's project hero explicitly labels the total. Unit-table rows and
        # numberOfAccommodationUnits are not reliable inventory totals.
        hero = re.split(r'\bDescripci[oó]n\b', primary, maxsplit=1, flags=re.I)[0]
        values.extend(int(m[1]) for m in re.finditer(r'(?<![\d.,])(\d{1,4})\s+unidades disponibles\b', hero, re.I))
    accepted = {normalize(v) for v in [project['name'], *ALIASES.get(project['slug'], [])]}
    for match in re.finditer(r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script\s*>', html, re.I | re.S):
        try:
            data = json.loads(match[1])
        except (ValueError, TypeError):
            continue
        for item in (data if isinstance(data, list) else [data]):
            if not isinstance(item, dict) or item.get('@type') != 'ApartmentComplex':
                continue
            if normalize(item.get('name')) not in accepted or canonical_url(item.get('url', '')) != canonical_url(url):
                continue
            count = item.get('numberOfAvailableAccommodationUnits')
            if isinstance(count, int) and not isinstance(count, bool) and 0 <= count <= 10000:
                values.append(count)
    if not values or len(set(values)) != 1:
        return None
    return values[0]


def apply_availability(project, available, checked_at, url):
    if available is not None:
        previous = project.get('availability', {}).get('availableTotal')
        project['availability'] = {'availableTotal': available, 'status': 'confirmed', 'checkedAt': checked_at, 'attemptedAt': checked_at, 'source': url}
        return {'field': 'availability.availableTotal', 'before': previous, 'after': available} if previous != available else None
    prior = project.get('availability') or {}
    if isinstance(prior.get('availableTotal'), int) and not isinstance(prior.get('availableTotal'), bool):
        project['availability'] = {**prior, 'status': 'retained', 'attemptedAt': checked_at, 'message': 'Актуальное количество доступных квартир не опубликовано; предыдущее число сохранено с прежней датой'}
    else:
        project['availability'] = {'availableTotal': None, 'status': 'unknown', 'checkedAt': None, 'attemptedAt': checked_at, 'source': url, 'message': 'Источник не публикует распознаваемое общее количество доступных квартир'}
    return None


def parse_project(html, project, *, url=None, checked_at=None):
    """Return validated field proposals; never mutate project or write files."""
    url = url or source_url(project)
    checked_at = checked_at or now_iso()
    if urllib.parse.urlsplit(url).hostname == 'oxdesarrollos.uy':
        raise ValueError(OX_MANUAL_MESSAGE)
    if url == BR_MANUAL_URL:
        raise ValueError(BR_MANUAL_MESSAGE)
    if not isinstance(html, str) or not 100 <= len(html) <= MAX_BYTES:
        raise ValueError('Ответ не похож на страницу проекта или слишком велик')
    titles = [visible_text(m[1]) for m in re.finditer(r'<h1\b[^>]*>(.*?)</h1\s*>', html, re.I | re.S)]
    accepted = {normalize(v) for v in [project['name'], *ALIASES.get(project['slug'], [])]}
    if len(titles) != 1 or normalize(titles[0]) not in accepted:
        raise ValueError('Название проекта не совпало; данные сохранены без изменений')
    tags = re.findall(r'<link\b[^>]*>', html, re.I | re.S)
    canonical = next((attribute(tag, 'href') for tag in tags if (attribute(tag, 'rel') or '').lower() == 'canonical'), None)
    if not canonical or canonical_url(canonical) != canonical_url(url):
        raise ValueError('Страница перенаправлена либо canonical не совпал')
    text = visible_text(html)
    primary = re.split(r'Proyectos similares|Proyectos que te pueden|Proyectos relacionados', text, flags=re.I)[0]
    head = primary[:primary.index('Quiero más información')] if 'Quiero más información' in primary else primary[:1800]
    if re.search(r'just a moment|verify you are human|access denied|attention required|checking your browser', head, re.I):
        raise ValueError('Источник вернул проверку доступа')
    inquiry_only = bool(re.search(r'Precios?\s*(?:desde\s*)?A consultar', head, re.I))
    if not re.search(r'USD|U\$S|US\$', primary) and not inquiry_only:
        raise ValueError('На странице нет распознаваемых цен в USD')
    proposals, warnings = {}, []

    def put(field, value, minimum=None, maximum=None):
        if field == 'expenses' and normalize(value_at(project, field)) == normalize(value):
            value = value_at(project, field)
        if isinstance(value, (int, float)):
            if not minimum <= value <= maximum:
                warnings.append('Значение ' + field + ' вне допустимого диапазона')
                return
            old = value_at(project, field)
            if old and (value < old * .5 or value > old * 2):
                warnings.append('Резкое изменение ' + field + ' требует ручной проверки')
                return
        proposals[field] = value

    if urllib.parse.urlsplit(url).hostname == 'prop.com.uy':
        match = re.search(r'<section\b[^>]*\bid=["\'](?:unidades|precios)["\'][^>]*>(.*?)</section\s*>', html, re.I | re.S)
        section = visible_text(match[1]) if match else primary
        for i, label in enumerate(['Monoambiente', '1 dormitorio', '2 dormitorios']):
            value = one_value(amounts(section, label + r'\s+desde'), 'prices.' + str(i))
            if value is not None:
                put('prices.' + str(i), value, 25000, 5_000_000)
        garage = one_value(amounts(section, r'(?:Garaje(?: simple)?|Cochera)\s+desde'), 'garage')
        if garage is not None:
            put('garage', garage, 1000, 150000)
    elif urllib.parse.urlsplit(url).hostname == 'ingar.com.uy':
        # Aggregate lowPrice may include another typology. Read available apartment rows only.
        values = [[], [], []]
        for row in re.finditer(r'<tr\b[^>]*>(.*?)</tr\s*>', html, re.I | re.S):
            labels = [html_lib.unescape(m[2]) for m in re.finditer(r'\baria-label\s*=\s*(["\'])(.*?)\1', row[1], re.I | re.S)]
            row_text = ' '.join(labels) + ' ' + visible_text(row[1])
            if not re.search('disponible', row_text, re.I) or re.search(r'no disponible|reservad[oa]|vendid[oa]', row_text, re.I):
                continue
            typology = 2 if re.search(r'\b2 dormitorios?\b', row_text, re.I) else 1 if re.search(r'\b1 dormitorio\b', row_text, re.I) else 0 if re.search('monoambiente', row_text, re.I) else None
            if typology is not None:
                values[typology].extend(amounts(row_text))
        for i, value_list in enumerate(values):
            if value_list:
                put('prices.' + str(i), min(value_list), 25000, 5_000_000)
        if not any(values):
            warnings.append('Таблица доступных квартир не распознана; старые цены сохранены')
    elif urllib.parse.urlsplit(url).hostname == 'www.mambapropiedades.uy':
        found_table = False
        for table in re.finditer(r'<table\b[^>]*>(.*?)</table\s*>', html, re.I | re.S):
            headers = [normalize(visible_text(m[1])) for m in re.finditer(r'<th\b[^>]*>(.*?)</th\s*>', table[1], re.I | re.S)]
            if headers.count('al contado desde') != 1 or headers.count('tipo') != 1:
                continue
            found_table = True
            cash_column, type_column = headers.index('al contado desde'), headers.index('tipo')
            quoted = [[], [], []]
            for row in re.finditer(r'<tr\b[^>]*>(.*?)</tr\s*>', table[1], re.I | re.S):
                cells = [visible_text(m[1]) for m in re.finditer(r'<td\b[^>]*>(.*?)</td\s*>', row[1], re.I | re.S)]
                if len(cells) != len(headers):
                    continue
                row_type = normalize(cells[type_column])
                typology = {'monoambiente': 0, '1 dormitorio': 1, '2 dormitorios': 2}.get(row_type)
                if typology is not None:
                    quoted[typology].extend(amounts(cells[cash_column]))
            for i, values in enumerate(quoted):
                if values:
                    put('prices.' + str(i), min(values), 25000, 5_000_000)
        if not found_table:
            warnings.append('Таблица с колонкой Al contado desde не распознана; старые цены сохранены')
    delivery_text = primary if urllib.parse.urlsplit(url).hostname == 'www.mambapropiedades.uy' else head
    dates = [MONTHS[normalize(m[1])] + '.' + m[2] for m in re.finditer(r'Entrega\s+([a-záéíóú]+)\s+(20\d{2})', delivery_text, re.I) if normalize(m[1]) in MONTHS]
    date = one_value(dates, 'date')
    if date:
        put('date', date)
    if re.search(r'100\s*%\s*vendido|totalmente vendido', head, re.I):
        put('stage', 'Распродан (по данным источника)')
    elif re.search(r'\bEn obra\b|En construcci[oó]n', head, re.I):
        put('stage', 'В строительстве (en obra)')
    elif re.search(r'\bEn pozo\b', head, re.I):
        put('stage', 'Предпродажа (en pozo)')
    elif re.search(r'\bA estrenar\b|Entrega Terminado', head, re.I):
        put('stage', 'Готов (a estrenar)')
    for label in re.finditer(r'Gastos de ocupaci[oó]n', primary, re.I):
        expense = re.match(r'Gastos de ocupaci[oó]n(?:\s+informados)?\s*:?\s*(.{0,150}?)(?=Honorarios|\bUbicaci[oó]n|La informaci[oó]n|$)', primary[label.start():], re.I)
        if expense:
            value = expense[1].strip()
            if re.match(r'Incluidos en el precio\b|Sin gastos|\d{1,2}(?:[.,]\d{1,2})?\s*%', value, re.I):
                put('expenses', re.sub(r'\s+(%)', r'\1', value).rstrip('. '))
                break
    inquiry_only = bool(re.search(r'Precios?\s*(?:desde\s*)?A consultar', head, re.I))
    if not any(k.startswith('prices.') for k in proposals) and not inquiry_only:
        raise ValueError('Не удалось однозначно определить цены по типам квартир')
    if inquiry_only:
        warnings.append('Цены основного источника — по запросу; отсутствие цены не означает отсутствие квартир')
    checks = {}
    for field in FIELDS:
        if field in proposals:
            checks[field] = {'status': 'confirmed', 'checkedAt': checked_at, 'attemptedAt': checked_at, 'source': url}
        else:
            old = value_at(project, field)
            checks[field] = {'status': 'retained' if old else 'unavailable', 'checkedAt': previous_date(project, field), 'attemptedAt': checked_at, 'source': url, 'message': 'Актуальное значение не опубликовано или не распознано; сохранено предыдущее' if old else 'Цена или значение не опубликованы; наличие не установлено'}
    count = available_count(html, primary, project, url)
    availability = {'availableTotal': count, 'status': 'confirmed', 'checkedAt': checked_at, 'source': url} if count is not None else None
    return {'proposals': proposals, 'fieldChecks': checks, 'warnings': warnings, 'sourceTitle': titles[0], 'sourceListDate': '2026-10' if re.search(r'lista de octubre de 2026', primary, re.I) else None, 'availability': availability}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_page(project):
    """HTTPS uses the platform's trusted certificate store; no disabled verification."""
    url = source_url(project)
    opener = urllib.request.build_opener(_NoRedirect())
    request = urllib.request.Request(url, headers={'User-Agent': 'UyCatalog/2.0 (personal public-property research)', 'Accept': 'text/html', 'Accept-Language': 'es-UY,es;q=0.9'})
    with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
        if canonical_url(response.url) != canonical_url(url):
            raise ValueError('Источник открыл другую страницу')
        content_type = response.headers.get('Content-Type', '')
        if not re.search(r'text/html|application/xhtml\+xml', content_type, re.I):
            raise ValueError('Источник вернул неожиданный тип документа')
        size = response.headers.get('Content-Length')
        if size and int(size) > MAX_BYTES:
            raise ValueError('Слишком большой ответ источника')
        body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise ValueError('Слишком большой ответ источника')
        return body.decode('utf-8-sig', errors='strict')


def refresh_projects(projects, progress_callback=None, *, fetcher=None, checked_at=None, concurrency=4):
    """Refresh immutable input in memory; returns {projects, report}. Never writes files."""
    checked_at = checked_at or now_iso()
    fetcher = fetcher or fetch_page
    updated = copy.deepcopy(projects)
    results = []

    def refresh_one(project):
        url = project.get('links', [{}])[0].get('url')
        try:
            url = source_url(project)
            if urllib.parse.urlsplit(url).hostname == 'oxdesarrollos.uy':
                raise ValueError(OX_MANUAL_MESSAGE)
            if url == BR_MANUAL_URL:
                raise ValueError(BR_MANUAL_MESSAGE)
            parsed = parse_project(fetcher(project), project, url=url, checked_at=checked_at)
            changes = []
            for field, value in parsed['proposals'].items():
                before = value_at(project, field)
                if before != value:
                    changes.append({'field': field, 'before': before, 'after': value})
                    if field.startswith('prices.'):
                        project['prices'][int(field[-1])] = value
                    else:
                        project[field] = value
            availability_change = apply_availability(project, parsed['availability']['availableTotal'] if parsed['availability'] else None, checked_at, url)
            if availability_change:
                changes.append(availability_change)
            project['fieldChecks'] = parsed['fieldChecks']
            project['garageVerified'] = parsed['fieldChecks']['garage']['status'] == 'confirmed'
            project['dateVerified'] = parsed['fieldChecks']['date']['status'] == 'confirmed'
            project['refreshedAt'] = checked_at
            project['commercialCheck'] = True
            # checked is an old snapshot date; do not make all other links/tax evidence appear refreshed.
            project['links'][0]['check'] = 'Основной источник прочитан ' + checked_at[:10]
            retained = [k for k, v in parsed['fieldChecks'].items() if v['status'] == 'retained']
            state = {'status': 'partial' if retained or parsed['warnings'] else 'ok', 'message': 'Источник прочитан; часть полей сохранена с предыдущими датами' if retained else 'Основные коммерческие данные проверены', 'attemptedAt': checked_at, 'source': url, 'retainedFields': retained, 'warnings': parsed['warnings']}
            if parsed['sourceListDate']:
                state['sourceListDate'] = parsed['sourceListDate']
            project['refreshState'] = state
            return {'id': project['id'], 'name': project['name'], **state, 'changes': changes}
        except Exception as error:
            message = 'Превышено время ожидания источника' if isinstance(error, (TimeoutError, socket.timeout)) else str(error)[:250]
            state = {'status': 'error', 'message': message, 'attemptedAt': checked_at, 'source': url}
            project['refreshState'] = state
            apply_availability(project, None, checked_at, url)
            # The last value's evidence remains; failed fetches have their own attemptedAt.
            for field in FIELDS:
                old_check = project.setdefault('fieldChecks', {}).get(field, {})
                project['fieldChecks'][field] = {**old_check, 'status': 'retained' if value_at(project, field) else 'unavailable', 'checkedAt': previous_date(project, field), 'attemptedAt': checked_at, 'source': old_check.get('source') or url, 'message': 'Источник не прочитан; последнее значение сохранено'}
            return {'id': project['id'], 'name': project['name'], **state, 'changes': []}

    with ThreadPoolExecutor(max_workers=max(1, min(6, concurrency))) as pool:
        futures = [pool.submit(refresh_one, project) for project in updated]
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            if progress_callback:
                progress_callback({'completed': len(results), 'total': len(updated), 'id': result['id']})
    results.sort(key=lambda result: result['id'])
    return {'projects': updated, 'report': {'checkedAt': checked_at, 'total': len(results), 'succeeded': sum(r['status'] != 'error' for r in results), 'failed': sum(r['status'] == 'error' for r in results), 'changed': sum(bool(r['changes']) for r in results), 'results': results}}
