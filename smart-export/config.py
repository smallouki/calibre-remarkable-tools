"""Calibre preferences for the reMarkable Cloud folder scope."""
import json
from pathlib import Path
from uuid import UUID

from calibre.gui2 import error_dialog
from calibre.utils.config import JSONConfig
from qt.core import QCheckBox, QComboBox, QFileDialog, QLabel, QPushButton, QSpinBox, QVBoxLayout, Qt, QWidget

from .core.cloud_folders import cloud_folders

PREFERENCES = JSONConfig('plugins/remarkable_smart_export')


def resolve_cloud_folder_id(preference_folder_id, driver_folder_id):
    """Use Smart Export's scope, falling back to the configured Cloud driver scope."""
    def normalize(value, label):
        if not value:
            return None
        try:
            return str(UUID(str(value)))
        except (ValueError, TypeError, AttributeError) as error:
            raise ValueError(f'{label} enthält keine gültige Cloud-Ordner-UUID.') from error

    preference_id = normalize(preference_folder_id, 'Smart Export')
    driver_id = normalize(driver_folder_id, 'reMarkable-Cloud-Treiber')
    if preference_id and driver_id and preference_id != driver_id:
        raise ValueError('Der Cloud-Ordner in Smart Export und reMarkable-Cloud-Treiber stimmt nicht überein.')
    folder_id = preference_id or driver_id
    if not folder_id:
        raise ValueError('Kein Cloud-Ordner ausgewählt. Bitte Smart Export oder den reMarkable-Cloud-Treiber konfigurieren.')
    return folder_id


def cloud_adapter_executable():
    """Resolve the adapter from the initialized Cloud driver, including bundled resources."""
    try:
        from calibre.customize.ui import initialized_plugins
        driver = next(plugin for plugin in initialized_plugins()
                      if plugin.name == 'reMarkable Cloud')
        from calibre_plugins.remarkable_cloud_driver.adapter import resolve_adapter_executable
    except (ImportError, StopIteration):
        return None
    preferences = getattr(driver, 'preferences', None)
    legacy_path = preferences.get('adapter') if preferences is not None else None
    return resolve_adapter_executable(legacy_path, getattr(driver, '_plugin_archive_path', None))


class ConfigWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.folders = QComboBox(self)
        self.folders.addItem('Kein Cloud-Ordner ausgewählt', None)
        current = PREFERENCES.get('cloud_folder_id')
        if current:
            self.folders.addItem(PREFERENCES.get('cloud_folder_name') or current, current)
            self.folders.setCurrentIndex(1)
        select = QPushButton('Cloud-Inventar öffnen …', self)
        select.setToolTip('Liest ein gespeichertes Inventar ein und zeigt die darin verfügbaren Cloud-Ordner.')
        select.setWhatsThis('Wähle ein zuvor geladenes Cloud-Inventar aus. Das Plugin listet daraus Ordner auf; '
                            'die Datei wird nicht verändert und es wird dabei nichts in die Cloud geschrieben.')
        select.clicked.connect(self.open_inventory)
        self.hint = QLabel('', self)
        self.hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.auto_import = QCheckBox('Cloud-Bücher beim Calibre-Start automatisch importieren', self)
        self.auto_import.setChecked(bool(PREFERENCES.get('auto_cloud_import', False)))
        self.auto_import.setWhatsThis('Importiert neue EPUB- und PDF-Dokumente aus dem gewählten Cloud-Ordner '
                                      'beim Calibre-Start. Calibre-Dateien werden nicht überschrieben; '
                                      'unsichere Zuordnungen bleiben zur Prüfung offen.')
        self.auto_tags = QCheckBox('Bestätigte Tags beim Calibre-Start automatisch ergänzen', self)
        self.auto_tags.setChecked(bool(PREFERENCES.get('auto_tag_sync', False)))
        self.auto_tags.setToolTip(
            'Überträgt neue Tags in beide Richtungen. Erfordert eine gespeicherte Zuordnung und einen '
            'zuvor manuell bestätigten gemeinsamen Tag-Stand. Entfernungen und nicht unterstützte Tags '
            'werden nur in einem Bericht aufgeführt.')
        self.auto_tags.setWhatsThis('Ergänzt bestätigte Tags beim Calibre-Start in beide Richtungen. '
                                    'Es braucht eine gespeicherte Buchzuordnung und einen zuvor bestätigten '
                                    'gemeinsamen Stand. Entfernte und nicht unterstützte Tags werden berichtet, '
                                    'nicht automatisch gelöscht.')
        self.limit = QSpinBox(self)
        self.limit.setRange(0, 20480)
        self.limit.setSuffix(' MiB maximal pro Hintergrundlauf')
        self.limit.setValue(int(PREFERENCES.get('background_import_limit_mib', 2048)))
        self.limit.setToolTip('0 deaktiviert den Hintergrunddownload. Nicht eindeutige Treffer und Dateien '
                              'über dem Limit werden in einem Bericht zur Prüfung zurückgestellt.')
        self.limit.setWhatsThis('Begrenzt die insgesamt heruntergeladenen Cloud-Dateien pro Hintergrundlauf. '
                                'Mit 0 wird der automatische Download deaktiviert.')
        self.allow_reading_writeback = QCheckBox(
            'Lesestand/Textmarkierungen zurückschreiben (experimentell; nur isolierten Testordner verwenden)', self)
        self.allow_reading_writeback.setChecked(bool(PREFERENCES.get('allow_reading_writeback', False)))
        self.allow_reading_writeback.setToolTip(
            'Standardmäßig aus. Vor der Freigabe für einen normalen Cloud-Ordner auf Paper Pro und Move '
            'für EPUB und PDF live testen. Der Rückweg ergänzt Textmarkierungen, löscht aber keine.')
        self.allow_reading_writeback.setWhatsThis('Gibt das experimentelle Zurückschreiben von Lesestand und '
                                                  'Textmarkierungen frei. Standardmäßig deaktiviert. Erst in einem '
                                                  'isolierten Testordner und mit unterstütztem Gerät/Format erproben.')
        self.folders.currentIndexChanged.connect(self.update_hint)
        self.update_hint()
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('reMarkable-Ordner für den Abgleich', self))
        layout.addWidget(select)
        layout.addWidget(self.folders)
        layout.addWidget(self.hint)
        layout.addWidget(self.auto_import)
        layout.addWidget(self.auto_tags)
        layout.addWidget(self.limit)
        layout.addWidget(self.allow_reading_writeback)

    def update_hint(self):
        folder_id = self.folders.currentData()
        self.hint.setText(f'Cloud-ID: {folder_id}' if folder_id else 'Der Cloud-Sync benötigt einen Ordner.')

    def open_inventory(self):
        filename, _ = QFileDialog.getOpenFileName(self, 'Cloud-Inventar öffnen', '', 'JSON (*.json)')
        if not filename:
            return
        try:
            choices = cloud_folders(json.loads(Path(filename).read_text(encoding='utf-8')))
        except (OSError, KeyError, TypeError, ValueError) as error:
            error_dialog(self, 'Cloud-Inventar', str(error), show=True)
            return
        previous = self.folders.currentData()
        self.folders.clear()
        self.folders.addItem('Kein Cloud-Ordner ausgewählt', None)
        for label, folder_id in choices:
            self.folders.addItem(label, folder_id)
        index = self.folders.findData(previous) if previous else -1
        if previous and index == -1:
            self.folders.addItem(PREFERENCES.get('cloud_folder_name') or previous, previous)
            index = self.folders.count() - 1
        if index == -1:
            matches = [i for i in range(1, self.folders.count())
                       if self.folders.itemText(i) == '/Bücher']
            if len(matches) == 1:
                index = matches[0]
        self.folders.setCurrentIndex(max(index, 0))

    def save_settings(self):
        folder_id = self.folders.currentData()
        with PREFERENCES:
            PREFERENCES['cloud_folder_id'] = folder_id
            PREFERENCES['cloud_folder_name'] = self.folders.currentText() if folder_id else None
            PREFERENCES['auto_cloud_import'] = self.auto_import.isChecked()
            PREFERENCES['auto_tag_sync'] = self.auto_tags.isChecked()
            PREFERENCES['background_import_limit_mib'] = self.limit.value()
            PREFERENCES['allow_reading_writeback'] = self.allow_reading_writeback.isChecked()
