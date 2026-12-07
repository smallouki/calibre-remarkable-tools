"""Import revision-bound reMarkable reading state and text highlights into Calibre."""
from html import escape
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import mkdtemp
from uuid import UUID

from calibre.gui2 import Dispatcher, error_dialog, info_dialog, question_dialog
from calibre.customize.ui import initialized_plugins
from calibre.gui2.threaded_jobs import ThreadedJob
from calibre.utils.config import JSONConfig, config_dir

from .config import PREFERENCES, cloud_adapter_executable, resolve_cloud_folder_id
from .core.format_hash import format_sha256

CLOUD_SETTINGS = JSONConfig('plugins/remarkable_cloud_driver')
POSITION_LABEL = 're_markable_cloud_position'
POSITION_DESCRIPTION = 'Managed by reMarkable Cloud Sync; last import: '


def open_reading_state_sync(gui, on_complete=None):
    database = gui.current_db.new_api
    try:
        folder = resolve_cloud_folder_id(PREFERENCES.get('cloud_folder_id'), CLOUD_SETTINGS.get('folder_id'))
        executable = cloud_adapter_executable()
        if executable is None:
            raise ValueError('Der Cloud-Adapter ist im installierten reMarkable-Cloud-Plugin nicht verfügbar.')
        library_id = str(database.library_id)
        saved = PREFERENCES.get('cloud_tag_mapping')
        mapping_path = Path(saved).expanduser() if saved else None
        if mapping_path is None or not mapping_path.is_file():
            raise ValueError('Bitte zuerst „Abgleich prüfen“ ausführen und einen Zuordnungsbericht speichern.')
        mapping = json.loads(mapping_path.read_text(encoding='utf-8'))
        if mapping.get('schema_version') != 1 or mapping.get('folder_id') != folder \
                or mapping.get('library_id') != library_id:
            raise ValueError('Buchzuordnung gehört zu einer anderen Bibliothek oder Cloud.')
        state = (Path(config_dir) / 'plugins' / 'remarkable-tag-state' / str(UUID(library_id))
                 / f'{folder}.mapping.json')
        if state.is_file():
            mapping = json.loads(state.read_text(encoding='utf-8'))
        if mapping.get('schema_version') != 1 or mapping.get('folder_id') != folder \
                or mapping.get('library_id') != library_id:
            raise ValueError('Gespeicherte Buchzuordnung gehört zu einer anderen Bibliothek oder Cloud.')
    except (OSError, ValueError, TypeError, KeyError) as error:
        error_dialog(gui, 'reMarkable-Lesestand', str(error), show=True)
        return

    try:
        if not _ensure_position_column(database):
            return info_dialog(
                gui, 'Calibre-Neustart erforderlich',
                'Die Calibre-Spalte „reMarkable Lesestand“ wurde angelegt. Bitte Calibre neu starten '
                'und danach „Lesestand und Anmerkungen abrufen“ erneut ausführen.', show=True,
            )
    except (ValueError, KeyError, TypeError) as error:
        error_dialog(gui, 'reMarkable-Lesestand', str(error), show=True)
        return

    links = {}
    for link in mapping.get('links', ()):
        cloud_id = link.get('cloud_id')
        book_id = link.get('book_id')
        if not cloud_id or not isinstance(book_id, int) or not database.has_id(book_id):
            continue
        if database.field_for('uuid', book_id) != link.get('book_uuid'):
            continue
        links.setdefault(cloud_id, []).append(link)
    if not links:
        result = {'positions': 0, 'annotation_archives': 0, 'unchanged': 0, 'skipped': len(mapping.get('links', ())),
                  'book_ids': []}
        if on_complete is not None:
            return on_complete(result)
        return info_dialog(gui, 'reMarkable-Lesestand',
                           'Es gibt keine gültigen Cloud-Buchzuordnungen für diese Calibre-Bibliothek.', show=True)

    def work(**_job_context):
        from calibre_plugins.remarkable_cloud_driver import CloudAdapter
        adapter = CloudAdapter(str(executable), folder)
        driver = next((plugin for plugin in initialized_plugins()
                       if plugin.name == 'reMarkable Cloud'), None)
        inventory = driver.load_inventory_job(adapter) if driver is not None else adapter.inventory()
        active = {row['cloud_id']: row for row in inventory['documents']
                  if row.get('scope') == 'active' and row.get('format') in {'epub', 'pdf'}}
        selected = []
        for cloud_id in sorted(links):
            row = active.get(cloud_id)
            formats = {str(link.get('format') or '').lower() for link in links[cloud_id]}
            if row is not None and len(formats) == 1 and row.get('format') in formats:
                selected.append({'cloud_id': cloud_id, 'cloud_revision': row['cloud_revision'],
                                 'format': row['format']})
        if not selected:
            return {'folder_id': folder, 'documents': [], 'missing': len(links)}
        report = adapter.reading_state(selected)
        return {'folder_id': folder, 'documents': report['documents'], 'missing': len(links) - len(selected)}

    def finished(job):
        if job.failed:
            return gui.job_exception(job, dialog_title='Lesestand und Anmerkungen konnten nicht abgerufen werden')
        try:
            outcome = apply_reading_state(database, links, job.result)
        except Exception as error:
            return error_dialog(gui, 'reMarkable-Lesestand',
                                'Lesestand oder Anmerkungen konnten nicht vollständig in Calibre gespeichert werden.',
                                det_msg=str(error), show=True)
        model = gui.library_view.model()
        row = gui.library_view.currentIndex().row()
        model.refresh_ids(outcome['book_ids'], row)
        if on_complete is not None:
            return on_complete(outcome)
        info_dialog(gui, 'reMarkable-Lesestand',
                    f'{outcome["positions"]} Lesestände aktualisiert, '
                    f'{outcome["annotation_archives"]} Anmerkungsarchive hinzugefügt, '
                    f'{outcome["unchanged"]} unverändert, {outcome["skipped"]} übersprungen.', show=True)

    job = ThreadedJob('reMarkable Cloud', 'reMarkable Cloud: Lesestand und Anmerkungen abrufen',
                      work, (), {}, callback=Dispatcher(finished, parent=gui))
    gui.device_manager.job_manager.run_threaded_job(job)


