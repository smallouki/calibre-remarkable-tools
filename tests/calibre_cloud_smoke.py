"""Smoke test of the installed driver and Calibre's native import callback."""
import io
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

from calibre.customize.ui import initialized_plugins
from calibre.devices.errors import DeviceError, OpenFeedback
from calibre.gui2.device import DeviceManager
from calibre.gui2 import Application
from calibre.ebooks.metadata.book.base import Metadata
from calibre.library import db
from qt.core import QMessageBox
from calibre_plugins.remarkable_smart_export.cloud_import import plan_cloud_imports, apply_cloud_imports


def check(condition, message):
    if not condition:
        raise AssertionError(message)



root = Path(sys.argv[-1])
folder_id = '00000000-0000-0000-0000-000000000001'
child_id = '00000000-0000-0000-0000-000000000002'
epub_id = '00000000-0000-0000-0000-000000000003'
pdf_id = '00000000-0000-0000-0000-000000000004'
uploaded_id = '00000000-0000-0000-0000-000000000005'
revision = 'a' * 64
payload = b'unchanged source'
digest = hashlib.sha256(payload).hexdigest()
inventory = {
    'schema_version': 1, 'root_folder_id': folder_id,
    'unreadable_count': 0, 'unknown_scope_count': 0, 'body_hash_unavailable_count': 0,
    'documents': [
        {'scope': 'active', 'format': 'epub', 'cloud_id': epub_id, 'parent_folder_id': child_id,
         'cloud_revision': revision, 'name': 'EPUB im Unterordner', 'tags': ['Quelle:Calibre'],
         'size_bytes': len(payload), 'authors': ['Fixture Author'], 'original_body_sha256': digest},
        {'scope': 'active', 'format': 'pdf', 'cloud_id': pdf_id, 'parent_folder_id': folder_id,
         'cloud_revision': revision, 'name': 'PDF / Test', 'tags': []},
        {'scope': 'trash', 'format': 'epub', 'cloud_id': 'trashed'},
        {'scope': 'active', 'format': 'notebook', 'cloud_id': 'notebook'},
    ],
}
fixture = root / 'fake-cloud-adapter'
fixture.write_text(f'''#!/usr/bin/env python3
import json
from pathlib import Path
import sys

command, *args = sys.argv[1:]
def argument(flag):
    return args[args.index(flag) + 1]

if command == 'apply-tag-plan':
    assert '--apply' in args
    plan = json.loads(Path(argument('--input')).read_text())
    assert plan['folder_id'] == {folder_id!r}
    print(json.dumps({{'folder_id': plan['folder_id'], 'documents': [
        {{'cloud_id': row['cloud_id'], 'cloud_revision': 'b' * 64, 'tags': row['before'] + row['add']}}
        for row in plan['documents']
    ]}}))
elif command == 'inventory':
    assert argument('--folder-id') == {folder_id!r}
    output = Path(argument('--output'))
    report = {inventory!r}
    if '--with-body-hashes' in args:
        report = dict(report, documents=[row for row in report['documents'] if row['cloud_id'] == {epub_id!r}])
    output.write_text(json.dumps(report))
elif command == 'fetch-book':
    assert argument('--folder-id') == {folder_id!r}
    output = Path(argument('--output'))
    assert argument('--id') in ({epub_id!r}, {pdf_id!r})
    assert argument('--revision') == {revision!r}
    output.write_bytes({payload!r})
elif command == 'fetch-batch':
    assert argument('--folder-id') == {folder_id!r}
    manifest = json.loads(Path(argument('--manifest')).read_text())
    report = []
    for row in manifest['documents']:
        assert row['cloud_id'] in ({epub_id!r}, {pdf_id!r})
        assert row['cloud_revision'] == {revision!r}
        Path(row['output']).write_bytes({payload!r})
        report.append({{'cloud_id': row['cloud_id'], 'name': row['name'], 'output': row['output'],
                       'attempts': None, 'status': 'downloaded', 'error': None}})
    Path(argument('--report')).write_text(json.dumps({{'schema_version': 1,
        'folder_id': manifest['folder_id'], 'documents': report}}))
elif command == 'upload-selected':
    assert argument('--folder-id') == {folder_id!r}
    metadata = json.loads(argument('--metadata'))
    assert 'Fixture upload' in metadata['tags']
    print(json.dumps({{'cloud_id': {uploaded_id!r}, 'format': Path(argument('--input')).suffix[1:],
                      'revision': 'c' * 64}}))
else:
    raise AssertionError(command)
''', encoding='utf-8')
fixture.chmod(0o700)

