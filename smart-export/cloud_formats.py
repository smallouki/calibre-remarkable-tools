"""Refresh the Calibre display column from the Cloud inventory already in memory."""
import json
from pathlib import Path
from uuid import UUID

from calibre.customize.ui import initialized_plugins
from calibre.gui2 import Dispatcher, error_dialog, info_dialog
from calibre.gui2.threaded_jobs import ThreadedJob
from calibre.utils.config import JSONConfig, config_dir

from calibre_plugins.remarkable_smart_export.config import (
    PREFERENCES, cloud_adapter_executable, resolve_cloud_folder_id,
)
from calibre_plugins.remarkable_smart_export.core.cloud_formats import plan_cloud_formats


CLOUD_SETTINGS = JSONConfig('plugins/remarkable_cloud_driver')
COLUMN_LABEL = 'remarkable_cloud_formats'
COLUMN_NAME = 'reMarkable-Formate'
COLUMN_DESCRIPTION = 'Managed by reMarkable Cloud Sync; do not edit.'


def ensure_cloud_formats_column(database):
    """Create the managed text column, or reject an unrelated name collision."""
    key = '#' + COLUMN_LABEL
    if key in database.field_metadata:
        column = database.field_metadata[key]
        description = str(column.get('display', {}).get('description', ''))
        if column.get('datatype') != 'text' or not description.startswith(
                'Managed by reMarkable Cloud Sync;'):
            raise ValueError(f'Calibre-Spalte {key} existiert bereits und wird nicht vom Plugin verwaltet.')
        return True
    database.create_custom_column(
        COLUMN_LABEL, COLUMN_NAME, 'text', False,
        display={'description': COLUMN_DESCRIPTION},
    )
    return False


def apply_cloud_formats(database, library_id, folder_id, inventory, mapping, aliases):
    """Update only the plugin-owned column and clear values for no-longer-active files."""
    column = '#' + COLUMN_LABEL
    if column not in database.field_metadata:
        raise ValueError('Calibre-Spalte reMarkable-Formate fehlt; bitte zuerst neu starten.')
    desired = plan_cloud_formats(
        library_id, folder_id, inventory, mapping, aliases,
        lambda book_id, book_uuid: (database.has_id(book_id)
                                    and database.field_for('uuid', book_id) == book_uuid),
    )
    changes = {}
    for book_id in database.all_book_ids():
        current = database.field_for(column, book_id)
        target = desired.get(book_id)
        if current != target:
            changes[book_id] = target
    if changes:
        database.set_field(column, changes)
    return {'changed_book_ids': sorted(changes), 'books_with_cloud_formats': len(desired),
            'active_documents': sum(1 for row in inventory.get('documents', ())
                                    if row.get('scope') == 'active'
                                    and row.get('format') in {'epub', 'pdf'})}


def start_cloud_formats_refresh(gui, automatic=False, on_complete=None):
    """Create the column once for a mapped library; reuse the driver's inventory job."""
    database = gui.current_db.new_api
    library_id = str(database.library_id)
    try:
        folder_id = resolve_cloud_folder_id(
            PREFERENCES.get('cloud_folder_id'), CLOUD_SETTINGS.get('folder_id'))
        mapping_path = (Path(config_dir) / 'plugins' / 'remarkable-tag-state' / str(UUID(library_id))
                        / f'{folder_id}.mapping.json')
        executable = cloud_adapter_executable()
        if executable is None:
            if automatic:
                return
            raise ValueError('Der Cloud-Adapter ist im installierten reMarkable-Cloud-Plugin nicht verfügbar.')
        if not mapping_path.is_file():
            if automatic:
                return
            raise ValueError('Es gibt noch keine geprüfte Buchzuordnung. Bitte zuerst „Abgleich prüfen“ ausführen.')
        if not ensure_cloud_formats_column(database):
            return info_dialog(
                gui, 'Calibre-Neustart erforderlich',
                'Die Calibre-Spalte „reMarkable-Formate“ wurde angelegt. Nach einem Neustart '
                'wird sie automatisch befüllt. Falls sie nicht sichtbar ist, kann sie über '
                '„Spalten hinzufügen“ eingeblendet werden.', show=True)
    except (OSError, ValueError, TypeError, KeyError) as error:
        if automatic:
            return
        return error_dialog(gui, 'reMarkable-Formate', str(error), show=True)

    driver = next((plugin for plugin in initialized_plugins()
                   if plugin.name == 'reMarkable Cloud'), None)
    if driver is None:
        if automatic:
            return
        return error_dialog(gui, 'reMarkable-Formate',
                            'Der reMarkable-Cloud-Gerätetreiber ist nicht geladen.', show=True)
    if driver.configured_device() != (str(executable), folder_id):
        if automatic:
            return
        return error_dialog(gui, 'reMarkable-Formate',
                            'Der konfigurierte Cloud-Ordner stimmt nicht mit dem geladenen Gerätetreiber überein.',
                            show=True)

    aliases_path = mapping_path.with_name(f'{folder_id}.device-aliases.json')

    def work(**_job_context):
        from calibre_plugins.remarkable_cloud_driver import CloudAdapter

        adapter = CloudAdapter(str(executable), folder_id)
        inventory = driver.load_inventory_job(adapter)
        mapping = json.loads(mapping_path.read_text(encoding='utf-8'))
        aliases = json.loads(aliases_path.read_text(encoding='utf-8')) if aliases_path.is_file() else None
        result = apply_cloud_formats(database, library_id, folder_id, inventory, mapping, aliases)
        result['library_id'] = library_id
        return result

    def finished(job):
        if job.failed:
            if on_complete is not None:
                on_complete()
            return gui.job_exception(job, dialog_title='reMarkable-Formate konnten nicht aktualisiert werden')
        result = job.result
        if str(gui.current_db.new_api.library_id) != result['library_id']:
            if on_complete is not None:
                on_complete()
            return error_dialog(gui, 'reMarkable-Formate',
                                'Calibre-Bibliothek wurde während des Auftrags gewechselt. '
                                'Die Werte wurden in der ursprünglichen Bibliothek aktualisiert.', show=True)
        if result['changed_book_ids']:
            row = gui.library_view.currentIndex().row()
            gui.library_view.model().refresh_ids(result['changed_book_ids'], row)
        if not automatic:
            info_dialog(
                gui, 'reMarkable-Formate aktualisiert',
                f'{result["books_with_cloud_formats"]} Calibre-Bücher tragen Cloud-Formate; '
                f'{len(result["changed_book_ids"])} Spaltenwerte geändert. '
                f'{result["active_documents"]} aktive EPUB/PDF-Dateien aus dem vorhandenen Inventar ausgewertet.',
                show=True)
        if on_complete is not None:
            on_complete()

    job = ThreadedJob('reMarkable Cloud', 'reMarkable Cloud: Formate in Calibre aktualisieren',
                      work, (), {}, callback=Dispatcher(finished, parent=gui))
    gui.device_manager.job_manager.run_threaded_job(job)