def open_reading_state_export(gui):
    """Offer an explicit, dry-run-first push of selected Calibre progress/highlights."""
    if not PREFERENCES.get('allow_reading_writeback', False):
        return info_dialog(gui, 'Lesestand senden',
                           'Der experimentelle Rückweg ist standardmäßig gesperrt. Aktiviere ihn in den '
                           'Smart-Export-Einstellungen und verwende bis zu den Live-Tests ausschließlich '
                           'einen isolierten reMarkable-Testordner.', show=True)
    if gui.current_view() is not gui.library_view:
        return info_dialog(gui, 'Lesestand senden', 'Bitte zuerst Bücher in der Calibre-Bibliothek auswählen.', show=True)
    view = gui.library_view
    book_ids = sorted({view.model().id(row) for row in view.selectionModel().selectedRows()})
    if not book_ids:
        return info_dialog(gui, 'Lesestand senden', 'Bitte mindestens ein Buch auswählen.', show=True)
    database = gui.current_db.new_api
    try:
        folder = resolve_cloud_folder_id(PREFERENCES.get('cloud_folder_id'), CLOUD_SETTINGS.get('folder_id'))
        executable = cloud_adapter_executable()
        if executable is None:
            raise ValueError('Der Cloud-Adapter ist im installierten reMarkable-Cloud-Plugin nicht verfügbar.')
        library_id = str(database.library_id)
        saved = PREFERENCES.get('cloud_tag_mapping')
        mapping_path = Path(saved).expanduser() if saved else None
        if mapping_path is None or not mapping_path.is_file():
            raise ValueError('Bitte zuerst „Abgleich prüfen“ ausführen und einen Zuordnungsbericht speichern.')
        mapping = json.loads(mapping_path.read_text(encoding='utf-8'))
        if mapping.get('schema_version') != 1 or mapping.get('folder_id') != folder \
                or mapping.get('library_id') != library_id:
            raise ValueError('Buchzuordnung gehört zu einer anderen Bibliothek oder Cloud.')
        state = (Path(config_dir) / 'plugins' / 'remarkable-tag-state' / str(UUID(library_id))
                 / f'{folder}.mapping.json')
        if state.is_file():
            mapping = json.loads(state.read_text(encoding='utf-8'))
        if mapping.get('schema_version') != 1 or mapping.get('folder_id') != folder \
                or mapping.get('library_id') != library_id:
            raise ValueError('Gespeicherte Buchzuordnung gehört zu einer anderen Bibliothek oder Cloud.')
        links_by_book = {}
        for link in mapping.get('links', ()):
            book_id = link.get('book_id')
            if (isinstance(book_id, int) and database.has_id(book_id)
                    and database.field_for('uuid', book_id) == link.get('book_uuid')):
                links_by_book.setdefault(book_id, []).append(link)
    except (OSError, ValueError, TypeError, KeyError) as error:
        return error_dialog(gui, 'Lesestand senden', str(error), show=True)

    workdir = Path(mkdtemp(prefix='remarkable-reading-write-'))
    os.chmod(workdir, 0o700)
    manifest_path = workdir / 'reviewed-state.json'
    dry_report_path = workdir / 'dry-run.json'
    apply_report_path = workdir / 'apply-report.json'

    def prepare(**_job_context):
        from calibre_plugins.remarkable_cloud_driver import CloudAdapter
        adapter = CloudAdapter(str(executable), folder)
        driver = next((plugin for plugin in initialized_plugins()
                       if plugin.name == 'reMarkable Cloud'), None)
        inventory = driver.load_inventory_job(adapter) if driver is not None else adapter.inventory()
        active = {row['cloud_id']: row for row in inventory['documents']
                  if row.get('scope') == 'active' and row.get('format') in {'epub', 'pdf'}}
        positions = {}
        for book_id in book_ids:
            value = database.field_for('#' + POSITION_LABEL, book_id)
            if value:
                for match in re.finditer(
                        r'(?:PDF-Seite|reMarkable-Seite)\s+(\d+)/(\d+).*?\(Cloud ([A-Za-z0-9]{8})',
                        str(value)):
                    cloud_prefix = match.group(3).casefold()
                    index = int(match.group(1)) - 1
                    for link in links_by_book.get(book_id, ()):
                        if link['cloud_id'].replace('-', '')[:8].casefold() == cloud_prefix:
                            positions[link['cloud_id']] = index
        documents = []
        for book_id in book_ids:
            for link in links_by_book.get(book_id, ()):
                cloud_id = link['cloud_id']
                document = active.get(cloud_id)
                if (document is None or document.get('format') != link.get('format')
                        or not link.get('sha256')):
                    continue
                annotations = []
                prefix = f'reMarkable/{cloud_id}-'
                candidates = [row for row in database.list_extra_files(book_id)
                              if row.relpath.startswith(prefix) and row.relpath.endswith('.json')]
                archives = []
                for candidate in candidates:
                    try:
                        archive = json.loads(Path(candidate.file_path).read_text(encoding='utf-8'))
                    except (OSError, ValueError):
                        continue
                    if archive.get('body_sha256') == link['sha256'] \
                            and isinstance(archive.get('annotations'), list):
                        archives.append((Path(candidate.file_path).stat().st_mtime_ns, archive))
                if archives:
                    source_annotations = max(archives, key=lambda value: value[0])[1]['annotations']
                    allowed_colors = {'Black', 'Gray', 'White', 'Yellow', 'Green', 'Pink', 'Blue',
                                      'Red', 'GrayOverlap', 'Highlight', 'Green2', 'Cyan', 'Magenta', 'Yellow2'}
                    annotations = [row for row in source_annotations
                                   if isinstance(row, dict) and row.get('kind') == 'text_highlight'
                                   and row.get('source') == 'highlights'
                                   and isinstance(row.get('rectangles'), list) and row['rectangles']
                                   and isinstance(row.get('start'), int) and row['start'] >= 0
                                   and isinstance(row.get('length'), int) and row['length'] > 0
                                   and row.get('color') in allowed_colors]
                index = positions.get(cloud_id)
                if index is None and not annotations:
                    continue
                documents.append({
                    'cloud_id': cloud_id, 'cloud_revision': document['cloud_revision'],
                    'format': link['format'], 'body_sha256': link['sha256'],
                    'last_opened_index': index, 'annotations': annotations,
                })
        if not documents:
            raise ValueError('Für die Auswahl gibt es weder einen gespeicherten Lesestand noch passende Textmarkierungsarchive.')
        manifest_path.write_text(json.dumps({'schema_version': 1, 'folder_id': folder,
                                             'documents': documents}, ensure_ascii=False), encoding='utf-8')
        os.chmod(manifest_path, 0o600)
        dry = adapter.apply_reading_state(manifest_path, dry_report_path, apply=False)
        return {'adapter': str(executable), 'folder': folder, 'library_id': library_id,
                'dry_run': dry, 'workdir': str(workdir), 'manifest': str(manifest_path),
                'dry_report': str(dry_report_path), 'apply_report': str(apply_report_path)}

    def prepared(job):
        if job.failed:
            shutil.rmtree(workdir, ignore_errors=True)
            return gui.job_exception(job, dialog_title='Lesestandprüfung fehlgeschlagen')
        outcome = job.result
        if str(gui.current_db.new_api.library_id) != outcome['library_id']:
            shutil.rmtree(workdir, ignore_errors=True)
            return error_dialog(gui, 'Lesestand senden', 'Calibre-Bibliothek wurde während der Prüfung gewechselt.', show=True)
        report = outcome['dry_run']
        entries = report['planned']
        description = '\n'.join(f'• {row["name"]}: {row["format"].upper()}, '
                                 f'{row["annotations"]} Textmarkierungen'
                                 + (f', Seite {row["last_opened_index"] + 1}'
                                    if row['last_opened_index'] is not None else '')
                                 for row in entries)
        if report['errors'] or not question_dialog(
                gui, 'Lesestand und Textmarkierungen übertragen',
                f'{len(entries)} ausgewählte Cloud-Bücher werden geprüft. Die reMarkable-Daten bleiben '
                'bestehen; Textmarkierungen werden nur ergänzt. Die Zielrevision und der Buchinhalt '
                f'müssen weiter übereinstimmen. Fortfahren?\n\n{description}'):
            shutil.rmtree(workdir, ignore_errors=True)
            if report['errors']:
                return error_dialog(gui, 'Lesestand senden', '\n'.join(report['errors']), show=True)
            return

        def apply(**_job_context):
            from calibre_plugins.remarkable_cloud_driver import CloudAdapter
            adapter = CloudAdapter(outcome['adapter'], outcome['folder'])
            return adapter.apply_reading_state(Path(outcome['manifest']),
                                               Path(outcome['apply_report']), apply=True)

        def applied(apply_job):
            shutil.rmtree(workdir, ignore_errors=True)
            if apply_job.failed:
                return gui.job_exception(apply_job, dialog_title='Lesestandübertragung fehlgeschlagen')
            result = apply_job.result
            info_dialog(gui, 'Lesestand senden',
                        f'{result["position_updates"]} Lesestände aktualisiert, '
                        f'{result["highlights_added"]} Textmarkierungen ergänzt, '
                        f'{result["unchanged"]} bereits vorhanden. '
                        + ('Fehler: ' + '; '.join(map(str, result['errors'])) if result['errors'] else ''), show=True)

        apply_job = ThreadedJob('reMarkable Cloud', 'reMarkable Cloud: Lesestand und Anmerkungen senden',
                                apply, (), {}, callback=Dispatcher(applied, parent=gui))
        gui.device_manager.job_manager.run_threaded_job(apply_job)

    prepare_job = ThreadedJob('reMarkable Cloud', 'reMarkable Cloud: Lesestandübertragung prüfen',
                              prepare, (), {}, callback=Dispatcher(prepared, parent=gui))
    gui.device_manager.job_manager.run_threaded_job(prepare_job)


