"""Expose a scoped reMarkable Cloud library through Calibre's device view."""
from pathlib import Path
from threading import Event, Lock, Thread
from datetime import datetime
import json
import os
from time import gmtime, monotonic, sleep
import traceback
from types import SimpleNamespace
from uuid import UUID

from calibre.devices.errors import DeviceError, OpenFeedback
from calibre.devices.interface import DevicePlugin
from calibre.devices.usbms.books import Book, BookList
from calibre.ebooks.metadata.book.base import Metadata
from calibre import sanitize_file_name
from calibre.ptempfile import PersistentTemporaryDirectory
from calibre.utils.config import JSONConfig, config_dir

from .adapter import CloudAdapter, resolve_adapter_executable


class RemarkableCloud(DevicePlugin):
    name = 'reMarkable Cloud'
    gui_name = name
    description = ('reMarkable Cloud-Bücher anzeigen, kopieren und ausgewählte Bücher in den '
                   'reMarkable-Papierkorb verschieben.')
    author = 'OpenAI'
    version = (0, 2, 29)
    minimum_calibre_version = (9, 18, 0)
    supported_platforms = ['osx', 'linux', 'windows']
    # Cloud presence is reported by detect_managed_devices(), not by USB scan.
    MANAGES_DEVICE_PRESENCE = True
    FORMATS = ['epub', 'pdf']
    CAN_SET_METADATA = []
    BACKLOADING_ERROR_MESSAGE = None

    def __init__(self, plugin_path):
        super().__init__(plugin_path)
        self._plugin_archive_path = plugin_path
        self.preferences = JSONConfig('plugins/remarkable_cloud_driver')
        self.ejected = None
        self.failed = None
        self.adapter = None
        self.connected = None
        self.documents = {}
        self.initial_inventory = None
        self.library_uuid = None
        self._detection_trace_written = False
        self._inventory_lock = Lock()
        self._inventory_key = None
        self._inventory_event = None
        self._inventory_job = None
        self._inventory_result = None
        self._inventory_error = None
        self._trace('plugin_instance_initialized', version='0.2.29')

    def _trace(self, event, **details):
        """Write minimal startup diagnostics without account or library data."""
        try:
            path = Path(config_dir) / 'plugins' / 'remarkable-cloud-diagnostics.jsonl'
            path.parent.mkdir(parents=True, exist_ok=True)
            record = {
                'at': datetime.now().astimezone().isoformat(timespec='seconds'),
                'event': event,
                **details,
            }
            with path.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + '\n')
        except OSError:
            pass

    def startup(self):
        configured = self.configured_device()
        self._trace('device_plugin_startup', configured=configured is not None)
        if configured is not None and configured not in (self.ejected, self.failed):
            self._ensure_inventory_job(CloudAdapter(*configured))

    @classmethod
    def settings(cls):
        return SimpleNamespace(format_map=cls.FORMATS.copy(), use_subdirs=False,
                               save_template='{title}', send_timefmt='%b, %Y')

    def config_widget(self):
        from .config import ConfigWidget
        return ConfigWidget(self.preferences, self._plugin_archive_path)

    def is_customizable(self):
        return True

    def save_settings(self, widget):
        with self.preferences:
            self.preferences['enabled'] = widget.enabled.isChecked()
            executable = widget.adapter_executable()
            self.preferences['adapter'] = str(executable) if executable is not None else ''
            self.preferences['folder_id'] = widget.folder.currentData()
            self.preferences['folder_name'] = widget.folder.currentText()
        self.ejected = self.failed = None

    def configured_device(self):
        from .adapter import has_credentials
        executable = resolve_adapter_executable(self.preferences.get('adapter'), self._plugin_archive_path)
        try:
            folder = str(UUID(self.preferences.get('folder_id') or ''))
        except ValueError:
            return None
        if not (self.preferences.get('enabled') and executable is not None and has_credentials()):
            return None
        return str(executable), folder

    def detect_managed_devices(self, devices_on_system, force_refresh=False):
        if force_refresh:
            self.ejected = self.failed = None
            with self._inventory_lock:
                if self._inventory_event is not None and self._inventory_event.is_set():
                    self._inventory_key = None
                    self._inventory_event = None
                    self._inventory_job = None
                    self._inventory_result = None
                    self._inventory_error = None
        configured = self.configured_device()
        if not self._detection_trace_written:
            self._detection_trace_written = True
            self._trace('managed_device_detection', configured=configured is not None,
                        force_refresh=bool(force_refresh), failed_latched=self.failed is not None)
        if configured not in (self.ejected, self.failed):
            return configured
        return None

    def debug_managed_device_detection(self, devices_on_system, output):
        configured = self.configured_device()
        if configured is None:
            output.write('reMarkable Cloud ist deaktiviert oder unvollständig konfiguriert.\n')
            return False
        try:
            CloudAdapter(*configured).inventory()
        except (OSError, ValueError):
            output.write('reMarkable Cloud konnte nicht gelesen werden.\n')
            return False
        output.write('reMarkable Cloud-Ordner erreichbar.\n')
        return True

    def reset(self, key='-1', log_packets=False, report_progress=None, detected_device=None):
        self.set_progress_reporter(report_progress)

    def set_progress_reporter(self, report_progress):
        self.report_progress = report_progress

    def open(self, connected_device, library_uuid):
        self._trace('open_called', configured=connected_device == self.configured_device(),
                    library_uuid_available=bool(library_uuid))
        if connected_device is None or connected_device != self.configured_device():
            raise DeviceError('reMarkable Cloud ist nicht konfiguriert.')
        adapter = CloudAdapter(*connected_device)
        try:
            inventory = self.load_inventory_job(adapter)
        except (OSError, ValueError) as error:
            self._trace('open_failed', error_type=type(error).__name__)
            self.failed = connected_device
            message = f'reMarkable Cloud konnte nicht verbunden werden.\n\n{error}'
            raise OpenFeedback(message) from error
        self.adapter = adapter
        self.connected = connected_device
        self.library_uuid = str(library_uuid)
        self.initial_inventory = inventory
        self._trace('open_succeeded', document_count=len(inventory.get('documents', ())),
                    library_uuid_available=bool(self.library_uuid))

    def set_library_info(self, library_name, library_uuid, field_metadata):
        """Keep the active library identity current when Calibre switches libraries."""
        self.library_uuid = str(library_uuid) if library_uuid else None
        self._trace('library_info_received', library_uuid_available=bool(self.library_uuid),
                    connected=self.connected is not None)

    def _ensure_inventory_job(self, adapter):
        """Queue one inventory job per configured Cloud folder."""
        key = (str(adapter.executable), adapter.folder)
        with self._inventory_lock:
            if self._inventory_key == key and self._inventory_event is not None:
                return self._inventory_event
            completed = Event()
            self._inventory_key = key
            self._inventory_event = completed
            self._inventory_job = None
            self._inventory_result = None
            self._inventory_error = None
        Thread(target=self._submit_inventory_job, args=(adapter, key, completed),
               name='reMarkable Cloud inventory submit', daemon=True).start()
        return completed

    def _submit_inventory_job(self, adapter, key, completed):
        """Wait for Calibre's GUI, then submit and retain the actual job result."""
        try:
            self._queue_inventory_job(adapter, key, completed)
        except Exception as error:
            self._trace('inventory_job_submit_failed', error_type=type(error).__name__)
            with self._inventory_lock:
                if self._inventory_key == key:
                    self._inventory_error = OSError(str(error))
            completed.set()

    def _queue_inventory_job(self, adapter, key, completed):
        try:
            from calibre.gui2.ui import get_gui
            from calibre.gui2.threaded_jobs import ThreadedJob
        except ImportError as error:
            self._trace('job_manager_import_failed', error_type=type(error).__name__)
            raise OSError('Calibres GUI-Auftragsmanager konnte nicht geladen werden.') from error

        deadline = monotonic() + 15
        job_manager = None
        while monotonic() < deadline:
            try:
                gui = get_gui()
            except RuntimeError:
                gui = None
            device_manager = getattr(gui, 'device_manager', None) if gui is not None else None
            job_manager = getattr(device_manager, 'job_manager', None)
            if job_manager is not None:
                break
            sleep(0.1)
        if job_manager is None:
            self._trace('job_manager_wait_failed')
            raise OSError('Calibres Auftragsmanager wurde beim Start nicht verfügbar; Cloud-Inventar wurde nicht gestartet.')

        def finished(job):
            self._trace('inventory_job_finished', failed=bool(job.failed),
                        error_type=type(job.exception).__name__ if job.exception else None)
            with self._inventory_lock:
                if self._inventory_key == key:
                    self._inventory_result = job.result
                    self._inventory_error = (OSError(str(job.exception or job.details))
                                             if job.failed else None)
            completed.set()

        def inventory_task(**_job_context):
            return adapter.inventory()

        job = ThreadedJob(
            'reMarkable Cloud',
            'reMarkable Cloud: Cloud-Inventar laden',
            inventory_task,
            (),
            {},
            callback=finished,
        )
        with self._inventory_lock:
            if self._inventory_key == key:
                self._inventory_job = job
        job_manager.run_threaded_job(job)
        self._trace('inventory_job_submitted')

    def load_inventory_job(self, adapter):
        """Wait for the startup inventory job without issuing a duplicate read."""
        completed = self._ensure_inventory_job(adapter)
        if not completed.wait(185):
            with self._inventory_lock:
                job = self._inventory_job
            if job is not None:
                job.abort.set()
            raise OSError('Cloud-Inventarauftrag wurde nach 185 Sekunden nicht beendet.')
        with self._inventory_lock:
            error = self._inventory_error
            inventory = self._inventory_result
        if error is not None:
            raise OSError(str(error))
        return inventory

    def eject(self):
        self.ejected = self.connected
        self.post_yank_cleanup()

    def post_yank_cleanup(self):
        self.adapter = None
        self.connected = None
        self.documents = {}
        self.initial_inventory = None
        self.library_uuid = None

    def get_device_information(self, end_session=True):
        return self.name, '1', 'Cloud', 'application/octet-stream'

    def get_device_uid(self):
        return f'remarkable-cloud:{self.connected[1]}' if self.connected else None

    def card_prefix(self, end_session=True):
        return None, None

    def total_space(self, end_session=True):
        return 0, 0, 0

    def free_space(self, end_session=True):
        return 0, 0, 0

    def books(self, oncard=None, end_session=True):
        books = BookList(oncard, '', self.settings())
        if oncard or self.adapter is None:
            return books
        try:
            inventory = self.initial_inventory
            self.initial_inventory = None
            if inventory is None:
                inventory = self.adapter.inventory()
            mapped = {}
            mapping_path = (Path(config_dir) / 'plugins' / 'remarkable-tag-state'
                            / self.library_uuid / f'{self.connected[1]}.mapping.json')
            device_aliases_path = mapping_path.with_name(
                f'{self.connected[1]}.device-aliases.json')
            device_alias_count = 0
            try:
                mapping = json.loads(mapping_path.read_text(encoding='utf-8'))
                if (mapping.get('schema_version') == 1 and mapping.get('library_id') == self.library_uuid
                        and mapping.get('folder_id') == self.connected[1]):
                    mapped = {row['cloud_id']: row for row in mapping.get('links', [])
                              if isinstance(row, dict) and row.get('cloud_id')
                              and row.get('book_id') is not None
                              and row.get('book_uuid')}
            except (OSError, ValueError, TypeError, KeyError):
                mapped = {}
            try:
                aliases = json.loads(device_aliases_path.read_text(encoding='utf-8'))
                if (aliases.get('schema_version') == 1
                        and aliases.get('library_id') == self.library_uuid
                        and aliases.get('folder_id') == self.connected[1]):
                    for alias in aliases.get('links', ()):
                        if (isinstance(alias, dict) and alias.get('cloud_id')
                                and alias.get('book_id') is not None and alias.get('book_uuid')):
                            mapped[alias['cloud_id']] = alias
                            device_alias_count += 1
            except (OSError, ValueError, TypeError, KeyError):
                pass
            documents = {}
            mapped_count = 0
            revision_mismatch_count = 0
            mapped_book_ids = set()
            inventory_cloud_ids = set()
            for row in inventory['documents']:
                extension = row['format']
                if row['scope'] != 'active' or extension not in self.FORMATS:
                    continue
                inventory_cloud_ids.add(row['cloud_id'])
                path = f'{UUID(row["cloud_id"])}.{extension}'
                if path in documents:
                    raise ValueError('Cloud-Dokument-ID ist mehrdeutig.')
                link = mapped.get(row['cloud_id'])
                linked_book_id = link.get('book_id') if isinstance(link, dict) else None
                linked_book_uuid = link.get('book_uuid') if isinstance(link, dict) else None
                if link is not None and link.get('cloud_revision') != row['cloud_revision']:
                    revision_mismatch_count += 1
                if (link and (link.get('format') != extension
                              or not isinstance(linked_book_id, int)
                              or isinstance(linked_book_id, bool)
                              or linked_book_id < 1
                              or not isinstance(linked_book_uuid, str)
                              or not linked_book_uuid)):
                    link = None
                if link is not None:
                    try:
                        UUID(linked_book_uuid)
                    except (ValueError, TypeError, AttributeError):
                        link = None
                metadata = Metadata((link or {}).get('calibre_title') or row['name'],
                                    (link or {}).get('calibre_authors') or row.get('authors') or ['Unknown'])
                metadata.tags = row['tags']
                book = Book('', path, size=row.get('size_bytes') or 0, other=metadata)
                # Calibre's native "On device" state is keyed by this database ID.
                # Titles/authors alone only match a subset when metadata has drifted.
                if link is not None:
                    book.db_id = linked_book_id
                    # Calibre 9.20 checks the device book UUID before title
                    # matching. db_id alone is only considered within a title
                    # match, which fails after a local title edit.
                    book.uuid = linked_book_uuid
                    mapped_count += 1
                    mapped_book_ids.add(linked_book_id)
                if row.get('last_modified_ms'):
                    book.datetime = gmtime(row['last_modified_ms'] / 1000)
                books.append(book)
                documents[path] = row
            self._trace('device_book_list_built', inventory_documents=len(inventory['documents']),
                        displayed_books=len(books), mapped_links=mapped_count,
                        mapped_calibre_ids=len(mapped_book_ids),
                        cloud_revision_mismatches=revision_mismatch_count,
                        mapping_file_exists=mapping_path.is_file(),
                        mapping_library_matches=(mapping.get('library_id') == self.library_uuid
                                                 if 'mapping' in locals() else False),
                        mapping_folder_matches=(mapping.get('folder_id') == self.connected[1]
                                                if 'mapping' in locals() else False),
                        mapping_link_rows=(len(mapping.get('links', ()))
                                           if 'mapping' in locals() else 0),
                        cloud_mapping_id_overlap=len(inventory_cloud_ids.intersection(mapped)),
                        device_alias_file_exists=device_aliases_path.is_file(),
                        device_alias_count=device_alias_count)
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.documents = {}
            raise DeviceError(str(error)) from error
        self.documents = documents
        return books

    def get_file(self, path, outfile, end_session=True):
        if self.adapter is None or path not in self.documents:
            raise DeviceError('Cloud-Dokument fehlt. Geräteansicht aktualisieren.')
        try:
            self.adapter.download(self.documents[path], outfile)
        except (OSError, ValueError) as error:
            raise DeviceError(str(error)) from error

    def prepare_addable_books(self, paths):
        root = Path(PersistentTemporaryDirectory(prefix='remarkable-cloud-import-'))
        results = []
        for index, path in enumerate(paths):
            output = None
            try:
                row = self.documents.get(path)
                if row is None:
                    raise DeviceError('Cloud-Dokument fehlt. Geräteansicht aktualisieren.')
                name = sanitize_file_name(row['name'][:120]).strip('. ') or 'Buch'
                directory = root / str(index)
                directory.mkdir()
                output = directory / f'{name}.{row["format"]}'
                with output.open('xb') as stream:
                    self.get_file(path, stream)
            except (OSError, DeviceError) as error:
                if output is not None:
                    output.unlink(missing_ok=True)
                results.append((path, error, traceback.format_exc()))
            else:
                results.append(str(output))
        return results

    def sync_booklists(self, booklists, end_session=True):
        pass

    def upload_books(self, files, names, on_card=None, end_session=True, metadata=None):
        if self.adapter is None or on_card is not None:
            raise DeviceError('Cloud-Gerät ist nicht verbunden oder unterstützt keine Speicherkarte.')
        if len(files) != len(names) or (metadata is not None and len(metadata) != len(files)):
            raise DeviceError('Calibre hat eine unvollständige Auswahlliste übergeben.')
        prepared = []
        existing_names = {str(row.get('name') or '') for row in self.documents.values()
                          if row.get('scope') == 'active'}
        selected_names = set()
        for index, (path, requested_name) in enumerate(zip(files, names)):
            mi = metadata[index] if metadata is not None else Metadata(Path(requested_name).stem, ['Unknown'])
            extension = Path(path).suffix.lower().lstrip('.')
            if extension not in self.FORMATS:
                raise DeviceError(f'Upload nicht gestartet: „{requested_name}“ ist kein EPUB oder PDF.')
            display_name = str(getattr(mi, 'title', '') or Path(requested_name).stem).strip()
            if not display_name or len(display_name) > 200 or any(ord(char) < 32 for char in display_name):
                raise DeviceError(f'Upload nicht gestartet: ungültiger Titel für „{requested_name}“.')
            tags = list(getattr(mi, 'tags', None) or [])
            invalid_tags = [tag for tag in tags if not isinstance(tag, str) or not tag or tag.strip() != tag
                            or len(tag) > 20 or any(ord(char) < 32 for char in tag)]
            if invalid_tags:
                values = ', '.join(repr(tag) for tag in invalid_tags)
                raise DeviceError(f'Upload nicht gestartet: Tags für „{display_name}“ sind leer, ungültig '
                                  f'oder länger als 20 Zeichen: {values}')
            if display_name in existing_names or display_name in selected_names:
                raise DeviceError(f'Upload nicht gestartet: „{display_name}“ existiert bereits im Zielordner '
                                  'oder ist in der Auswahl doppelt. Benenne das Buch um oder aktualisiere die Cloud-Ansicht.')
            selected_names.add(display_name)
            prepared.append((path, requested_name, mi, extension, display_name))

        locations = []
        for path, requested_name, mi, extension, display_name in prepared:
            try:
                receipt = self.adapter.upload_selected(path, display_name, mi)
                cloud_id = str(UUID(receipt['cloud_id']))
                if receipt.get('format') != extension:
                    raise ValueError('Cloud-Beleg meldet ein anderes Format.')
                cloud_path = f'{cloud_id}.{extension}'
                size = os.path.getsize(path)
                modified = gmtime()
                device_metadata = Metadata(display_name, list(getattr(mi, 'authors', None) or ['Unknown']))
                device_metadata.tags = list(getattr(mi, 'tags', None) or [])
                book = Book('', cloud_path, size=size, other=device_metadata)
                book.datetime = modified
                self.documents[cloud_path] = {
                    'cloud_id': cloud_id, 'cloud_revision': receipt['revision'],
                    'format': extension, 'name': display_name, 'tags': device_metadata.tags,
                    'authors': device_metadata.authors, 'size_bytes': size, 'scope': 'active',
                }
                locations.append((cloud_path, size, modified))
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise DeviceError(f'Upload angehalten; bereits bestätigte Bücher bleiben übertragen: {error}') from error
        return locations

    @classmethod
    def add_books_to_metadata(cls, locations, metadata, booklists):
        if len(locations) != len(metadata):
            raise ValueError('Cloud-Upload-Belege und Calibre-Metadaten passen nicht zusammen.')
        main = booklists[0]
        for location, mi in zip(locations, metadata):
            path, size, modified = location
            if any(existing.path == path for existing in main):
                continue
            item = Metadata(mi.title, list(mi.authors or ['Unknown']))
            item.tags = list(mi.tags or [])
            book = Book('', path, size=size, other=item)
            book.datetime = modified
            main.append(book)

    @classmethod
    def remove_books_from_metadata(cls, paths, booklists):
        """Remove deleted Cloud entries from Calibre's in-memory device listing.

        Calibre calls this after ``delete_books`` succeeds.  Updating the list
        passed to the device workflow avoids waiting for another inventory
        read before the deleted documents disappear from the device view.
        """
        deleted = set(paths)
        for booklist in booklists:
            if booklist is None:
                continue
            booklist[:] = [book for book in booklist if book.path not in deleted]

    def delete_books(self, paths, end_session=True):
        if self.adapter is None:
            raise DeviceError('reMarkable Cloud ist nicht verbunden. Geräteansicht aktualisieren.')
        if not paths:
            return
        selected = []
        for path in paths:
            row = self.documents.get(path)
            if (row is None or row.get('scope') != 'active'
                    or row.get('format') not in self.FORMATS
                    or path != f'{row.get("cloud_id")}.{row.get("format")}'):
                raise DeviceError('Auswahl enthält ein unbekanntes oder nicht aktives Cloud-Buch. '
                                  'Nichts wurde verschoben.')
            try:
                if path != f'{UUID(row["cloud_id"])}.{row["format"]}' or not row.get('cloud_revision'):
                    raise ValueError('ungültige Cloud-ID oder fehlende Revision')
            except (ValueError, KeyError, TypeError) as error:
                raise DeviceError('Cloud-Zuordnung ist veraltet oder ungültig. '
                                  'Geräteansicht aktualisieren; nichts wurde verschoben.') from error
            selected.append(row)
        try:
            self.adapter.trash_selected(selected)
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise DeviceError(f'Cloud-Bücher konnten nicht vollständig in den Papierkorb verschoben werden: {error}') from error
        for path in paths:
            self.documents.pop(path, None)
        self.initial_inventory = None
