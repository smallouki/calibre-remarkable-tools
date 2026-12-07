"""Smoke test of the installed driver and Calibre's native import callback."""
import io
import hashlib
import json
import subprocess
from queue import Queue
from dataclasses import replace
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
from calibre.utils.config import config_dir
from qt.core import QMessageBox, QProcess
from calibre_plugins.remarkable_smart_export.cloud_import import plan_cloud_imports, apply_cloud_imports
from calibre_plugins.remarkable_smart_export.action import SmartExportAction
from calibre_plugins.remarkable_smart_export.config import resolve_cloud_folder_id
from calibre_plugins.remarkable_smart_export.duplicates import (
    apply_duplicate_plan, duplicate_groups, move_to_trash, open_duplicate_review,
)
from calibre_plugins.remarkable_smart_export.reading_sync import apply_reading_state, _ensure_position_column
from calibre_plugins.remarkable_smart_export.cloud_formats import (
    apply_cloud_formats, ensure_cloud_formats_column,
)
from calibre_plugins.remarkable_smart_export.full_sync import start_full_sync
from calibre_plugins.remarkable_smart_export.core.format_hash import format_sha256
from calibre_plugins.remarkable_smart_export.background_sync import reconcile_cloud_books
from calibre_plugins.remarkable_smart_export.tag_background import reconcile_tags
from calibre_plugins.remarkable_cloud_driver.adapter import CloudAdapter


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
check(resolve_cloud_folder_id(None, folder_id) == folder_id,
      'missing Smart Export folder preference did not fall back to the Cloud driver folder')
try:
    resolve_cloud_folder_id(folder_id, 'not-a-uuid')
except ValueError as error:
    check('reMarkable-Cloud-Treiber' in str(error), 'invalid Cloud folder ID lacks a useful source diagnostic')
else:
    raise AssertionError('invalid Cloud driver folder UUID was accepted')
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
import os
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
elif command == 'register':
    assert args[-1] == '--code-stdin'
    assert sys.stdin.read().strip() == 'abcdefgh'
    Path(argument('--output')).write_text('x' * 128)
    print(json.dumps({{'status': 'registered'}}))
elif command == 'inventory':
    output = Path(argument('--output'))
    if '--all-folders' in args:
        token_path = Path(os.environ['REMARKABLE_DEVICE_TOKEN_FILE'])
        assert token_path.is_file()
        report = {{'schema_version': 1, 'root_folder_id': None, 'folders': [
            {{'cloud_id': {folder_id!r}, 'parent_folder_id': None, 'name': 'Bücher', 'scope': 'active'}}
        ], 'documents': [], 'unreadable_count': 0, 'unknown_scope_count': 0}}
    else:
        assert argument('--folder-id') == {folder_id!r}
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
        report.append({{'cloud_id': row['cloud_id'], 'cloud_revision': row['cloud_revision'],
                       'name': row['name'], 'output': row['output'],
                       'attempts': None, 'status': 'downloaded', 'error': None}})
    Path(argument('--report')).write_text(json.dumps({{'schema_version': 1,
        'folder_id': manifest['folder_id'], 'documents': report}}))
elif command == 'reading-state':
    assert argument('--folder-id') == {folder_id!r}
    manifest = json.loads(Path(argument('--manifest')).read_text())
    assert manifest['folder_id'] == {folder_id!r}
    Path(argument('--output')).write_text(json.dumps({{'schema_version': 1,
        'folder_id': manifest['folder_id'], 'documents': [
                {{'cloud_id': row['cloud_id'], 'cloud_revision': row['cloud_revision'],
                  'body_sha256': {digest!r},
                  'format': row['format'], 'last_opened_index': 8, 'page_count': 100,
              'annotations': [{{'kind': 'text_highlight', 'source': 'highlights',
                               'text': 'A marked passage', 'color': 'Yellow',
                               'page_index': 8, 'source_page': 8, 'start': 12, 'length': 16,
                               'rectangles': [{{'x': 10.0, 'y': 20.0, 'width': 30.0, 'height': 4.0}}]}}]}}
            for row in manifest['documents']
        ]}}))
elif command == 'upload-selected':
    assert argument('--folder-id') == {folder_id!r}
    metadata = json.loads(argument('--metadata'))
    assert 'Fixture upload' in metadata['tags']
    print(json.dumps({{'cloud_id': {uploaded_id!r}, 'format': Path(argument('--input')).suffix[1:],
                      'revision': 'c' * 64}}))
elif command == 'trash-selected':
    assert argument('--folder-id') == {folder_id!r}
    plan = json.loads(Path(argument('--manifest')).read_text())
    assert plan['folder_id'] == {folder_id!r}
    assert all(row['cloud_id'] in ({epub_id!r}, {pdf_id!r}) for row in plan['documents'])
    assert all(row['cloud_revision'] == {revision!r} and row['format'] in ('epub', 'pdf')
               for row in plan['documents'])
    Path(argument('--report')).write_text(json.dumps({{'schema_version': 1,
        'folder_id': plan['folder_id'], 'documents': [
            {{'cloud_id': row['cloud_id'], 'scope': 'trash'}} for row in plan['documents']
        ]}}))