def _ensure_position_column(database):
    field_metadata = database.field_metadata
    key = '#' + POSITION_LABEL
    if key in field_metadata:
        column = field_metadata[key]
        if column.get('datatype') != 'text' or not str(column.get('display', {}).get('description', '')).startswith(
                'Managed by reMarkable Cloud Sync;'):
            raise ValueError(f'Calibre-Spalte #{POSITION_LABEL} existiert bereits und ist nicht vom Plugin verwaltet.')
        return True
    database.create_custom_column(
        POSITION_LABEL, 'reMarkable Lesestand', 'text', False,
        display={'description': POSITION_DESCRIPTION + 'do not edit'},
    )
    return False


def _render_html(document):
    title = escape(str(document.get('name') or document['cloud_id']))
    entries = []
    for row in document.get('annotations', ()):
        page = row.get('source_page')
        if page is None:
            page = row.get('page_index')
        page_text = 'Seite unbekannt' if page is None else f'Seite {int(page) + 1}'
        color = escape(str(row.get('color') or ''))
        text = escape(str(row.get('text') or '')).replace('\n', '<br>')
        entries.append(f'<article><h2>{page_text} · {color}</h2><blockquote>{text}</blockquote></article>')
    body = '\n'.join(entries) if entries else '<p>Keine Textmarkierungen in dieser Revision.</p>'
    index, count = document.get('last_opened_index'), document.get('page_count')
    if isinstance(index, int) and isinstance(count, int) and count > 0:
        if document.get('format') == 'pdf':
            progress = f'<p>Letzter Lesestand: PDF-Seite {index + 1}/{count}</p>'
        else:
            percent = min(100, max(0, round(100 * (index + 1) / count)))
            progress = f'<p>Letzter Lesestand: ungefähr {percent}% (reMarkable-Seite {index + 1}/{count})</p>'
    else:
        progress = '<p>Kein Lesestand in reMarkable gespeichert.</p>'
    return ( '<!doctype html><html lang="de"><meta charset="utf-8">'
             f'<title>reMarkable-Anmerkungen: {title}</title>'
             '<style>body{font:16px/1.5 sans-serif;max-width:52rem;margin:2rem auto;padding:0 1rem}'
             'blockquote{border-left:4px solid #bbb;padding:.5rem 1rem;margin-left:0}</style>'
             f'<h1>{title}</h1>{progress}<p>Cloud-ID: {escape(document["cloud_id"])} · '
             f'Revision: {escape(document["cloud_revision"])}</p>{body}</html>' )


