"""Configure the Cloud device from inside Calibre."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from calibre.gui2 import error_dialog
from qt.core import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
                     QLineEdit, QProcess, QPushButton, QTimer, QWidget)

from .core.cloud_folders import cloud_folders


class ConfigWidget(QWidget):
    def __init__(self, preferences):
        super().__init__()
        self.executable = QLineEdit(preferences.get('adapter') or '', self)
        browse = QPushButton('Auswählen …', self)
        browse.clicked.connect(self.browse)
        executable_row = QHBoxLayout()
        executable_row.addWidget(self.executable)
        executable_row.addWidget(browse)
        self.folder = QComboBox(self)
        self.folder.addItem('Cloud-Ordner auswählen', None)
        current = preferences.get('folder_id')
        if current:
            self.folder.addItem(preferences.get('folder_name') or current, current)
            self.folder.setCurrentIndex(1)
        self.load_button = QPushButton('Cloud-Ordner laden', self)
        self.load_button.clicked.connect(self.load_folders)
        self.enabled = QCheckBox('Cloud-Gerät verbinden', self)
        self.enabled.setChecked(bool(preferences.get('enabled')))
        layout = QFormLayout(self)
        layout.addRow('Cloud-Adapter', executable_row)
        layout.addRow(self.load_button)
        layout.addRow('Cloud-Ordner', self.folder)
        layout.addRow(self.enabled)
        self.work = None
        self.process = QProcess(self)
        self.process.finished.connect(self.finish)
        self.process.errorOccurred.connect(self.process_error)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.process.kill)

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Cloud-Adapter auswählen', self.executable.text())
        if path:
            self.executable.setText(path)

    def load_folders(self):
        executable = Path(self.executable.text().strip()).expanduser()
        if not executable.is_absolute() or not executable.is_file():
            error_dialog(self, 'reMarkable Cloud', 'Bitte den installierten Cloud-Adapter auswählen.', show=True)
            return
        self.work = TemporaryDirectory(prefix='remarkable-cloud-folders-')
        self.output = Path(self.work.name) / 'inventory.json'
        self.load_button.setEnabled(False)
        self.timeout.start(90_000)
        self.process.start(str(executable), ['inventory', '--output', str(self.output), '--all-folders'])

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.finish(-1, None)

    def finish(self, exit_code, exit_status):
        self.timeout.stop()
        self.load_button.setEnabled(True)
        if self.work is None:
            return
        try:
            if exit_code != 0:
                raise ValueError('Die Cloud-Ordner konnten nicht vollständig geladen werden.')
            inventory = json.loads(self.output.read_text(encoding='utf-8'))
            choices = cloud_folders(inventory)
        except (OSError, ValueError, KeyError, TypeError) as error:
            error_dialog(self, 'reMarkable Cloud', str(error), show=True)
            return
        finally:
            self.work.cleanup()
            self.work = None
        previous = self.folder.currentData()
        self.folder.clear()
        self.folder.addItem('Cloud-Ordner auswählen', None)
        for label, identifier in choices:
            self.folder.addItem(label, identifier)
        index = self.folder.findData(previous) if previous else self.folder.findText('/Bücher')
        self.folder.setCurrentIndex(max(index, 0))

    def validate(self):
        if self.enabled.isChecked() and (not self.executable.text().strip() or not self.folder.currentData()):
            error_dialog(self, 'reMarkable Cloud', 'Bitte Cloud-Adapter und Ordner auswählen.', show=True)
            return False
        return True