driver = next(plugin for plugin in initialized_plugins() if plugin.name == 'reMarkable Cloud')
driver_module = __import__(driver.__class__.__module__, fromlist=['CloudAdapter'])
check(driver.is_customizable(), 'driver.is_customizable()')
check(not driver.MANAGES_DEVICE_PRESENCE,
      'Cloud driver must use Calibre managed-device detection instead of USB scanning')
check(driver.detect_managed_devices(()) is None, 'driver.detect_managed_devices(()) is None')
silent_fallback_calls = []
with patch('calibre.gui2.ui.get_gui', return_value=None), \
        patch.object(driver_module, 'monotonic', side_effect=(0, 1, 16)), \
        patch.object(driver_module, 'sleep'):
    try:
        driver.load_inventory_job(SimpleNamespace(executable=Path('/tmp/fake-cloud-adapter'),
                                                  folder=folder_id,
                                                  inventory=lambda: silent_fallback_calls.append(True)))
    except OSError as error:
        check('Auftragsmanager wurde beim Start nicht verfügbar' in str(error),
              'missing startup GUI did not produce an explicit diagnostic')
    else:
        raise AssertionError('Cloud inventory silently ran without the Calibre job manager')
check(not silent_fallback_calls, 'Cloud inventory silently fell back to an invisible direct call')
driver.preferences.update(enabled=True, adapter=str(fixture), folder_id=folder_id)
detected = driver.detect_managed_devices(())
check(detected == (str(fixture), folder_id), 'detected == (str(fixture), folder_id)')
driver.reset(detected_device=detected)

class FakeThreadedJob:
    def __init__(self, type_, description, func, args, kwargs, callback=None, **_):
        from threading import Event
        self.type = type_
        self.description = description
        self.failed = False
        self.exception = None
        self.details = ''
        self.abort = Event()
        self.result = None
        self._func = func
        self._args = args
        self._kwargs = kwargs
        self._callback = callback

    def run(self):
        try:
            self.result = self._func(*self._args, **{
                **self._kwargs,
                'notifications': object(),
                'abort': self.abort,
                'log': object(),
            })
        except Exception as error:
            self.failed = True
            self.exception = error
            self.details = str(error)
        if self._callback:
            self._callback(self)

class FakeJobManager:
    def __init__(self):
        self.jobs = []

    def run_threaded_job(self, job):
        self.jobs.append(job)
        job.run()

class FakeDeviceManager:
    def __init__(self):
        from threading import Event
        self.job_manager = fake_job_manager
        self.is_device_connected = False
        self.connected_device = None
        self.connection_jobs = []
        self.connection_done = Event()

    def create_job(self, func, done, description, args=None, kwargs=None):
        check(callable(done), 'Cloud connection job has no completion callback')
        self.connection_jobs.append(description)
        func(*(args or ()), **(kwargs or {}))

    def do_connect(self, connected_devices, device_kind):
        check(device_kind == 'device', 'Cloud device used the wrong connection kind')
        for plugin, detected in connected_devices:
            plugin.open(detected, 'test-library')
            self.connected_device = plugin
            self.is_device_connected = True
        self.connection_done.set()

class FakeQTimer:
    @staticmethod
    def singleShot(delay, context, callback):
        check(delay == 0, 'Cloud connection was not dispatched immediately')
        callback()

fake_job_manager = FakeJobManager()
fake_device_manager = FakeDeviceManager()
fake_gui = SimpleNamespace(device_manager=fake_device_manager)
with patch('calibre.gui2.ui.get_gui', return_value=fake_gui), \
        patch('calibre.gui2.threaded_jobs.ThreadedJob', FakeThreadedJob), \
        patch.object(driver_module.CloudAdapter, 'inventory', side_effect=OSError('HTTP 429 Too Many Requests')):
    driver.startup()
    check(driver._inventory_event.wait(2), 'startup did not submit and finish its inventory job')
    try:
        driver.open(detected, 'test-library')
    except OpenFeedback as error:
        check('HTTP 429' in str(error), 'connection failure omitted the adapter diagnostic')
    else:
        raise AssertionError('Cloud inventory failure did not produce visible OpenFeedback')