elif command == 'apply-reading-state':
    assert argument('--folder-id') == {folder_id!r}
    manifest = json.loads(Path(argument('--manifest')).read_text())
    assert manifest['folder_id'] == {folder_id!r}
    apply = '--apply' in sys.argv
    result = {{'schema_version': 1, 'folder_id': manifest['folder_id'],
        'mode': 'applied' if apply else 'dry_run',
        'planned': [{{'cloud_id': row['cloud_id'], 'name': 'Fixture', 'format': row['format'],
                     'last_opened_index': row['last_opened_index'],
                     'annotations': len(row['annotations'])}} for row in manifest['documents']],
        'position_updates': 1 if apply else 0, 'highlights_added': 1 if apply else 0,
        'unchanged': 0, 'errors': []}}
    Path(argument('--report')).write_text(json.dumps(result))
    print(json.dumps(result))
else:
    raise AssertionError(command)
''', encoding='utf-8')
fixture.chmod(0o700)

driver = next(plugin for plugin in initialized_plugins() if plugin.name == 'reMarkable Cloud')
driver_module = __import__(driver.__class__.__module__, fromlist=['CloudAdapter'])
adapter_module = __import__(driver.__class__.__module__ + '.adapter', fromlist=['token_file_path'])
bundled_adapter = adapter_module.bundled_adapter_path(str(driver.plugin_path))
check(bundled_adapter is not None and bundled_adapter.is_file()
      and bundled_adapter.stat().st_mode & 0o111,
      f'Cloud plugin did not extract its bundled executable adapter; plugin path: {driver.plugin_path}')
adapter_help = subprocess.run([str(bundled_adapter), '--help'], check=True,
                              capture_output=True, text=True, timeout=10)
check('inventory' in adapter_help.stdout,
      'bundled Cloud adapter did not start or print its command help')
from calibre_plugins.remarkable_smart_export.config import cloud_adapter_executable
check(cloud_adapter_executable() == bundled_adapter,
      'Smart Export did not resolve the adapter bundled in the installed Cloud plugin')
missing_credential = root / 'missing-calibre-device-token'
with patch.object(adapter_module, 'token_file_path', return_value=missing_credential), \
        patch.object(Path, 'home', side_effect=AssertionError('Calibre must not inspect ~/.rmapi')):
    check(not adapter_module.has_credentials(),
          'Calibre treated a credential outside its configuration as its account token')
    auth_probe = QProcess()
    adapter_module.configure_process_auth(auth_probe)
    check(auth_probe.processEnvironment().value('REMARKABLE_DEVICE_TOKEN_FILE') == str(missing_credential),
          'Calibre did not explicitly pass its own token path when the token is missing')

class MenuItem:
    def __init__(self):
        self.visible = None

    def setVisible(self, visible):
        self.visible = visible

login_item = MenuItem()
cloud_items = [MenuItem(), MenuItem()]
menu_probe = SimpleNamespace(login_action=login_item, cloud_actions=cloud_items,
                             cloud_authenticated=SmartExportAction.cloud_authenticated)
with patch.object(adapter_module, 'has_credentials', return_value=False):
    SmartExportAction.update_cloud_menu(menu_probe)
check(login_item.visible and all(not item.visible for item in cloud_items),
      'logged-out Smart Export menu did not limit its visible entries to login')
with patch.object(adapter_module, 'has_credentials', return_value=True):
    SmartExportAction.update_cloud_menu(menu_probe)
check(not login_item.visible and all(item.visible for item in cloud_items),
      'authenticated Smart Export menu did not expose Cloud actions')

credential_file = adapter_module.token_file_path()
credential_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
credential_file.write_text('fixture-device-token', encoding='utf-8')
credential_file.chmod(0o600)
check(driver_module.CloudAdapter.__module__ == 'calibre_plugins.remarkable_cloud_driver.adapter',
      'CloudAdapter import path does not resolve to the installed Cloud driver package')
reading_adapter = driver_module.CloudAdapter(fixture, folder_id)
with patch('calibre_plugins.remarkable_cloud_driver.adapter.subprocess.run',
           side_effect=subprocess.CalledProcessError(2, ['fake'], stderr='Error: tag exceeds 20 characters')):
    try:
        reading_adapter.upload_selected(Path('/tmp/test.epub'), 'Upload detail', Metadata('Upload detail', ['A']))
    except OSError as error:
        check('tag exceeds 20 characters' in str(error), 'Cloud upload error detail was discarded')
    else:
        raise AssertionError('failed upload unexpectedly returned a receipt')
reading_report = reading_adapter.reading_state([{'cloud_id': epub_id, 'cloud_revision': revision,
                                                  'format': 'epub'}])
check(reading_report['documents'][0]['annotations'][0]['text'] == 'A marked passage',
      'reading-state CloudAdapter contract did not preserve the returned highlight')
write_plan = root / 'reading-write-plan.json'
write_plan.write_text(json.dumps({'schema_version': 1, 'folder_id': folder_id, 'documents': [{
    'cloud_id': epub_id, 'cloud_revision': revision, 'format': 'epub', 'body_sha256': digest,
    'last_opened_index': 8, 'annotations': reading_report['documents'][0]['annotations'],
}]}))
dry_write = reading_adapter.apply_reading_state(write_plan, root / 'reading-dry-run.json')
applied_write = reading_adapter.apply_reading_state(write_plan, root / 'reading-applied.json', apply=True)
check(dry_write['mode'] == 'dry_run' and applied_write['mode'] == 'applied'
      and applied_write['highlights_added'] == 1,
      'reading-state apply did not validate dry-run and applied receipts')
check(driver.is_customizable(), 'driver.is_customizable()')
check(driver.MANAGES_DEVICE_PRESENCE,
      'Cloud driver must report presence through Calibre managed-device detection')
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
# The functional device tests below use the fake adapter. Bundle extraction
# and execution were verified above against the actual installed plugin ZIP.
driver_module.resolve_adapter_executable = lambda legacy_path=None, plugin_archive=None: (
    Path(legacy_path) if legacy_path else None
)
detected = driver.detect_managed_devices(())
check(detected == (str(fixture), folder_id), 'detected == (str(fixture), folder_id)')
driver.reset(detected_device=detected)

class FakeThreadedJob:
    def __init__(self, type_, description, func, args, kwargs, callback=None, **_):
        from threading import Event
        self.type = type_
        self.description = description
        self.failed = False
        self.killed = False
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
                'notifications': Queue(),
                'abort': self.abort,
                'log': lambda *_args, **_kwargs: None,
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

fake_job_manager = FakeJobManager()
fake_gui = SimpleNamespace(device_manager=SimpleNamespace(job_manager=fake_job_manager))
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
        patch('calibre.gui2.threaded_jobs.ThreadedJob', FakeThreadedJob):
    driver.startup()
    check(driver._inventory_event.wait(2), 'startup did not submit its successful inventory job')
    detected = driver.detect_managed_devices(())
    check(detected == (str(fixture), folder_id),
          'Calibre managed-device detection did not return the configured Cloud device')
    driver.open(detected, None)
    driver.set_library_info('Alexandria', 'test-library', None)
    check(driver.library_uuid == 'test-library',
          'Calibre library information did not update the active Cloud-device context')
check(len(fake_job_manager.jobs) == 2, 'Cloud inventory was not submitted as a Calibre job')
mapping_path = (Path(config_dir) / 'plugins' / 'remarkable-tag-state' / 'test-library'
                / f'{folder_id}.mapping.json')
mapping_path.parent.mkdir(parents=True, exist_ok=True)
mapping_path.write_text(json.dumps({
    'schema_version': 1, 'library_id': 'test-library', 'folder_id': folder_id,
    'links': [
        # A changed Cloud revision must not discard the stable Calibre link.
        {'cloud_id': epub_id, 'cloud_revision': 'b' * 64, 'format': 'epub',
         'book_id': 744, 'book_uuid': '00000000-0000-0000-0000-000000000744',
         'calibre_title': 'EPUB im Unterordner', 'calibre_authors': ['Fixture Author']},
        # A missing cached display title must not discard the stable UUID either.
        {'cloud_id': pdf_id, 'cloud_revision': 'b' * 64, 'format': 'pdf',
         'book_id': 799, 'book_uuid': '00000000-0000-0000-0000-000000000799',
         'calibre_title': 'Stale PDF title', 'calibre_authors': ['Old author']},
    ],
}), encoding='utf-8')
alias_path = mapping_path.with_name(f'{folder_id}.device-aliases.json')
alias_path.write_text(json.dumps({
    'schema_version': 1, 'library_id': 'test-library', 'folder_id': folder_id,
    'links': [{'cloud_id': pdf_id, 'format': 'pdf', 'book_id': 745,
               'book_uuid': '00000000-0000-0000-0000-000000000745',
               'calibre_title': 'PDF / Test', 'calibre_authors': ['Fixture Author']}],
}), encoding='utf-8')
books = driver.books()
check([book.title for book in books] == ['EPUB im Unterordner', 'PDF / Test'], "[book.title for book in books] == ['EPUB im Unterordner', 'PDF / Test']")
check([book.lpath for book in books] == [epub_id + '.epub', pdf_id + '.pdf'], "[book.lpath for book in books] == [epub_id + '.epub', pdf_id + '.pdf']")
check([book.db_id for book in books] == [744, 745],
      'Cloud inventory did not pass the saved Calibre book IDs to Calibre device matching')
check([book.uuid for book in books] == [
    '00000000-0000-0000-0000-000000000744',
    '00000000-0000-0000-0000-000000000745',
], 'Cloud inventory did not pass the stable Calibre book UUIDs to Calibre device matching')
check(books[1].title == 'PDF / Test',
      'device-only alias did not override the stale display metadata')
check(books[0].tags == ['Quelle:Calibre'] and books[0].authors == ['Fixture Author'], "books[0].tags == ['Quelle:Calibre'] and books[0].authors == ['Fixture Author']")
check(not driver.books('carda'), "not driver.books('carda')")

stream = io.BytesIO()
driver.get_file(books[0].path, stream)
check(stream.getvalue() == payload, 'stream.getvalue() == payload')
paths = DeviceManager._prepare_addable_books(SimpleNamespace(device_or_fail=lambda: driver),
                                             [books[1].path, 'unlisted.epub'])
check(Path(paths[0]).suffix == '.pdf' and Path(paths[0]).read_bytes() == payload, "Path(paths[0]).suffix == '.pdf' and Path(paths[0]).read_bytes() == payload")
check(paths[1][0] == 'unlisted.epub' and isinstance(paths[1][1], DeviceError), "paths[1][0] == 'unlisted.epub' and isinstance(paths[1][1], DeviceError)")

driver.delete_books([books[0].path])
check(books[0].path not in driver.documents,
      'trashed Cloud book remained in the active device inventory')
remaining_device_books = list(books)
driver.remove_books_from_metadata([books[0].path], (remaining_device_books,))
check(all(book.path != books[0].path for book in remaining_device_books),
      'Calibre in-memory device list retained a trashed Cloud book')
try:
    driver.delete_books(['unlisted.epub'])
except DeviceError as error:
    check('Nichts wurde verschoben' in str(error),
          'unknown device path did not fail before the Cloud write')
else:
    raise AssertionError('The Cloud driver accepted a path outside the selected inventory')

upload_metadata = Metadata('Fixture upload', ['Fixture Author'])
upload_metadata.tags = ['Fixture upload']
locations = driver.upload_books([paths[0]], ['Fixture upload.pdf'], metadata=[upload_metadata])
check(locations[0][0] == uploaded_id + '.pdf', 'uploaded path does not use Cloud document ID')
driver_books = [books]
driver.add_books_to_metadata(locations, [upload_metadata], driver_books)
check(any(book.path == uploaded_id + '.pdf' for book in driver_books[0]), 'uploaded book was not added to the Calibre device list')
check(any(row['cloud_id'] == uploaded_id for row in driver.documents.values()), 'uploaded Cloud identity was not retained')

long_tag_metadata = Metadata('Second fixture upload', ['Fixture Author'])
long_tag_metadata.tags = ['A tag longer than twenty chars']
another_metadata = Metadata('Another fixture upload', ['Fixture Author'])
another_metadata.tags = ['Short tag']
with patch.object(driver.adapter, 'upload_selected') as upload_selected:
    try:
        driver.upload_books([paths[0], paths[0]], ['one.pdf', 'two.pdf'],
                            metadata=[another_metadata, long_tag_metadata])
    except DeviceError as error:
        check('20 Zeichen' in str(error) and 'Second fixture upload' in str(error),
              'upload preflight did not identify the invalid tag and book')
    else:
        raise AssertionError('multi-book upload accepted a tag that exceeds reMarkable’s 20-character limit')
    upload_selected.assert_not_called()

driver.eject()
check(driver.detect_managed_devices(()) is None, 'driver.detect_managed_devices(()) is None')

from calibre_plugins.remarkable_smart_export.tag_preview import TagPreviewDialog

app = Application(headless=True)
from calibre_plugins.remarkable_cloud_driver.config import ConfigWidget as CloudConfigWidget
config_widget = CloudConfigWidget(SimpleNamespace(get=lambda key: {
    'adapter': str(fixture), 'folder_id': None, 'enabled': False,
}.get(key)))
try:
    with patch('calibre_plugins.remarkable_cloud_driver.config.QDesktopServices.openUrl'), \
            patch('calibre_plugins.remarkable_cloud_driver.config.QInputDialog.getText',
                  return_value=('abcdefgh', True)), \
            patch('calibre_plugins.remarkable_cloud_driver.config.QMessageBox.question',
                  return_value=QMessageBox.StandardButton.Yes):
        config_widget.begin_connection()
        check(config_widget.process.waitForFinished(5000), 'device registration fixture did not finish')
        check(config_widget.process.waitForFinished(5000), 'post-login folder inventory did not finish')
    app.processEvents()
    check(config_widget.folder.currentData() == folder_id,
          'first-use authorization did not load selectable Cloud folders')
    check(credential_file.read_text(encoding='utf-8') == 'x' * 128,
          'new token was not moved into the private Calibre credential file')
    check(any(path.name.startswith('device-token.backup-') for path in credential_file.parent.iterdir()),
          'replacing a saved token did not retain a backup')
finally:
    config_widget.process.kill()
    if config_widget.work is not None:
        config_widget.work.cleanup()
        config_widget.work = None
    config_widget.close()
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
        auto_inventory = {
            'schema_version': 1, 'root_folder_id': folder_id,
            'unreadable_count': 0, 'unknown_scope_count': 0,
            'documents': [{'cloud_id': epub_id, 'scope': 'active', 'format': 'epub',
                           'cloud_revision': 'b' * 64, 'tags': ['Calibre local', 'Quelle:Calibre', 'Cloud new']}],
        }
        report = reconcile_tags(library, mapping, auto_inventory,
                                CloudAdapter(fixture, folder_id), stored, state)
        check('Cloud new' in library.field_for('tags', book_id),
              'automatic additive sync did not apply a Cloud tag to Calibre')
        check(Path(report['report_path']).is_file() and report['calibre_tags_added'] == 1,
              'automatic tag sync did not persist its report')
        original_tags = tuple(library.field_for('tags', book_id))
        no_baseline = reconcile_tags(library, mapping, None,
                                     SimpleNamespace(apply_tag_plan=lambda _plan: (_ for _ in ()).throw(
                                         AssertionError('Cloud write attempted without a baseline'))),
                                     {}, state.with_name('uninitialized.json'))
        check(no_baseline['applied'] == 0 and no_baseline['skipped']
              and tuple(library.field_for('tags', book_id)) == original_tags,
              'automatic tag sync changed a book without a confirmed baseline')
    finally:
        dialog.cleanup()
finally:
    library.close()

duplicate_database = db(str(root / 'duplicate-review-library'))
duplicate_library = duplicate_database.new_api
try:
    one = duplicate_library.create_book_entry(Metadata('Same title', ['Same author']))
    two = duplicate_library.create_book_entry(Metadata('Same title', ['Same author']))
    unrelated = duplicate_library.create_book_entry(Metadata('Different work', ['Other author']))
    duplicate_source = root / 'duplicate-review.epub'
    duplicate_source.write_bytes(payload)
    duplicate_library.add_format(one, 'EPUB', str(duplicate_source))
    duplicate_library.add_format(two, 'EPUB', str(duplicate_source))
    unique_pdf = root / 'duplicate-review-extra.pdf'
    unique_pdf.write_bytes(b'additional non-conflicting format')
    duplicate_library.add_format(two, 'PDF', str(unique_pdf))
    groups = duplicate_groups(duplicate_library)
    duplicate_group = next(group for group in groups if set(group['ids']) == {one, two})
    check(duplicate_group['automatic_target'] == min(one, two),
          'compatible duplicate books with a shared identical format were not preselected for merging')
    check(unrelated not in duplicate_group['ids'], 'duplicate review included an unrelated book')

    conflict_one = duplicate_library.create_book_entry(Metadata('Conflicting title', ['Same author']))
    conflict_two = duplicate_library.create_book_entry(Metadata('Conflicting title', ['Same author']))
    conflict_epub = root / 'duplicate-review-conflict.epub'
    conflict_epub.write_bytes(b'shared identical format')
    conflict_pdf_one = root / 'duplicate-review-conflict-one.pdf'
    conflict_pdf_one.write_bytes(b'first conflicting pdf')
    conflict_pdf_two = root / 'duplicate-review-conflict-two.pdf'
    conflict_pdf_two.write_bytes(b'second conflicting pdf')
    for book_id, pdf in ((conflict_one, conflict_pdf_one), (conflict_two, conflict_pdf_two)):
        duplicate_library.add_format(book_id, 'EPUB', str(conflict_epub))
        duplicate_library.add_format(book_id, 'PDF', str(pdf))
    conflict_group = next(group for group in duplicate_groups(duplicate_library)
                          if set(group['ids']) == {conflict_one, conflict_two})
    check(conflict_group['automatic_target'] is None,
          'duplicate books with different same-format content were auto-merged')
    progress = []
    groups_with_progress = duplicate_groups(
        duplicate_library, progress=lambda fraction, message: progress.append((fraction, message)))
    check(groups_with_progress and progress[-1][0] == 1.0 and 'Bücher geprüft' in progress[-1][1],
          'duplicate scan did not report completed progress')

    class QueuedJobManager:
        def __init__(self):
            self.jobs = []

        def run_threaded_job(self, job):
            self.jobs.append(job)

    class FakeGui:
        def __init__(self):
            self.library_view = object()
            self.current_db = duplicate_database
            self.device_manager = SimpleNamespace(job_manager=QueuedJobManager())

        def current_view(self):
            return self.library_view

    fake_duplicate_gui = FakeGui()
    with patch('calibre_plugins.remarkable_smart_export.duplicates.ThreadedJob', FakeThreadedJob), \
            patch('calibre_plugins.remarkable_smart_export.duplicates.Dispatcher',
                  side_effect=lambda callback, **_kwargs: callback):
        open_duplicate_review(fake_duplicate_gui)
    check(len(fake_duplicate_gui.device_manager.job_manager.jobs) == 1
          and 'Dublettenkandidaten prüfen' in fake_duplicate_gui.device_manager.job_manager.jobs[0].description,
          'duplicate scan was not submitted as a named Calibre job')

    with patch('calibre_plugins.remarkable_smart_export.full_sync._ensure_position_column', return_value=True), \
            patch('calibre_plugins.remarkable_smart_export.full_sync.start_background_sync') as start_books:
        start_full_sync(fake_duplicate_gui)
    check(start_books.called and callable(start_books.call_args.kwargs.get('on_success')),
          'combined synchronization did not chain reading-state work after Cloud reconciliation')

    applied_duplicate_plan = apply_duplicate_plan(
        duplicate_database, groups,
        {groups.index(duplicate_group): {'merges': {one: [two]}, 'trash': []}})
    check(applied_duplicate_plan['merge_count'] == 1,
          'confirmed duplicate plan did not report the directional merge')
    check(set(duplicate_library.all_book_ids()) == {one, unrelated, conflict_one, conflict_two},
          'directional merge did not retain the selected destination and trash its source')
    check(set(duplicate_library.formats(one)) == {'EPUB', 'PDF'},
          'automatic merge did not preserve the source book’s unique format')

    delete_one = duplicate_library.create_book_entry(Metadata('Delete duplicate', ['Another author']))
    delete_two = duplicate_library.create_book_entry(Metadata('Delete duplicate', ['Another author']))
    move_to_trash(duplicate_library, [delete_two])
    check(delete_two not in duplicate_library.all_book_ids(),
          'explicit duplicate deletion did not move the selected book to Calibre trash')
finally:
    duplicate_database.close()

reading_library_path = str(root / 'reading-state-library')
reading_library = db(reading_library_path).new_api
try:
    reading_book = reading_library.create_book_entry(Metadata('Reading state', ['Fixture Author']))
    reading_source = root / 'reading-state.epub'
    reading_source.write_bytes(payload)
    reading_library.add_format(reading_book, 'EPUB', str(reading_source))
    check(not _ensure_position_column(reading_library), 'missing progress column was not created')
    reading_library.close()
    reading_library = db(reading_library_path).new_api
    cloud_id = '00000000-0000-0000-0000-000000000006'
    cloud_revision = 'd' * 64
    reading_link = {'cloud_id': cloud_id, 'book_id': reading_book,
                    'book_uuid': reading_library.field_for('uuid', reading_book),
                    'format': 'epub', 'sha256': digest}
    reading_record = {'cloud_id': cloud_id, 'cloud_revision': cloud_revision,
                      'format': 'epub', 'body_sha256': digest,
                      'last_opened_index': 8, 'page_count': 100,
                      'annotations': [{'kind': 'text_highlight', 'source': 'highlights',
                                       'text': 'A marked passage', 'color': 'Yellow',
                                       'page_index': 8, 'source_page': 8, 'start': 12, 'length': 16,
                                       'rectangles': [{'x': 10.0, 'y': 20.0, 'width': 30.0, 'height': 4.0}]}
                                      ]}
    result = apply_reading_state(reading_library, {cloud_id: [reading_link]},
                                 {'folder_id': folder_id, 'documents': [reading_record]})
    check(result['positions'] == 1 and result['annotation_archives'] == 1,
          'reading-state data was not applied to the isolated Calibre library')
    check('EPUB ca. 9%' in reading_library.field_for('#re_markable_cloud_position', reading_book),
          'EPUB progress was not stored as an approximate percentage')
    extras = reading_library.list_extra_files(reading_book)
    check(len([item for item in extras if item.relpath.startswith('reMarkable/')]) == 2,
          'revision-bound JSON and HTML annotation archives were not added')
    repeated = apply_reading_state(reading_library, {cloud_id: [reading_link]},
                                   {'folder_id': folder_id, 'documents': [reading_record]})
    check(repeated['annotation_archives'] == 0 and repeated['unchanged'] == 2,
          'repeated annotation import did not remain idempotent')
    check(not ensure_cloud_formats_column(reading_library),
          'missing reMarkable formats column was not created')
    reading_library.close()
    reading_library = db(reading_library_path).new_api
    pdf_cloud_id = '00000000-0000-0000-0000-000000000007'
    pdf_link = {'cloud_id': pdf_cloud_id, 'book_id': reading_book,
                'book_uuid': reading_library.field_for('uuid', reading_book), 'format': 'pdf'}
    formats_mapping = {'schema_version': 1, 'folder_id': folder_id,
                       'library_id': str(reading_library.library_id),
                       'links': [reading_link, pdf_link]}
    formats_inventory = {'schema_version': 1, 'root_folder_id': folder_id,
                         'unreadable_count': 0, 'unknown_scope_count': 0,
                         'documents': [
                             {'cloud_id': cloud_id, 'format': 'epub', 'scope': 'active'},
                             {'cloud_id': pdf_cloud_id, 'format': 'pdf', 'scope': 'active'},
                         ]}
    formats_result = apply_cloud_formats(
        reading_library, str(reading_library.library_id), folder_id, formats_inventory,
        formats_mapping, None)
    check(formats_result['books_with_cloud_formats'] == 1
          and reading_library.field_for('#remarkable_cloud_formats', reading_book) == 'EPUB, PDF',
          'Calibre Cloud formats column did not show both remote formats')
    formats_inventory['documents'].pop()
    formats_result = apply_cloud_formats(
        reading_library, str(reading_library.library_id), folder_id, formats_inventory,
        formats_mapping, None)
    check(reading_library.field_for('#remarkable_cloud_formats', reading_book) == 'EPUB',
          'Calibre Cloud formats column did not remove a format no longer active in Cloud')
    empty_inventory = dict(formats_inventory, documents=[])
    formats_result = apply_cloud_formats(
        reading_library, str(reading_library.library_id), folder_id, empty_inventory,
        formats_mapping, None)
    check(reading_book in formats_result['changed_book_ids']
          and reading_library.field_for('#remarkable_cloud_formats', reading_book) in (None, ''),
          'Calibre Cloud formats column did not clear a book no longer present in Cloud')
finally:
    reading_library.close()

background_library_path = str(root / 'background-sync-library')
background_library = db(background_library_path).new_api
try:
    local_id = background_library.create_book_entry(Metadata('A different local title', ['Local Author']))
    local_source = root / 'background-local.epub'
    local_source.write_bytes(payload)
    background_library.add_format(local_id, 'EPUB', str(local_source))
    background_mapping = {'schema_version': 1, 'folder_id': folder_id,
                          'library_id': str(background_library.library_id), 'links': [], 'unresolved': []}
    background_state = root / 'background-state' / 'mapping.json'
    background_inventory = {'schema_version': 1, 'root_folder_id': folder_id,
                            'unreadable_count': 0, 'unknown_scope_count': 0,
                            'documents': [{'cloud_id': epub_id, 'cloud_revision': revision,
                                           'format': 'epub', 'scope': 'active', 'size_bytes': len(payload),
                                           'name': 'Different cloud title', 'authors': ['Other Author'],
                                           'tags': ['CloudTag']}]}
    bg_adapter = driver_module.CloudAdapter(fixture, folder_id)
    mapped, bg_summary, _ = reconcile_cloud_books(
        background_library, background_mapping, background_inventory,
        bg_adapter, background_state, max_bytes=1024 * 1024,
    )
    check(bg_summary['linked'] == 1 and not bg_summary['imported'],
          'background import did not safely link an exact file with differing metadata')
    check(mapped['links'][0]['book_id'] == local_id and set(background_library.all_book_ids()) == {local_id},
          'background sync created a duplicate despite an exact file hash match')
    check(background_state.is_file(), 'background sync did not persist its Calibre-to-Cloud mapping')
    blocked_mapping = {'schema_version': 1, 'folder_id': folder_id,
                       'library_id': str(background_library.library_id), 'links': [], 'unresolved': []}
    blocked_inventory = dict(background_inventory, documents=[
        {key: value for key, value in row.items() if key != 'original_body_sha256'}
        for row in background_inventory['documents']
    ])
    _, blocked_summary, _ = reconcile_cloud_books(
        background_library, blocked_mapping, blocked_inventory,
        bg_adapter, background_state.with_name('limited-mapping.json'), max_bytes=0,
    )
    check(blocked_summary['limit_exceeded'], 'background sync ignored its configured download limit')
finally:
    background_library.close()

review_library = db(str(root / 'cloud-review-library')).new_api
try:
    review_book_id = review_library.create_book_entry(Metadata(epub_id, ['Fixture Author']))
    local_source = root / 'different-local.epub'
    local_source.write_bytes(b'different Calibre source')
    review_library.add_format(review_book_id, 'EPUB', str(local_source))
    review_mapping = {'schema_version': 1, 'library_id': str(review_library.library_id),
                      'folder_id': folder_id, 'links': []}
    review_state = root / 'cloud-review-state' / 'verified.json'
    review_mapping_state = root / 'cloud-review-state' / 'mapping.json'
    with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
        review_dialog = TagPreviewDialog(None, review_library, review_mapping, fixture,
                                         folder_id, review_state, review_mapping_state)
        try:
            check(review_dialog.process.waitForFinished(5000), 'review inventory did not finish')
            app.processEvents()
            if review_dialog.operation == 'fetch':
                check(review_dialog.process.waitForFinished(5000), 'review file fetch did not finish')
                app.processEvents()
            check(len(review_dialog.import_plan) == 1
                  and review_dialog.import_plan[0].outcome == 'review',
                  f'conflicting Cloud book was not placed in manual review: '
                  f'{[(item.outcome, item.reason, item.candidate_book_ids, item.metadata.title, item.metadata.authors) for item in review_dialog.import_plan]}')
            selector = review_dialog.table.cellWidget(0, 4)
            choices = [selector.itemData(index) for index in range(selector.count())]
            check(f'manual_link:{review_book_id}' in choices,
                  f'review UI choices {choices}; plan candidates '
                  f'{review_dialog.import_plan[0].candidate_book_ids}; book id {review_book_id}')
            check('manual_import' in choices,
                  'review UI omitted the explicit separate-import choice')
            check(not review_dialog.import_button.isEnabled(),
                  'unresolved review was actionable before user choice')
            selector.setCurrentIndex(selector.findData(f'manual_link:{review_book_id}'))
            check(review_dialog.import_button.isEnabled(),
                  'manual link selection did not enable the reviewed import action')
            selector.setCurrentIndex(0)
            check(not review_dialog.import_button.isEnabled(),
                  'reverting a decision to open did not disable the import action')
            epub_choice = replace(review_dialog.import_plan[0], outcome='manual_link',
                                  candidate_book_ids=(review_book_id,))
            pdf_choice = replace(review_dialog.import_plan[0], cloud_id='second-format',
                                 book_format='PDF', outcome='manual_add_format',
                                 candidate_book_ids=(review_book_id,))
            review_dialog.import_plan = (epub_choice, pdf_choice)
            review_dialog.validate_import_targets()
            duplicate_format = replace(pdf_choice, cloud_id='duplicate-pdf')
            review_dialog.import_plan = (epub_choice, pdf_choice, duplicate_format)
            review_dialog.update_import_controls()
            check(set(review_dialog.import_conflicts) == {'second-format', 'duplicate-pdf'},
                  f'same-format conflict rows not isolated: {review_dialog.import_conflicts}')
            check(review_dialog.import_button.isEnabled(),
                  'valid actions were blocked by unrelated same-format conflicts')
            check({item.cloud_id for item in review_dialog.import_action_items()} == {epub_id},
                  'conflicting Cloud documents were not excluded from the import batch')
            review_dialog.validate_import_targets(review_dialog.import_action_items())
        finally:
            review_dialog.cleanup()
finally:
    review_library.close()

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
    check(format_sha256(import_library, imported_id, 'EPUB') == digest, 'import changed original bytes')
    check('Quelle:reMarkable' in import_library.field_for('tags', imported_id), 'Cloud tags were not preserved')
    check(result['links'][0]['cloud_id'] == epub_id, 'Cloud document identity was not returned')

    # A repeat sees the exact existing format and proposes a link instead of a duplicate.
    repeated, = plan_cloud_imports(import_library, import_inventory, {epub_id: import_source})
    check(repeated.outcome == 'link', f'repeated import was not idempotent: {repeated.outcome}')
    repeated_result = apply_cloud_imports(import_library, [repeated])
    check(not repeated_result['imported_book_ids'], 'repeat created a duplicate Calibre book')

    # A user may skip an unavailable document and still review/import the rest.
    skipped_document = dict(
        document, cloud_id='skipped-book',
        name=import_library.field_for('title', imported_id),
        authors=list(import_library.field_for('authors', imported_id) or ()),
    )
    skipped_inventory = dict(import_inventory, documents=[skipped_document])
    skipped, = plan_cloud_imports(import_library, skipped_inventory, {}, skipped_cloud_ids={'skipped-book'})
    check(skipped.outcome == 'review' and skipped.path is None,
          'skipped Cloud book was not retained as an explicit review item')
    check(skipped.candidate_book_ids == (imported_id,),
          f'skipped Cloud book candidates {skipped.candidate_book_ids}; metadata '
          f'{skipped.metadata.title!r}/{skipped.metadata.authors!r}; imported '
          f'{import_library.field_for("title", imported_id)!r}/'
          f'{import_library.field_for("authors", imported_id)!r}')
    skipped_result = apply_cloud_imports(import_library, [skipped])
    check(len(skipped_result['review']) == 1 and not skipped_result['imported_book_ids'],
          'skipped Cloud book was imported or lost from review')
    manual_link = replace(skipped, outcome='manual_link', candidate_book_ids=(imported_id,))
    manual_link_result = apply_cloud_imports(import_library, [manual_link])
    check(manual_link_result['links'][0]['book_id'] == imported_id,
          'manual link did not persist the user-selected Calibre book')

    manual_duplicate = replace(repeated, outcome='manual_import')
    duplicate_result = apply_cloud_imports(import_library, [manual_duplicate])
    check(len(duplicate_result['imported_book_ids']) == 1
          and duplicate_result['imported_book_ids'][0] != imported_id,
          'explicit separate import did not preserve the requested duplicate')

    pdf_source = root / 'incoming.pdf'
    pdf_source.write_bytes(b'PDF source fixture')
    pdf_document = dict(document, cloud_id='manual-pdf', format='pdf',
                        name='Incoming Fixture Book.pdf',
                        original_body_sha256=hashlib.sha256(pdf_source.read_bytes()).hexdigest())
    pdf_inventory = dict(import_inventory, documents=[pdf_document])
    pdf_plan, = plan_cloud_imports(import_library, pdf_inventory, {'manual-pdf': pdf_source})
    manual_format = replace(pdf_plan, outcome='manual_add_format',
                            candidate_book_ids=(imported_id,))
    format_result = apply_cloud_imports(import_library, [manual_format])
    check(format_result['added_format_book_ids'] == [imported_id]
          and 'PDF' in import_library.formats(imported_id),
          'manual format resolution did not add the selected format')
finally:
    import_library.close()
