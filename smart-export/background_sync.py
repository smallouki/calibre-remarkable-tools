"""Safe, job-managed Cloud-to-Calibre reconciliation for active EPUB/PDF documents."""
from datetime import datetime
import json
import hashlib
import os
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import UUID, uuid4

from calibre.customize.ui import initialized_plugins
from calibre.gui2 import Dispatcher, error_dialog, info_dialog
from calibre.gui2.threaded_jobs import ThreadedJob
from calibre.utils.config import JSONConfig, config_dir

from .config import PREFERENCES, cloud_adapter_executable, resolve_cloud_folder_id
from .core.cloud_book_sync import discover_exact_links
from .cloud_import import apply_cloud_imports, plan_cloud_imports

CLOUD_SETTINGS = JSONConfig('plugins/remarkable_cloud_driver')


def _read_mapping(gui, folder):
    database = gui.current_db.new_api
    saved = PREFERENCES.get('cloud_tag_mapping')
    source = Path(saved).expanduser() if saved else None
    if source is None or not source.is_file():
        raise ValueError('Bitte zuerst „Abgleich prüfen“ ausführen und einen Zuordnungsbericht speichern.')
    mapping = json.loads(source.read_text(encoding='utf-8'))
    library_id = str(database.library_id)
    if (mapping.get('schema_version') != 1 or mapping.get('folder_id') != folder
            or mapping.get('library_id') != library_id):
        raise ValueError('Buchzuordnung gehört zu einer anderen Bibliothek oder Cloud.')
    state = (Path(config_dir) / 'plugins' / 'remarkable-tag-state' / str(UUID(library_id))
             / f'{folder}.mapping.json')
    if state.is_file():
        mapping = json.loads(state.read_text(encoding='utf-8'))
    if (mapping.get('schema_version') != 1 or mapping.get('folder_id') != folder
            or mapping.get('library_id') != library_id):
        raise ValueError('Gespeicherte Buchzuordnung gehört zu einer anderen Bibliothek oder Cloud.')
    return database, mapping, state


