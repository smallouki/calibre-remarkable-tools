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
from qt.core import QTimer

from .adapter import CloudAdapter


class RemarkableCloud(DevicePlugin):
    name = 'reMarkable Cloud'
    gui_name = name
    description = 'reMarkable Cloud-Bücher anzeigen und Originaldateien nach Calibre kopieren.'
    author = 'OpenAI'
    version = (0, 2, 14)
    minimum_calibre_version = (9, 18, 0)
    supported_platforms = ['osx', 'linux']
    MANAGES_DEVICE_PRESENCE = False
    FORMATS = ['epub', 'pdf']
    CAN_SET_METADATA = []
    BACKLOADING_ERROR_MESSAGE = None

    def __init__(self, plugin_path):
        super().__init__(plugin_path)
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
        self._connect_job_scheduled = False
        self._trace('plugin_instance_initialized', version='0.2.14')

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
        return ConfigWidget(self.preferences)

    def is_customizable(self):
        return True

    def save_settings(self, widget):
        with self.preferences:
            self.preferences['enabled'] = widget.enabled.isChecked()
            self.preferences['adapter'] = widget.executable.text().strip()
            self.preferences['folder_id'] = widget.folder.currentData()
            self.preferences['folder_name'] = widget.folder.currentText()
        self.ejected = self.failed = None

    def configured_device(self):
        executable = Path(self.preferences.get('adapter') or '').expanduser()
        try:
            folder = str(UUID(self.preferences.get('folder_id') or ''))
        except ValueError:
            return None
        if not (self.preferences.get('enabled') and executable.is_absolute()
                and executable.is_file() and os.access(executable, os.X_OK)):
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
                    self._connect_job_scheduled = False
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
        self._trace('open_called', configured=connected_device == self.configured_device())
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
        self._trace('open_succeeded', document_count=len(inventory.get('documents', ())))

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
            if not job.failed:
                self._schedule_device_connection(gui, device_manager, key)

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

    def _schedule_device_connection(self, gui, device_manager, key):
        """Ask Calibre's device thread to open this virtual device after inventory."""
        with self._inventory_lock:
            if self._connect_job_scheduled:
                return
            self._connect_job_scheduled = True

        def connect():
            if device_manager.is_device_connected:
                already_connected = device_manager.connected_device is self
                self._trace('device_connect_skipped', already_connected=already_connected,
                            other_device_connected=not already_connected)
                return
            self._trace('device_connect_started')
            device_manager.do_connect([(self, key)], device_kind='device')
            self._trace('device_connect_finished', connected=device_manager.connected_device is self)

        def submit_connection_job():
            try:
                device_manager.create_job(
                    connect,
                    lambda _job: None,
                    description='reMarkable Cloud: Gerät verbinden',
                )
                self._trace('device_connect_queued')
            except Exception as error:
                self._report_connection_schedule_error(device_manager, error)

        try:
            QTimer.singleShot(0, gui, submit_connection_job)
            self._trace('device_connect_dispatch_requested')
        except Exception as error:
            self._report_connection_schedule_error(device_manager, error)

    def _report_connection_schedule_error(self, device_manager, error):
        with self._inventory_lock:
            self._connect_job_scheduled = False
        message = str(error)[:500]
        self._trace('device_connect_schedule_failed', error_type=type(error).__name__, error=message)
        try:
            device_manager.open_feedback_msg(
                self.get_gui_name(),
                OpenFeedback(f'Calibre konnte reMarkable Cloud nicht verbinden: {message}'),
            )
        except Exception as feedback_error:
            self._trace('device_connect_feedback_failed',
                        error_type=type(feedback_error).__name__)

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
            try:
                mapping = json.loads(mapping_path.read_text(encoding='utf-8'))
                if (mapping.get('schema_version') == 1 and mapping.get('library_id') == self.library_uuid
                        and mapping.get('folder_id') == self.connected[1]):
                    mapped = {row['cloud_id']: row for row in mapping.get('links', [])
                              if row.get('cloud_revision') and row.get('calibre_title')}
            except (OSError, ValueError, TypeError, KeyError):
                mapped = {}
            documents = {}
            for row in inventory['documents']:
                extension = row['format']
                if row['scope'] != 'active' or extension not in self.FORMATS:
                    continue
                path = f'{UUID(row["cloud_id"])}.{extension}'
                if path in documents:
                    raise ValueError('Cloud-Dokument-ID ist mehrdeutig.')
                link = mapped.get(row['cloud_id'])
                if link and (link['cloud_revision'] != row['cloud_revision'] or link['format'] != extension):
                    link = None
                metadata = Metadata((link or {}).get('calibre_title') or row['name'],
                                    (link or {}).get('calibre_authors') or row.get('authors') or ['Unknown'])
                metadata.tags = row['tags']
                book = Book('', path, size=row.get('size_bytes') or 0, other=metadata)
                if row.get('last_modified_ms'):
                    book.datetime = gmtime(row['last_modified_ms'] / 1000)
                books.append(book)
                documents[path] = row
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
        locations = []
        for index, (path, requested_name) in enumerate(zip(files, names)):
            mi = metadata[index] if metadata is not None else Metadata(Path(requested_name).stem, ['Unknown'])
            try:
                extension = Path(path).suffix.lower().lstrip('.')
                if extension not in self.FORMATS:
                    raise ValueError('Nur EPUB und PDF können übertragen werden.')
                display_name = str(getattr(mi, 'title', '') or Path(requested_name).stem).strip()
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

    def delete_books(self, paths, end_session=True):
        raise DeviceError('Das Löschen über die Cloud-Geräteansicht ist deaktiviert.')
