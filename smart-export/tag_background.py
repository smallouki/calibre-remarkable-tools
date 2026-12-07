"""Opt-in, additive background tag reconciliation for confirmed links."""
from datetime import datetime
import json
from pathlib import Path
from uuid import UUID, uuid4

from calibre.gui2 import Dispatcher, error_dialog, info_dialog
from calibre.gui2.threaded_jobs import ThreadedJob
from calibre.utils.config import config_dir

from .background_sync import CLOUD_SETTINGS, _atomic_json, _read_mapping
from .config import PREFERENCES, cloud_adapter_executable, resolve_cloud_folder_id
from .core.tag_apply import cloud_batch, complete_tag_batch
from .core.tag_preview import initial_tag_preview


def reconcile_tags(database, mapping, inventory, adapter, baseline, state_path):
    """Apply safe additions and persist a report for unresolved changes."""
    report_dir = state_path.parent / 'reports'
    run_id = str(uuid4())
    report = {
        'schema_version': 1,
        'run_id': run_id,
        'library_id': str(database.library_id),
        'folder_id': mapping['folder_id'],
        'started_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'applied': 0,
        'calibre_tags_added': 0,
        'cloud_tags_added': 0,
        'skipped': [],
        'review': [],
    }
    links = []
    for link in mapping.get('links', ()):
        saved = baseline.get(link['cloud_id'])
        if not saved or saved.get('book_uuid') != link.get('book_uuid'):
            report['skipped'].append({
                'cloud_id': link['cloud_id'], 'title': link.get('cloud_name'),
                'reason': 'Kein bestätigter gemeinsamer Tag-Ausgangsstand; zuerst „Abgleich prüfen“ manuell anwenden.',
            })
        else:
            links.append(link)

    if links:
        scoped_mapping = dict(mapping, links=links)
        rows = initial_tag_preview(database, scoped_mapping, inventory, baseline,
                                   require_body_hash=False)
        valid = []
        for row in rows:
            if row['plan'] is None:
                report['skipped'].append({'title': row['title'], 'reason': row['issue']})
                continue
            plan = row['plan']
            for tag in plan.removed_in_calibre:
                report['review'].append({'title': row['title'], 'tag': tag,
                                         'reason': 'In Calibre entfernt; keine automatische Löschung auf reMarkable.'})
            for tag in plan.removed_in_cloud:
                report['review'].append({'title': row['title'], 'tag': tag,
                                         'reason': 'Auf reMarkable entfernt; keine automatische Löschung in Calibre.'})
            for tag in plan.unsupported_in_calibre:
                report['review'].append({'title': row['title'], 'tag': tag,
                                         'reason': 'Tag kann nicht als Calibre-Tag übernommen werden.'})
            for tag in plan.unsupported_in_cloud:
                report['review'].append({'title': row['title'], 'tag': tag,
                                         'reason': 'Tag wird von reMarkable nicht unterstützt.'})
            valid.append(row)
        if valid:
            request = cloud_batch(database, valid)
            receipt = adapter.apply_tag_plan(request)
            updated, changed = complete_tag_batch(database, valid, receipt, baseline)
            if updated != baseline:
                _atomic_json(state_path, updated)
            report['applied'] = len(valid)
            report['calibre_tags_added'] = len(changed)
            report['cloud_tags_added'] = sum(len(row['plan'].to_cloud) for row in valid)
            report['changed_book_ids'] = changed
    report['completed_at'] = datetime.now().astimezone().isoformat(timespec='seconds')
    report_path = report_dir / f'{run_id}.tag-sync.json'
    report['report_path'] = str(report_path)
    _atomic_json(report_path, report)
    return report


def start_background_tag_sync(gui, force=False):
    """Start a visible Calibre job. The setting is deliberately opt-in."""
    if not force and not PREFERENCES.get('auto_tag_sync', False):
        return
    try:
        folder = resolve_cloud_folder_id(PREFERENCES.get('cloud_folder_id'), CLOUD_SETTINGS.get('folder_id'))
        executable = cloud_adapter_executable()
        if executable is None:
            raise ValueError('Der Cloud-Adapter ist im installierten reMarkable-Cloud-Plugin nicht verfügbar.')
        database, mapping, _ = _read_mapping(gui, folder)
        library_id = str(database.library_id)
        state_path = (Path(config_dir) / 'plugins' / 'remarkable-tag-state'
                      / str(UUID(library_id)) / f'{folder}.json')
        baseline = json.loads(state_path.read_text(encoding='utf-8')) if state_path.is_file() else {}
    except (OSError, ValueError, TypeError, KeyError) as error:
        error_dialog(gui, 'Automatischer Tag-Abgleich', str(error), show=True)
        return

    def work(**_job_context):
        from calibre_plugins.remarkable_cloud_driver import CloudAdapter
        from calibre.customize.ui import initialized_plugins
        adapter = CloudAdapter(str(executable), folder)
        eligible = any(
            baseline.get(link['cloud_id'], {}).get('book_uuid') == link.get('book_uuid')
            for link in mapping.get('links', ())
        )
        if not eligible:
            report = reconcile_tags(database, mapping, None, adapter, baseline, state_path)
            report['library_id'] = library_id
            return report
        driver = next((plugin for plugin in initialized_plugins()
                       if plugin.name == 'reMarkable Cloud'), None)
        inventory = driver.load_inventory_job(adapter) if driver else adapter.inventory()
        if (inventory.get('schema_version') != 1 or inventory.get('root_folder_id') != folder
                or inventory.get('unreadable_count') != 0 or inventory.get('unknown_scope_count') != 0):
            raise ValueError('Cloud-Inventar ist unvollständig; Tag-Abgleich wurde ausgelassen.')
        report = reconcile_tags(database, mapping, inventory, adapter, baseline, state_path)
        report['library_id'] = library_id
        return report

    def finished(job):
        if job.failed:
            return error_dialog(gui, 'Automatischer Tag-Abgleich fehlgeschlagen',
                                str(job.exception or job.details), show=True)
        report = job.result
        if str(gui.current_db.new_api.library_id) != report['library_id']:
            return error_dialog(gui, 'Automatischer Tag-Abgleich',
                                'Die Calibre-Bibliothek wurde während des Auftrags gewechselt.', show=True)
        changed = report.get('changed_book_ids', ())
        if changed:
            gui.library_view.model().refresh_ids(changed)
        message = (f'{report["applied"]} Zuordnungen geprüft; '
                   f'{report["calibre_tags_added"]} Calibre-Bücher aktualisiert; '
                   f'{report["cloud_tags_added"]} Cloud-Tags ergänzt. '
                   f'{len(report["review"])} Punkte zur Prüfung, {len(report["skipped"])} Zuordnungen ausgelassen.\n'
                   f'Bericht: {report["report_path"]}')
        info_dialog(gui, 'Automatischer Tag-Abgleich', message, show=True)

    job = ThreadedJob('reMarkable Cloud', 'reMarkable Cloud: Tags automatisch abgleichen',
                      work, (), {}, callback=Dispatcher(finished, parent=gui))
    gui.device_manager.job_manager.run_threaded_job(job)
