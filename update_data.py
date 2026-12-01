"""Run locally, then upload the produced projects.csv to data/projects.csv on GitHub."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
import sys
import uuid
import shutil

from csv_data import loads, dumps
from refresh_sources import refresh_projects

ROOT = Path(__file__).resolve().parent

def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description='Проверить источники и создать новую версию CSV для GitHub Pages.')
    parser.add_argument('--source', type=Path, default=ROOT / 'data/projects.csv', help='Предыдущая версия CSV')
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'updates', help='Папка для новых версий')
    args = parser.parse_args()
    try:
        baseline = json.loads((ROOT / 'projects.json').read_text(encoding='utf-8'))
        projects, previous_meta = loads(args.source.read_text(encoding='utf-8-sig'), baseline, allow_subset=True)
        existing_ids = {p['id'] for p in projects}
        projects.extend(json.loads(json.dumps(p, ensure_ascii=False)) for p in baseline if p['id'] not in existing_ids)
        print('Источник:', args.source)
        print('Проверяю', len(projects), 'проектов. Исходные файлы сохраняются без изменений.')
        result = refresh_projects(projects)
        report = result['report']
        now = datetime.now(timezone.utc)
        version = now.strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:6]
        meta = dict(schemaVersion=1, version=version, snapshotCreatedAt=now.isoformat().replace('+00:00', 'Z'), previousVersion=previous_meta['version'])
        destination = args.output_dir / version
        destination.mkdir(parents=True, exist_ok=False)
        (destination / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        (destination / 'version.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
        for item in report.get('results', []):
            print(str(item.get('id', '?')).rjust(2), item.get('status', ''), item.get('message', ''))
        if report['succeeded'] == 0:
            print('\nНи один источник не прошёл проверку. CSV не создан. Отчёт:', destination / 'report.json')
            return 1
        data_dir = destination / 'data'
        data_dir.mkdir()
        history_dir = data_dir / 'snapshots'
        history_dir.mkdir()
        # Carry forward the source bundle's history. A partial upload must not erase old snapshots.
        prior_data_dir = args.source.resolve().parent
        manifest_path = prior_data_dir / 'snapshots.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.exists() else {'schemaVersion': 1, 'snapshots': []}
        if manifest.get('schemaVersion') != 1 or not isinstance(manifest.get('snapshots'), list):
            raise ValueError('Неизвестный формат списка снапшотов.')
        for entry in manifest['snapshots']:
            relative = Path(entry['url'])
            if relative.is_absolute() or '..' in relative.parts or relative.parts[:1] != ('snapshots',):
                raise ValueError('Некорректный путь в истории снапшотов.')
            source_csv = prior_data_dir / relative
            old_projects, old_meta = loads(source_csv.read_text(encoding='utf-8-sig'), baseline, allow_subset=True)
            if old_meta['version'] != entry['version']:
                raise ValueError('Версия снапшота не совпадает с историей.')
            shutil.copyfile(source_csv, data_dir / relative)
        # Also retain the exact source version when it was not yet registered.
        versions = {entry['version'] for entry in manifest['snapshots']}
        if previous_meta['version'] not in versions:
            old_name = 'snapshots/' + previous_meta['version'] + '.csv'
            if not all(c.isalnum() or c in '-_' for c in previous_meta['version']):
                raise ValueError('Некорректное имя предыдущей версии.')
            shutil.copyfile(args.source, data_dir / old_name)
            manifest['snapshots'].append(dict(version=previous_meta['version'], createdAt=previous_meta['snapshotCreatedAt'], url=old_name))
        csv_text = dumps(result['projects'], meta)
        (data_dir / 'projects.csv').write_text(csv_text, encoding='utf-8', newline='')
        snapshot_relative = 'snapshots/' + version + '.csv'
        (data_dir / snapshot_relative).write_text(csv_text, encoding='utf-8', newline='')
        manifest['snapshots'].append(dict(version=version, createdAt=meta['snapshotCreatedAt'], url=snapshot_relative))
        manifest['snapshots'].sort(key=lambda s: s['createdAt'])
        (data_dir / 'snapshots.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        changes = [f"Проект {r['id']}: {c['field']}: {c.get('before')} -> {c.get('after')}"
                   for r in report.get('results', []) for c in r.get('changes', [])]
        (destination / 'changes.txt').write_text('\n'.join(changes) or 'Изменений значений не обнаружено. Обновлены результаты проверки.', encoding='utf-8')
        print('\nПроверены:', report['succeeded'], '/ Ошибки:', report['failed'], '/ Изменены:', report['changed'])
        print('Новая папка данных:', data_dir)
        print('Загрузите её содержимое в папку data в GitHub: projects.csv, snapshots.json и snapshots/*.csv.')
        print('Сохраните эту же папку data рядом с локальным скриптом для следующего обновления.')
        print('Перед заменой посмотрите changes.txt и report.json. Старые версии находятся в updates и в истории GitHub.')
        return 0
    except (OSError, ValueError, KeyError) as error:
        print('Не удалось обновить данные:', error, file=sys.stderr)
        return 1

if __name__ == '__main__':
    raise SystemExit(main())