check(fake_job_manager.jobs[-1].description == 'reMarkable Cloud: Cloud-Inventar laden',
      'Cloud inventory was not submitted as a named Calibre job')
check(fake_job_manager.jobs[-1].failed and 'HTTP 429' in fake_job_manager.jobs[-1].details,
      'failed Cloud inventory was not retained as a failed Calibre job')
check(driver.detect_managed_devices(()) is None,
      'failed Cloud connection was automatically retried on every device scan')
detected = driver.detect_managed_devices((), force_refresh=True)
driver.reset(detected_device=detected)
with patch('calibre.gui2.ui.get_gui', return_value=fake_gui), \
        patch('calibre.gui2.threaded_jobs.ThreadedJob', FakeThreadedJob), \
        patch.object(driver_module, 'QTimer', FakeQTimer):
    driver.startup()
    check(driver._inventory_event.wait(2), 'startup did not submit its successful inventory job')
    check(fake_device_manager.connection_done.wait(2),
          'successful inventory did not finish Calibre device connection')
    check(fake_device_manager.connected_device is driver,
          'successful startup inventory did not connect the Cloud device')
    check(fake_device_manager.connection_jobs == ['reMarkable Cloud: Gerät verbinden'],
          'Cloud device connection was not submitted through Calibre device manager')
check(len(fake_job_manager.jobs) == 2, 'successful Cloud connection did not create its Calibre job')
books = driver.books()
check([book.title for book in books] == ['EPUB im Unterordner', 'PDF / Test'], "[book.title for book in books] == ['EPUB im Unterordner', 'PDF / Test']")
check([book.lpath for book in books] == [epub_id + '.epub', pdf_id + '.pdf'], "[book.lpath for book in books] == [epub_id + '.epub', pdf_id + '.pdf']")
check(books[0].tags == ['Quelle:Calibre'] and books[0].authors == ['Fixture Author'], "books[0].tags == ['Quelle:Calibre'] and books[0].authors == ['Fixture Author']")
check(not driver.books('carda'), "not driver.books('carda')")

stream = io.BytesIO()
driver.get_file(books[0].path, stream)
check(stream.getvalue() == payload, 'stream.getvalue() == payload')
paths = DeviceManager._prepare_addable_books(SimpleNamespace(device_or_fail=lambda: driver),
                                             [books[1].path, 'unlisted.epub'])
check(Path(paths[0]).suffix == '.pdf' and Path(paths[0]).read_bytes() == payload, "Path(paths[0]).suffix == '.pdf' and Path(paths[0]).read_bytes() == payload")
check(paths[1][0] == 'unlisted.epub' and isinstance(paths[1][1], DeviceError), "paths[1][0] == 'unlisted.epub' and isinstance(paths[1][1], DeviceError)")

try:
    driver.delete_books([books[0].path])
except DeviceError:
    pass
else:
    raise AssertionError('The read-only driver accepted a Cloud delete')

upload_metadata = Metadata('Fixture upload', ['Fixture Author'])
upload_metadata.tags = ['Fixture upload']
locations = driver.upload_books([paths[0]], ['Fixture upload.pdf'], metadata=[upload_metadata])
check(locations[0][0] == uploaded_id + '.pdf', 'uploaded path does not use Cloud document ID')
driver_books = [books]
driver.add_books_to_metadata(locations, [upload_metadata], driver_books)
check(any(book.path == uploaded_id + '.pdf' for book in driver_books[0]), 'uploaded book was not added to the Calibre device list')
check(any(row['cloud_id'] == uploaded_id for row in driver.documents.values()), 'uploaded Cloud identity was not retained')

driver.eject()
check(driver.detect_managed_devices(()) is None, 'driver.detect_managed_devices(()) is None')

from calibre_plugins.remarkable_smart_export.tag_preview import TagPreviewDialog

