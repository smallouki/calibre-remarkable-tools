"""Executed in Calibre with isolated plugin configuration and fake devices."""
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from calibre.customize.ui import initialized_plugins
from calibre.devices.interface import FAKE_DEVICE_SERIAL
from calibre.ebooks.metadata.book.base import Metadata
from calibre_plugins.remarkable_smart_export.action import SmartExportAction
from calibre_plugins.remarkable_smart_export.config import cloud_folders

assert callable(SmartExportAction.make_job), 'Smart Export EPUB conversion must be exposed as an action method'


def smoke(root):
    root_id = '00000000-0000-0000-0000-000000000001'
    child_id = '00000000-0000-0000-0000-000000000002'
    report = {'folders': [
        {'cloud_id': root_id, 'scope': 'active', 'name': 'Bücher', 'parent_folder_id': None},
        {'cloud_id': child_id, 'scope': 'active', 'name': 'IT', 'parent_folder_id': root_id},
        {'scope': 'trash', 'name': 'Papierkorb'},
    ]}
    assert cloud_folders(report) == [('/Bücher', root_id), ('/Bücher/IT', child_id)]
    targets = {'reMarkable Paper Pro (Folder)', 'reMarkable Paper Pro Move (Folder)'}
    drivers = [plugin for plugin in initialized_plugins() if plugin.name in targets]
    assert len(drivers) == 2

    for index, driver in enumerate(drivers):
        folder = root / str(index)
        folder.mkdir()
        driver.open(SimpleNamespace(serial=FAKE_DEVICE_SERIAL + str(folder)), 'test-library')
        driver.report_progress = Mock()
        source_files = [root / 'fixture.epub', root / 'fixture.pdf']
        for source in source_files:
            source.write_bytes(source.suffix.encode())
        locations = driver.upload_books(
            [str(path) for path in source_files], [path.name for path in source_files],
            metadata=[Metadata('Fixture', ['Author']) for _ in source_files],
        )
        for (destination, _), source in zip(locations, source_files):
            destination = Path(destination)
            assert destination.parent == folder
            assert destination.read_bytes() == source.read_bytes()

        # Exercise the actual action with GUI and job-manager boundaries substituted.
        gui = Mock()
        gui.device_manager.device = driver
        gui.current_view.return_value = gui.library_view
        rows = [Mock() for _ in range(3)]
        gui.library_view.selectionModel().selectedRows.return_value = rows
        gui.library_view.model().id.side_effect = [1, 2, 3]
        db = gui.current_db
        db.new_api.formats.side_effect = [('EPUB', 'PDF'), ('PDF',), ('MOBI', 'PDF'), ()]
        db.new_api.has_id.return_value = True
        action = SimpleNamespace(gui=gui, make_job=Mock(return_value='mobi-job'))
        convert = Mock()
        gui.iactions = {'Convert Books': convert}
        job = SimpleNamespace(failed=True)
        convert.conversion_jobs = MagicMock()
        convert.conversion_jobs.__getitem__.return_value = ([], 'EPUB', 3)
        with patch('calibre_plugins.remarkable_smart_export.action.ask_epub_decision', return_value='epub') as ask_epub, \
                patch('calibre_plugins.remarkable_smart_export.action.error_dialog') as error_dialog:
            SmartExportAction.export(action)
            error_dialog.assert_not_called()
        ask_epub.assert_called_once()
        action.make_job.assert_called_once_with(db, 3, 'mobi')
        assert [call.kwargs['specific_format'] for call in gui.sync_to_device.call_args_list] == ['epub', 'pdf']
        args = convert.queue_convert_jobs.call_args.args
        assert args[0] == ['mobi-job']
        args[-1](job)
        convert.book_converted.assert_called_once_with(job)
        assert gui.sync_to_device.call_count == 2

    gui.library_view.model().id.side_effect = [1, 2, 3]
    db.new_api.formats.side_effect = [('EPUB', 'PDF'), ('PDF',), ('MOBI', 'PDF'), ()]
    with patch('calibre_plugins.remarkable_smart_export.action.ask_epub_decision', return_value='pdf') as ask_epub, \
            patch('calibre_plugins.remarkable_smart_export.action.error_dialog') as error_dialog:
        SmartExportAction.export(action)
        error_dialog.assert_not_called()
    ask_epub.assert_called_once()
    assert action.make_job.call_count == 1
    assert gui.sync_to_device.call_count == 4
    assert gui.sync_to_device.call_args.kwargs['specific_format'] == 'pdf'


if __name__ == '__main__':
    smoke(Path(sys.argv[1]))