def apply_reading_state(database, links_by_cloud_id, report):
    if report.get('folder_id') is None or not isinstance(report.get('documents'), list):
        raise ValueError('Ungültiger Lesestand-Report.')
    if not _ensure_position_column(database):
        raise ValueError('Calibre hat die Lesestand-Spalte angelegt. Calibre neu starten und den Sync erneut ausführen.')
    column = '#' + POSITION_LABEL
    book_positions = {}
    touched_books = set()
    unchanged = skipped = archives = 0
    for cloud_document in report['documents']:
        cloud_id = cloud_document.get('cloud_id')
        candidates = links_by_cloud_id.get(cloud_id, ())
        if not candidates:
            skipped += 1
            continue
        for link in candidates:
            book_id = link['book_id']
            if not database.has_id(book_id) or database.field_for('uuid', book_id) != link.get('book_uuid'):
                skipped += 1
                continue
            book_format = str(link.get('format') or '').upper()
            if str(cloud_document.get('format') or '').upper() != book_format \
                    or cloud_document.get('body_sha256') != link.get('sha256'):
                skipped += 1
                continue
            try:
                same_file = format_sha256(database, book_id, book_format) == link.get('sha256')
            except (OSError, ValueError, KeyError):
                same_file = False
            if not same_file:
                skipped += 1
                continue
            index = cloud_document.get('last_opened_index')
            page_count = cloud_document.get('page_count')
            if isinstance(index, int) and isinstance(page_count, int) and page_count > 0:
                if cloud_document.get('format') == 'pdf':
                    position = f'PDF-Seite {index + 1}/{page_count} (Cloud {cloud_id[:8]})'
                else:
                    percent = min(100, max(0, round(100 * (index + 1) / page_count)))
                    position = (f'EPUB ca. {percent}% · reMarkable-Seite {index + 1}/{page_count} '
                                f'(Cloud {cloud_id[:8]}; keine Calibre-CFI-Entsprechung)')
                book_positions.setdefault(book_id, []).append(position)
            if cloud_document.get('annotations'):
                revision = str(cloud_document['cloud_revision'])
                basename = f'{cloud_id}-{revision}'
                rel_json = f'reMarkable/{basename}.json'
                rel_html = f'reMarkable/{basename}.html'
                payload = json.dumps(cloud_document, ensure_ascii=False, sort_keys=True, indent=2).encode('utf-8')
                html_payload = _render_html(cloud_document).encode('utf-8')
                existing = {row.relpath: Path(row.file_path) for row in database.list_extra_files(book_id)}
                all_present = True
                for relpath, data in ((rel_json, payload), (rel_html, html_payload)):
                    path = existing.get(relpath)
                    if path is not None:
                        if path.read_bytes() != data:
                            raise ValueError(f'Vorhandene Anmerkungsdatei wurde verändert: {relpath}')
                        unchanged += 1
                    else:
                        all_present = False
                if not all_present:
                    added = database.add_extra_files(book_id, {
                        rel_json: BytesIO(payload), rel_html: BytesIO(html_payload),
                    }, replace=False, auto_rename=False)
                    if not all(added.values()):
                        raise ValueError(f'Anmerkungsarchiv konnte nicht revisionssicher hinzugefügt werden: {cloud_id}')
                    archives += 1
                touched_books.add(book_id)
    column_values = {}
    for book_id, positions in book_positions.items():
        value = ' · '.join(dict.fromkeys(positions))
        previous = database.field_for(column, book_id)
        if previous != value:
            column_values[book_id] = value
    if column_values:
        database.set_field(column, column_values)
    return {'positions': len(column_values), 'annotation_archives': archives,
            'unchanged': unchanged, 'skipped': skipped,
            'book_ids': sorted(set(book_positions) | touched_books)}