app = Application(headless=True)
library = db(str(root / 'tag-preview-library')).new_api
try:
    book_id = library.create_book_entry(Metadata('Local title', ['Fixture Author']))
    source = root / 'tag-preview.epub'
    source.write_bytes(payload)
    library.add_format(book_id, 'EPUB', str(source))
    library.set_field('tags', {book_id: ['Calibre local']})
    mapping = {'schema_version': 1, 'library_id': str(library.library_id), 'folder_id': folder_id,
               'links': [{'book_id': book_id, 'book_uuid': library.field_for('uuid', book_id),
                          'cloud_id': epub_id, 'cloud_name': 'Cloud title', 'format': 'epub', 'sha256': digest}]}
    state = root / 'tag-state' / 'verified.json'
    dialog = TagPreviewDialog(None, library, mapping, fixture, folder_id, state)
    try:
        check(dialog.process.waitForFinished(5000), 'dialog.process.waitForFinished(5000)')
        check(dialog.table.rowCount() == 1, dialog.summary.text())
        check(([dialog.table.item(0, column).text() for column in range(4)] == [
            'Local title', 'Quelle:Calibre', 'Calibre local', '',
        ]), "[dialog.table.item(0, column).text() for column in range(4)] == [\n            'Local title', 'Quelle:Calibre', 'Calibre local', '',\n        ]")
        check(library.field_for('tags', book_id) == ('Calibre local',), 'preview changed tags')
        check(not state.exists(), 'preview created confirmed state')
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            dialog.apply()
        check(dialog.process.waitForFinished(5000), 'apply process did not finish')
        check(state.is_file(), dialog.summary.text())
        check(set(library.field_for('tags', book_id)) == {'Calibre local', 'Quelle:Calibre'},
              'wrong result from native Calibre write')
        stored = json.loads(state.read_text())
        check(stored[epub_id]['tags'] == ['Calibre local', 'Quelle:Calibre'], 'incorrect confirmed state')
    finally:
        dialog.cleanup()
finally:
    library.close()

import_library = db(str(root / 'cloud-import-library')).new_api
try:
    import_source = root / 'incoming.epub'
    import_source.write_bytes(payload)
    document = {'cloud_id': epub_id, 'cloud_revision': revision, 'original_body_sha256': digest,
                'scope': 'active', 'format': 'epub', 'name': 'Incoming Fixture Book',
                'authors': ['Fixture Author'], 'tags': ['Quelle:reMarkable']}
    import_inventory = {'schema_version': 1, 'unreadable_count': 0, 'unknown_scope_count': 0,
                        'documents': [document]}
    plan, = plan_cloud_imports(import_library, import_inventory, {epub_id: import_source})
    check(plan.outcome == 'import', f'expected import plan, got {plan.outcome}: {plan.reason}')
    result = apply_cloud_imports(import_library, [plan])
    check(len(result['imported_book_ids']) == 1, 'Cloud book was not imported')
    imported_id = result['imported_book_ids'][0]
    check(import_library.format_hash(imported_id, 'EPUB') == digest, 'import changed original bytes')
    check('Quelle:reMarkable' in import_library.field_for('tags', imported_id), 'Cloud tags were not preserved')
    check(result['links'][0]['cloud_id'] == epub_id, 'Cloud document identity was not returned')

    # A repeat sees the exact existing format and proposes a link instead of a duplicate.
    repeated, = plan_cloud_imports(import_library, import_inventory, {epub_id: import_source})
    check(repeated.outcome == 'link', f'repeated import was not idempotent: {repeated.outcome}')
    repeated_result = apply_cloud_imports(import_library, [repeated])
    check(not repeated_result['imported_book_ids'], 'repeat created a duplicate Calibre book')

    # A user may skip an unavailable document and still review/import the rest.
    skipped_inventory = dict(import_inventory, documents=[dict(document, cloud_id='skipped-book')])
    skipped, = plan_cloud_imports(import_library, skipped_inventory, {}, skipped_cloud_ids={'skipped-book'})
    check(skipped.outcome == 'review' and skipped.path is None,
          'skipped Cloud book was not retained as an explicit review item')
    skipped_result = apply_cloud_imports(import_library, [skipped])
    check(len(skipped_result['review']) == 1 and not skipped_result['imported_book_ids'],
          'skipped Cloud book was imported or lost from review')
finally:
    import_library.close()