def _atomic_json(path, payload):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.exists():
        backup = Path(str(path) + '.before-sync')
        if not backup.exists():
            with path.open('rb') as source, open(backup, 'xb', opener=lambda name, flags: os.open(name, flags, 0o600)) as target:
                target.write(source.read())
                target.flush()
                os.fsync(target.fileno())
    stream = NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False)
    staged = Path(stream.name)
    try:
        os.chmod(staged, 0o600)
        with stream:
            json.dump(payload, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def reconcile_cloud_books(database, mapping, inventory, adapter, mapping_state, max_bytes):
    """Import only safe plans; ambiguous documents remain in a durable report."""
    folder = mapping['folder_id']
    if (inventory.get('schema_version') != 1 or inventory.get('root_folder_id') != folder
            or inventory.get('unreadable_count') != 0 or inventory.get('unknown_scope_count') != 0):
        raise ValueError('Cloud-Inventar ist unvollständig oder gehört zu einem anderen Ordner.')
    mapping, exact_links = discover_exact_links(database, mapping, inventory)
    already_linked = {link['cloud_id'] for link in mapping.get('links', ())}
    pending = [row for row in inventory['documents']
               if row.get('scope') == 'active' and row.get('format') in {'epub', 'pdf'}
               and row.get('cloud_id') not in already_linked]
    unknown_sizes = [row['cloud_id'] for row in pending if row.get('size_bytes') is None]
    size_bytes = sum(int(row.get('size_bytes') or 0) for row in pending)
    report_dir = mapping_state.parent / f'{mapping_state.stem}-background-reports'
    run_id = str(uuid4())
    journal_path = report_dir / f'{run_id}.journal.json'
    report_path = report_dir / f'{run_id}.json'
    summary = {'library_id': mapping['library_id'], 'folder_id': folder,
               'run_id': run_id, 'started_at': datetime.now().astimezone().isoformat(timespec='seconds'),
               'pending': len(pending), 'bytes': size_bytes,
               'imported': 0, 'formats_added': 0, 'linked': 0,
               'review': [], 'skipped': [], 'limit_exceeded': False}
    if unknown_sizes or size_bytes > max_bytes:
        summary['limit_exceeded'] = True
        summary['message'] = (
            f'{len(unknown_sizes)} Buch/Bücher ohne bekannte Dateigröße; Download aus Sicherheitsgründen nicht gestartet.'
            if unknown_sizes else
            f'{size_bytes / 1024 / 1024:.0f} MiB offen; '
            f'Limit dieses Hintergrundlaufs: {max_bytes / 1024 / 1024:.0f} MiB.'
        )
        _atomic_json(report_path, summary)
        return mapping, summary, []

    if exact_links:
        _atomic_json(mapping_state, mapping)
    journal = {'schema_version': 1, 'library_id': mapping['library_id'], 'folder_id': folder,
               'run_id': run_id, 'documents': []}
    _atomic_json(journal_path, journal)
    if not pending:
        _atomic_json(report_path, summary)
        return mapping, summary, []

    with TemporaryDirectory(prefix='remarkable-background-import-') as name:
        download_dir = Path(name) / 'downloaded'
        source_files, fetch_report = adapter.fetch_batch(pending, download_dir)
        skipped_ids = {row['cloud_id'] for row in fetch_report['documents']
                       if row.get('status') == 'skipped'}
        summary['skipped'] = [{key: row.get(key) for key in ('cloud_id', 'name', 'attempts', 'error', 'status')}
                              for row in fetch_report['documents'] if row.get('status') == 'skipped']
        # A successful revision-checked fetch is the byte source of truth for planning.
        for document in pending:
            path = source_files.get(document['cloud_id'])
            if path is not None:
                result = hashlib.sha256()
                with path.open('rb') as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                        result.update(chunk)
                digest = result.hexdigest()
                document['original_body_sha256'] = digest
        plans = plan_cloud_imports(
            database, inventory, source_files,
            already_linked=already_linked,
            reserved_book_formats={(link['book_id'], link['format'].lower())
                                   for link in mapping.get('links', ())},
            expected_folder_id=folder, skipped_cloud_ids=skipped_ids,
        )
        mapping_links = {item['cloud_id']: item for item in mapping.get('links', ())}
        local_targets = {(item['book_id'], item['format'].lower()): item['cloud_id']
                         for item in mapping.get('links', ())}
        report_items = []
        for item in plans:
            action = item.outcome in {'link', 'import', 'add_format'}
            journal['documents'].append({
                'cloud_id': item.cloud_id, 'revision': item.cloud_revision,
                'sha256': item.cloud_sha256, 'outcome': item.outcome,
                'candidate_book_ids': list(item.candidate_book_ids),
            })
            _atomic_json(journal_path, journal)
            if not action:
                report_items.append({'cloud_id': item.cloud_id, 'title': item.metadata.title,
                                     'outcome': 'review', 'reason': item.reason,
                                     'candidate_book_ids': list(item.candidate_book_ids)})
                continue
            result = apply_cloud_imports(database, [item])
            for record in result['links']:
                target = (record['book_id'], record['format'].lower())
                owner = local_targets.get(target)
                if owner and owner != record['cloud_id']:
                    raise ValueError(f'Calibre-Format ist bereits mit Cloud-Dokument {owner} verknüpft.')
                entry = {
                    'cloud_id': record['cloud_id'], 'cloud_revision': record['cloud_revision'],
                    'cloud_name': record['cloud_name'], 'format': record['format'],
                    'sha256': record['sha256'], 'book_id': record['book_id'],
                    'book_uuid': record['book_uuid'],
                    'calibre_title': database.field_for('title', record['book_id']),
                    'calibre_authors': list(database.field_for('authors', record['book_id']) or ()),
                }
                old = mapping_links.get(record['cloud_id'])
                if old and old != entry:
                    raise ValueError(f'Bestehende Cloud-Zuordnung wurde geändert: {record["cloud_id"]}')
                mapping_links[record['cloud_id']] = entry
                local_targets[target] = record['cloud_id']
                summary['linked'] += int(item.outcome == 'link')
            summary['imported'] += len(result['imported_book_ids'])
            summary['formats_added'] += len(result['added_format_book_ids'])
            _atomic_json(mapping_state, dict(mapping, links=list(mapping_links.values())))
            report_items.append({'cloud_id': item.cloud_id, 'title': item.metadata.title,
                                 'outcome': item.outcome, 'reason': item.reason,
                                 'candidate_book_ids': list(item.candidate_book_ids)})
        mapping['links'] = list(mapping_links.values())
        summary['review'].extend(row for row in report_items if row['outcome'] == 'review')
        summary['planned'] = report_items
    _atomic_json(mapping_state, mapping)
    _atomic_json(report_path, summary)
    return mapping, summary, sorted({link['book_id'] for link in mapping.get('links', ())
                                     if database.has_id(link['book_id'])})


def start_background_sync(gui, automatic=False, on_success=None, on_complete=None):
    if automatic and not PREFERENCES.get('auto_cloud_import', False):
        return
    try:
        folder = resolve_cloud_folder_id(PREFERENCES.get('cloud_folder_id'), CLOUD_SETTINGS.get('folder_id'))
        executable = cloud_adapter_executable()
        if executable is None:
            raise ValueError('Der Cloud-Adapter ist im installierten reMarkable-Cloud-Plugin nicht verfügbar.')
        database, mapping, mapping_state = _read_mapping(gui, folder)
    except (OSError, ValueError, TypeError, KeyError) as error:
        if not automatic:
            error_dialog(gui, 'reMarkable-Hintergrundabgleich', str(error), show=True)
        return

    library_id = str(database.library_id)

    def work(**_job_context):
        from calibre_plugins.remarkable_cloud_driver import CloudAdapter
        adapter = CloudAdapter(str(executable), folder)
        driver = next((plugin for plugin in initialized_plugins()
                       if plugin.name == 'reMarkable Cloud'), None)
        if driver is not None:
            inventory = driver.load_inventory_job(adapter)
        else:
            inventory = adapter.inventory()
        limit_mib = int(PREFERENCES.get('background_import_limit_mib', 2048))
        result_mapping, summary, book_ids = reconcile_cloud_books(
            database, mapping, inventory, adapter, mapping_state, max(0, limit_mib) * 1024 * 1024,
        )
        return {'mapping': result_mapping, 'summary': summary, 'book_ids': book_ids,
                'library_id': library_id, 'report_path': str(mapping_state.parent /
                    f'{mapping_state.stem}-background-reports' / f'{summary["run_id"]}.json')}

    def finished(job):
        if job.failed:
            if on_complete is not None:
                on_complete()
            if automatic:
                from calibre.gui2 import warning_dialog
                return warning_dialog(gui, 'reMarkable-Hintergrundabgleich fehlgeschlagen',
                                      str(job.exception or job.details), show=True)
            return gui.job_exception(job, dialog_title='reMarkable-Hintergrundabgleich fehlgeschlagen')
        outcome = job.result
        if (str(gui.current_db.new_api.library_id) != outcome['library_id']):
            return error_dialog(gui, 'Hintergrundabgleich',
                                'Calibre-Bibliothek wurde während des Auftrags gewechselt. '
                                'Importierte Einträge bleiben in der ursprünglichen Bibliothek.', show=True)
        if outcome['book_ids']:
            row = gui.library_view.currentIndex().row()
            gui.library_view.model().refresh_ids(outcome['book_ids'], row)
        summary = outcome['summary']
        message = (f'{summary["imported"]} Bücher importiert, {summary["formats_added"]} Formate ergänzt, '
                   f'{summary["linked"]} exakte Dateien verknüpft, {len(summary["review"])} Fälle zur Prüfung, '
                   f'{len(summary["skipped"])} Dateien nach Wiederholungen übersprungen.')
        if summary['limit_exceeded']:
            message += '\n' + summary.get('message', '')
        if summary['review'] or summary['skipped'] or summary['limit_exceeded']:
            message += f'\nBericht: {outcome["report_path"]}'
        if on_success is not None:
            on_success(outcome)
        else:
            info_dialog(gui, 'reMarkable-Hintergrundabgleich', message, show=True)
        if on_complete is not None:
            on_complete()

    description = ('reMarkable Cloud: automatischer Cloud→Calibre-Abgleich'
                   if automatic else 'reMarkable Cloud: Cloud→Calibre-Abgleich')
    job = ThreadedJob('reMarkable Cloud', description, work, (), {},
                      callback=Dispatcher(finished, parent=gui))
    gui.device_manager.job_manager.run_threaded_job(job)
