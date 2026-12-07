"""Calibre preferences for the reMarkable Cloud folder scope."""
import json
from pathlib import Path

from calibre.gui2 import error_dialog
from calibre.utils.config import JSONConfig
from qt.core import QComboBox, QFileDialog, QLabel, QPushButton, QVBoxLayout, Qt, QWidget

from .core.cloud_folders import cloud_folders

PREFERENCES = JSONConfig('plugins/remarkable_smart_export')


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
        select.clicked.connect(self.open_inventory)
        self.hint = QLabel('', self)
        self.hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.folders.currentIndexChanged.connect(self.update_hint)
        self.update_hint()
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('reMarkable-Ordner für den Abgleich', self))
        layout.addWidget(select)
        layout.addWidget(self.folders)
        layout.addWidget(self.hint)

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
