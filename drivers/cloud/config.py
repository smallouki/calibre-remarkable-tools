"""Configure the Cloud device from inside Calibre."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from calibre.gui2 import error_dialog
from qt.core import (QCheckBox, QComboBox, QDesktopServices, QFormLayout,
                     QInputDialog, QLabel, QMessageBox,
                     QProcess, QProcessEnvironment, QProgressBar, QPushButton, QTimer, QUrl, QWidget)

from .core.cloud_folders import cloud_folders
from .adapter import (adapter_platform_key, configure_process_auth, has_credentials,
                      resolve_adapter_executable, token_file_path)

CONNECT_URL = 'https://my.remarkable.com/device/desktop/connect'


class ConfigWidget(QWidget):
    def __init__(self, preferences, plugin_archive=None):
        super().__init__()
        self.preferences = preferences
        self.plugin_archive = plugin_archive
        self.adapter_status = QLabel('', self)
        self.refresh_adapter_status()
        self.folder = QComboBox(self)
        self.folder.addItem('Cloud-Ordner auswählen', None)
        current = preferences.get('folder_id')
        if current:
            self.folder.addItem(preferences.get('folder_name') or current, current)
            self.folder.setCurrentIndex(1)
        self.load_button = QPushButton('Cloud-Ordner laden', self)
        self.load_button.clicked.connect(self.load_folders)
        self.connect_button = QPushButton('Mit reMarkable verbinden …', self)
        self.connect_button.clicked.connect(self.begin_connection)
        self.status = QLabel('', self)
        self.status.setWordWrap(True)
        self.progress = QProgressBar(self)
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        self.enabled = QCheckBox('Cloud-Gerät verbinden', self)
        self.enabled.setChecked(bool(preferences.get('enabled')))
        layout = QFormLayout(self)
        layout.addRow('Cloud-Adapter', self.adapter_status)
        layout.addRow(self.connect_button)
        layout.addRow(self.status)
        layout.addRow(self.load_button)
        layout.addRow(self.progress)
        layout.addRow('Cloud-Ordner', self.folder)
        layout.addRow(self.enabled)
        self.work = None
        self.process = QProcess(self)
        self.process.finished.connect(self.finish)
        self.process.errorOccurred.connect(self.process_error)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.timeout_process)
        self.process.started.connect(self.send_registration_code)
        self.operation = None
        self.pending_code = None
        self.pending_token_path = None
        self.timed_out = False
        self.refresh_auth_status()

    def adapter_executable(self):
        return resolve_adapter_executable(self.preferences.get('adapter'), self.plugin_archive)

    def refresh_adapter_status(self):
        executable = self.adapter_executable()
        platform_key = adapter_platform_key()
        if executable is not None:
            self.adapter_status.setText(f'Enthalten und bereit ({platform_key})')
        else:
            self.adapter_status.setText(
                f'Kein eingebetteter Adapter für diese Plattform ({platform_key or "nicht unterstützt"}). '
                'Installiere das passende Cloud-Pluginpaket.'
            )

    def load_folders(self):
        executable = self.adapter_executable()
        if executable is None:
            error_dialog(self, 'reMarkable Cloud',
                         'Das Plugin enthält keinen Cloud-Adapter für diese Plattform.', show=True)
            return
        if not has_credentials():
            self.begin_connection()
            return
        self.work = TemporaryDirectory(prefix='remarkable-cloud-folders-')
        self.output = Path(self.work.name) / 'inventory.json'
        self.operation = 'inventory'
        self.timed_out = False
        self.load_button.setEnabled(False)
        self.connect_button.setEnabled(False)
        self.status.setText('Ordner werden aus der reMarkable Cloud geladen …')
        self.progress.setVisible(True)
        self.timeout.start(90_000)
        configure_process_auth(self.process)
        self.process.start(str(executable), ['inventory', '--output', str(self.output), '--all-folders'])

    def begin_connection(self):
        executable = self.adapter_executable()
        if executable is None:
            error_dialog(self, 'reMarkable Cloud',
                         'Das Plugin enthält keinen Cloud-Adapter für diese Plattform.', show=True)
            return
        final = token_file_path()
        replacing = final.is_file()
        if replacing:
            answer = QMessageBox.question(
                self, 'Cloud-Verbindung erneuern',
                'Für Calibre ist bereits ein Gerätetoken gespeichert. Nach der neuen Anmeldung wird '
                'das bisherige Token als Backup behalten. Fortfahren?',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        QDesktopServices.openUrl(QUrl(CONNECT_URL))
        code, accepted = QInputDialog.getText(
            self, 'Mit reMarkable verbinden',
            f'Auf {CONNECT_URL} mit dem reMarkable-Konto anmelden, den einmaligen 8-stelligen '
            'Zeichen-Code kopieren '
            'und hier einfügen. Das Konto-Passwort wird nicht in Calibre eingegeben:',
        )
        code = code.strip()
        if not accepted or not code:
            return
        final.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.pending_token_path = final.with_name(f'.device-token-pending-{uuid4()}')
        self.pending_code = code
        self.operation = 'register'
        self.timed_out = False
        self.connect_button.setEnabled(False)
        self.load_button.setEnabled(False)
        self.status.setText('reMarkable-Gerätezugang wird eingerichtet …')
        self.progress.setVisible(True)
        self.timeout.start(90_000)
        self.process.setProcessEnvironment(QProcessEnvironment.systemEnvironment())
        self.process.start(str(executable), [
            'register', '--output', str(self.pending_token_path), '--code-stdin',
        ])

    def send_registration_code(self):
        if self.operation == 'register' and self.pending_code is not None:
            self.process.write((self.pending_code + '\n').encode('utf-8'))
            self.pending_code = None
            self.process.closeWriteChannel()

    def refresh_auth_status(self):
        if token_file_path().is_file():
            self.status.setText('Ein Calibre-Gerätetoken ist gespeichert. „Cloud-Ordner laden“ prüft den Zugang.')
        else:
            self.status.setText('Noch nicht verbunden. Beim ersten Verbinden wird ein einmaliger Code von reMarkable benötigt.')

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.finish(-1, None)

    def timeout_process(self):
        self.timed_out = True
        self.process.kill()

    def finish(self, exit_code, exit_status):
        self.timeout.stop()
        self.load_button.setEnabled(True)
        self.connect_button.setEnabled(True)
        self.progress.setVisible(False)
        if self.operation == 'register':
            self.finish_registration(exit_code)
            return
        if self.work is None:
            return
        try:
            if exit_code != 0:
                stderr = bytes(self.process.readAllStandardError()).decode('utf-8', 'replace').strip()
                stdout = bytes(self.process.readAllStandardOutput()).decode('utf-8', 'replace').strip()
                detail = '\n'.join(part for part in (stderr, stdout) if part)
                if self.timed_out:
                    detail = 'Zeitüberschreitung beim Cloud-Abruf.'
                raise ValueError(detail or 'Die Cloud-Ordner konnten nicht vollständig geladen werden.')
            inventory = json.loads(self.output.read_text(encoding='utf-8'))
            choices = cloud_folders(inventory)
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.status.setText(f'Cloud-Ordner konnten nicht geladen werden: {error}')
            error_dialog(self, 'reMarkable Cloud', str(error), show=True)
            return
        finally:
            self.work.cleanup()
            self.work = None
            self.operation = None
        previous = self.folder.currentData()
        self.folder.clear()
        self.folder.addItem('Cloud-Ordner auswählen', None)
        for label, identifier in choices:
            self.folder.addItem(label, identifier)
        index = self.folder.findData(previous) if previous else self.folder.findText('/Bücher')
        self.folder.setCurrentIndex(max(index, 0))
        self.status.setText(f'{len(choices)} Cloud-Ordner gefunden. Bitte den gewünschten Sync-Ordner auswählen.')

    def finish_registration(self, exit_code):
        stdout = bytes(self.process.readAllStandardOutput()).decode('utf-8', 'replace').strip()
        stderr = bytes(self.process.readAllStandardError()).decode('utf-8', 'replace').strip()
        pending = self.pending_token_path
        self.pending_token_path = None
        self.operation = None
        self.pending_code = None
        if exit_code != 0 or self.timed_out or pending is None or not pending.is_file():
            if pending is not None:
                pending.unlink(missing_ok=True)
            detail = ('Zeitüberschreitung bei der reMarkable-Anmeldung.' if self.timed_out else
                      stderr or stdout or 'Die Anmeldung wurde nicht bestätigt.')
            self.status.setText('Anmeldung fehlgeschlagen. Prüfe Verbindung und Einmalcode.')
            error_dialog(self, 'reMarkable-Anmeldung', detail, show=True)
            return
        try:
            receipt = json.loads(stdout)
            if receipt.get('status') != 'registered' or pending.stat().st_size < 32:
                raise ValueError('Der Adapter hat keine gültige Anmeldebestätigung geliefert.')
            final = token_file_path()
            backup = None
            if final.exists():
                backup = final.with_name(f'device-token.backup-{uuid4()}')
                final.replace(backup)
            try:
                pending.replace(final)
            except OSError:
                if backup is not None and backup.exists():
                    backup.replace(final)
                raise
            if os.name != 'nt':
                os.chmod(final, 0o600)
        except (OSError, ValueError, TypeError) as error:
            pending.unlink(missing_ok=True)
            error_dialog(self, 'reMarkable-Anmeldung', str(error), show=True)
            return
        self.refresh_auth_status()
        self.load_folders()

    def validate(self):
        if self.enabled.isChecked() and (self.adapter_executable() is None or not self.folder.currentData()):
            error_dialog(self, 'reMarkable Cloud', 'Bitte eine unterstützte Plattform und einen Cloud-Ordner auswählen.', show=True)
            return False
        return True
