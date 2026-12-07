"""Preview and confirm a scoped Cloud tag reconciliation in Calibre."""
from dataclasses import asdict
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import UUID, uuid4

from calibre.gui2 import error_dialog
from calibre.utils.config import JSONConfig, config_dir
from qt.core import (QAbstractItemView, QDialog, QDialogButtonBox, QFileDialog, QHeaderView,
                     QLabel, QMessageBox, QProcess, QProgressBar, QTableWidget, QTableWidgetItem,
                     QTimer, QVBoxLayout)

from .config import PREFERENCES
from .core.tag_apply import cloud_batch, complete_tag_batch
from .core.cloud_book_sync import discover_exact_links, plan_book_reconciliation
from .core.tag_preview import initial_tag_preview
from .cloud_import import apply_cloud_imports, plan_cloud_imports

CLOUD_SETTINGS = JSONConfig('plugins/remarkable_cloud_driver')


def open_preview(gui):
    saved = PREFERENCES.get('cloud_tag_mapping')
    path = Path(saved).expanduser() if saved else None
    if path is None or not path.is_file():
        selected, _ = QFileDialog.getOpenFileName(gui, 'Zuordnungsbericht auswählen', '', 'JSON (*.json)')
        if not selected:
            return
        path = Path(selected)
    try:
        mapping = json.loads(path.read_text(encoding='utf-8'))
        database = gui.current_db.new_api
        folder = str(UUID(CLOUD_SETTINGS.get('folder_id') or ''))
        executable = Path(CLOUD_SETTINGS.get('adapter') or '').expanduser()
        if not executable.is_absolute() or not executable.is_file():
            raise ValueError('Bitte zuerst den Cloud-Adapter im Gerätetreiber konfigurieren.')
        if (mapping.get('schema_version') != 1 or mapping.get('folder_id') != folder
                or mapping.get('library_id') != str(database.library_id)):
            raise ValueError('Der Zuordnungsbericht gehört zu einer anderen Bibliothek oder einem anderen Cloud-Ordner.')
        state = (Path(config_dir) / 'plugins' / 'remarkable-tag-state'
                 / str(UUID(mapping['library_id'])) / f'{folder}.json')
        mapping_state = state.with_name(f'{folder}.mapping.json')
        if mapping_state.is_file():
            mapping = json.loads(mapping_state.read_text(encoding='utf-8'))
            if (mapping.get('schema_version') != 1 or mapping.get('folder_id') != folder
                    or mapping.get('library_id') != str(database.library_id)):
                raise ValueError('Gespeicherte Buchzuordnung gehört zu einer anderen Bibliothek oder Cloud.')
    except (OSError, ValueError, TypeError) as error:
        error_dialog(gui, 'reMarkable-Abgleich', str(error), show=True)
        return
    with PREFERENCES:
        PREFERENCES['cloud_tag_mapping'] = str(path)
    dialog = TagPreviewDialog(gui, database, mapping, executable, folder, state, mapping_state)
    try:
        dialog.exec()
    finally:
        dialog.cleanup()


class TagPreviewDialog(QDialog):
    def __init__(self, parent, database, mapping, executable, folder, state=None, mapping_state=None):
        super().__init__(parent)
        self.database = database
        self.mapping = mapping
        self.folder = folder
        self.state = state
        self.mapping_state = mapping_state
        self.executable = executable
        self.rows = []
        self.applying = False
        self.importing = False
        self.operation = 'inventory'
        self.pending_documents = []
        self.source_files = {}
        self.fetch_total_bytes = 0
        self.fetch_completed_bytes = 0
        self.skipped_cloud_ids = set()
        self.skipped_files = []
        self.import_plan = ()
        self.import_queue = []
        self.imported_count = 0
        self.added_format_count = 0
        self.linked_count = 0
        self.import_review_count = 0
        self.setWindowTitle('reMarkable-Abgleich prüfen')
        self.resize(1040, 620)
        self.summary = QLabel('Cloud-Inventar wird geladen …', self)
        self.summary.setWordWrap(True)
        self.progress = QProgressBar(self)
        self.progress.setVisible(False)
        self.fetch_error = QLabel('', self)
        self.fetch_error.setWordWrap(True)
        self.fetch_error.setVisible(False)
        self.book_summary = QLabel('', self)
        self.book_summary.setWordWrap(True)
        self.table = QTableWidget(0, 4, self)
        self.table.setHorizontalHeaderLabels(['Buch', 'Nach Calibre / Status', 'Nach reMarkable', 'Zu prüfen'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        buttons.rejected.connect(self.reject)
        self.apply_button = buttons.addButton('Abgleich anwenden', QDialogButtonBox.ButtonRole.ActionRole)
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        self.import_button = buttons.addButton('Cloud-Bücher importieren', QDialogButtonBox.ButtonRole.ActionRole)
        self.import_button.setEnabled(False)
        self.import_button.clicked.connect(self.import_cloud_books)
        layout = QVBoxLayout(self)
        layout.addWidget(self.summary)
        layout.addWidget(self.progress)
        layout.addWidget(self.fetch_error)
        layout.addWidget(self.book_summary)
        layout.addWidget(self.table)
        layout.addWidget(buttons)
        self.work = TemporaryDirectory(prefix='remarkable-tag-preview-')
        self.output = Path(self.work.name) / 'inventory.json'
        self.process = QProcess(self)
        self.process.finished.connect(self.process_finished)
        self.process.errorOccurred.connect(self.process_error)
        self.process.readyReadStandardOutput.connect(self.fetch_progress)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.timeout_process)
        self.timer.start(90_000)
        self.process.start(str(executable), ['inventory', '--output', str(self.output),
                                             '--folder-id', folder, '--with-body-hashes'])

    def process_finished(self, exit_code, exit_status):
        if self.operation == 'tag_apply' and self.applying:
            self.finished_apply(exit_code)
        elif self.operation == 'fetch':
            self.finished_fetch(exit_code, exit_status)
        elif self.operation == 'fresh_inventory':
            self.finished_fresh_inventory(exit_code)
        else:
            self.finished_inventory(exit_code, exit_status)

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.timer.stop()
            self.applying = False
            if self.operation == 'fetch':
                self.summary.setText('Cloud-Adapter konnte nicht gestartet werden; es wurde nichts importiert.')
            else:
                self.summary.setText('Cloud-Adapter konnte nicht gestartet werden.')

    def timeout_process(self):
        self.timed_out = True
        self.process.kill()

    def finished_inventory(self, exit_code, exit_status):
        self.timer.stop()
        if self.applying:
            self.finished_apply(exit_code)
            return
        stdout = bytes(self.process.readAllStandardOutput()).decode('utf-8', 'replace').strip()
        stderr = bytes(self.process.readAllStandardError()).decode('utf-8', 'replace').strip()
        try:
            if exit_code != 0:
                detail = '\n'.join(part for part in (stderr, stdout) if part)
                raise ValueError(detail or 'Cloud-Inventar konnte nicht vollständig geladen werden.')
            inventory = json.loads(self.output.read_text(encoding='utf-8'))
            self.baseline = json.loads(self.state.read_text(encoding='utf-8')) if self.state and self.state.exists() else {}
            self.mapping, _ = discover_exact_links(self.database, self.mapping, inventory)
            rows = initial_tag_preview(self.database, self.mapping, inventory, self.baseline)
            if self.mapping_state is not None:
                self.save_mapping_snapshot()
            verified_ids = {row['plan'].link.cloud_id for row in rows if row['plan'] is not None}
            reconciliation = plan_book_reconciliation(self.mapping, inventory, verified_ids)
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.summary.setText(str(error))
            return
        self.render(rows)
        self.inventory = inventory
        self.reconciliation = reconciliation
        self.rows = [row for row in rows if row['plan'] is not None]
        self.apply_button.setEnabled(bool(self.rows and self.state and reconciliation.is_complete))
        self.book_summary.setText(
            f'{len(verified_ids)} von {len(reconciliation.active_cloud_ids)} Cloud-Büchern '
            f'sind mit Calibre verknüpft; {len(reconciliation.unlinked_cloud_ids)} sind offen, '
            f'{len(reconciliation.stale_cloud_ids)} Zuordnungen veraltet.'
        )
        self.pending_documents = [doc for doc in inventory['documents']
                                  if doc['cloud_id'] in reconciliation.unlinked_cloud_ids]
        if self.pending_documents:
            total_bytes = sum(doc.get('size_bytes') or 0 for doc in self.pending_documents)
            answer = QMessageBox.question(
                self, 'Cloud-Dateien für Dublettenprüfung lesen',
                f'{len(self.pending_documents)} nicht verknüpfte Cloud-Bücher müssen für den sicheren '
                f'Dublettenabgleich temporär gelesen werden (bis zu {total_bytes / (1024 ** 3):.2f} GiB). '
                'Es wird noch nichts in Calibre importiert. Fortfahren?',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.pending_documents = []
                self.import_button.setEnabled(False)
                self.book_summary.setText(
                    self.book_summary.text() + ' Die Datei-Dublettenprüfung wurde nicht gestartet; '
                    'Import und Tag-Abgleich bleiben gesperrt.'
                )
                return
            self.fetch_total = len(self.pending_documents)
            self.fetch_total_bytes = total_bytes
            self.fetch_completed_bytes = 0
            self.progress.setRange(0, self.fetch_total)
            self.progress.setValue(0)
            self.progress.setFormat(f'0/{self.fetch_total} Bücher · 0/{total_bytes / (1024 ** 2):.0f} MiB gelesen')
            self.progress.setVisible(True)
            self.fetch_next()
        elif not reconciliation.is_complete:
            self.book_summary.setText(self.book_summary.text() + ' Tag-Sync bleibt bis zur Klärung gesperrt.')

    def fetch_next(self):
        self.fetch_count = 0
        documents = []
        for document in self.pending_documents:
            path = Path(self.work.name) / f'{document["cloud_id"]}.{document["format"]}'
            self.source_files[document['cloud_id']] = path
            documents.append({
                'cloud_id': document['cloud_id'],
                'cloud_revision': document['cloud_revision'],
                'name': document.get('name', document['cloud_id']),
                'output': str(path),
            })
        manifest = Path(self.work.name) / 'fetch-manifest.json'
        self.fetch_report_path = Path(self.work.name) / 'fetch-report.json'
        manifest.write_text(json.dumps({'folder_id': self.folder, 'documents': documents},
                                       ensure_ascii=False), encoding='utf-8')
        self.operation = 'fetch'
        self.fetch_error.clear()
        self.fetch_error.setVisible(False)
        self.summary.setText(
            f'{len(documents)} Cloud-Dateien werden mit einem gemeinsamen Inventar-Schnappschuss gelesen.'
        )
        self.timed_out = False
        self.timer.start(600_000)
        self.process.start(str(self.executable), [
            'fetch-batch', '--folder-id', self.folder,
            '--manifest', str(manifest), '--report', str(self.fetch_report_path),
        ])

    def fetch_progress(self):
        if self.operation != 'fetch':
            return
        output = bytes(self.process.readAllStandardOutput()).decode('utf-8', 'replace')
        for line in output.splitlines():
            if line.startswith('FETCH '):
                parts = line.split()
                if len(parts) >= 5:
                    self.timer.start(180_000)
                    self.summary.setText(
                        f'Cloud-Datei {parts[1]} wird gelesen: {" ".join(parts[2:-1])} '
                        f'(Versuch {parts[-1]}). Inventar wurde nur einmal geladen.'
                    )
            elif line.startswith('FETCH-DONE '):
                parts = line.split()
                if len(parts) >= 3:
                    try:
                        completed = int(parts[1].split('/')[0])
                        self.progress.setValue(completed)
                        self.progress.setFormat(
                            f'{completed}/{self.fetch_total} Bücher verarbeitet · '
                            f'{len(self.skipped_cloud_ids)} übersprungen'
                        )
                    except ValueError:
                        pass

    def finished_fetch(self, exit_code, exit_status):
        self.timer.stop()
        self.process.readAllStandardOutput()
        try:
            if exit_code != 0 and not self.fetch_report_path.is_file():
                stderr = bytes(self.process.readAllStandardError()).decode('utf-8', 'replace').strip()
                reason = ('Zeitlimit von 180 Sekunden überschritten.' if self.timed_out else
                          stderr or f'Adapter beendet mit Exitcode {exit_code} ({exit_status}).')
                raise ValueError(reason)
            report = json.loads(self.fetch_report_path.read_text(encoding='utf-8'))
            for result in report['documents']:
                cloud_id = result['cloud_id']
                path = self.source_files[cloud_id]
                document = next(doc for doc in self.pending_documents if doc['cloud_id'] == cloud_id)
                if result['status'] == 'downloaded':
                    actual = self.file_sha256(path) if path.is_file() else None
                    if actual != document.get('original_body_sha256'):
                        self.source_files.pop(cloud_id, None)
                        result['status'] = 'skipped'
                        result['error'] = 'Ausgabedatei fehlt oder SHA-256 weicht vom Inventar ab.'
                    else:
                        self.fetch_completed_bytes += path.stat().st_size
                if result['status'] == 'skipped':
                    self.source_files.pop(cloud_id, None)
                    self.skipped_cloud_ids.add(cloud_id)
                    self.skipped_files.append({
                        'cloud_id': cloud_id, 'name': result.get('name'),
                        'format': document.get('format'),
                        'cloud_revision': document.get('cloud_revision'),
                        'attempts': result.get('attempts', 5), 'error': result.get('error'),
                    })
            if self.skipped_files:
                self.write_skip_report()
            self.progress.setValue(self.fetch_total)
            self.progress.setFormat(
                f'{self.fetch_total}/{self.fetch_total} Bücher verarbeitet · '
                f'{self.fetch_completed_bytes / (1024 ** 2):.0f} MiB gelesen · '
                f'{len(self.skipped_cloud_ids)} übersprungen'
            )
        except (OSError, ValueError, KeyError, TypeError, StopIteration) as error:
            self.summary.setText(f'Cloud-Dateiabruf fehlgeschlagen: {error}. Es wurde noch nichts importiert.')
            return
        self.pending_documents = []
        self.build_import_plan()

    @staticmethod
    def file_sha256(path):
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        return digest.hexdigest()

    def write_skip_report(self):
        if not self.skipped_files:
            return
        report_dir = Path(config_dir) / 'plugins' / 'remarkable-tag-state' / 'reports'
        report_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().astimezone().strftime('%Y%m%d-%H%M%S')
        report_path = report_dir / f'{self.folder}-skipped-cloud-files-{stamp}.json'
        payload = {
            'schema_version': 1,
            'folder_id': self.folder,
            'library_id': str(self.database.library_id),
            'skipped': self.skipped_files,
        }
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=report_dir,
                                prefix='.skipped-', delete=False) as stream:
            staged = Path(stream.name)
            try:
                os.chmod(staged, 0o600)
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
                staged.replace(report_path)
            finally:
                staged.unlink(missing_ok=True)

    def build_import_plan(self):
        try:
            self.import_plan = plan_cloud_imports(
                self.database, self.inventory, self.source_files,
                already_linked={link['cloud_id'] for link in self.mapping['links']},
                reserved_book_ids={link['book_id'] for link in self.mapping['links']},
                expected_folder_id=self.folder,
                skipped_cloud_ids=self.skipped_cloud_ids,
            )
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.summary.setText(f'Importvorschau fehlgeschlagen: {error}')
            return
        counts = {outcome: sum(item.outcome == outcome for item in self.import_plan)
                  for outcome in ('import', 'add_format', 'link', 'review')}
        self.import_button.setText(f'Cloud-Bücher importieren ({counts["import"] + counts["add_format"]})')
        self.import_button.setEnabled(bool(counts['import'] + counts['add_format'] + counts['link']))
        self.import_review_count = counts['review']
        self.book_summary.setText(
            f'{len(self.rows)} bestehende Links geprüft. Importvorschau: '
            f'{counts["import"]} neue Bücher, {counts["add_format"]} fehlende Formate, '
            f'{counts["link"]} weitere sichere Links, {counts["review"]} Fälle zur Prüfung. '
            'Der Tag-Sync bleibt bis zur vollständigen Buchzuordnung gesperrt.'
        )
        self.render_import_plan()
        self.summary.setText('Vorschau bereit. Es wurden noch keine Bibliotheksdaten geändert.')

    def render_import_plan(self):
        labels = {'import': 'Importieren', 'add_format': 'Format ergänzen',
                  'link': 'Verknüpfen', 'review': 'Prüfung nötig'}
        self.table.setSortingEnabled(False)
        for item in self.import_plan:
            candidates = [self.database.field_for('title', book_id) for book_id in item.candidate_book_ids
                          if self.database.has_id(book_id)]
            review = item.reason
            if candidates:
                review += ' Kandidaten: ' + ', '.join(candidates)
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = [item.metadata.title, labels[item.outcome], '', review]
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        self.table.resizeRowsToContents()
        self.table.setSortingEnabled(True)

    def import_cloud_books(self):
        new_books = sum(item.outcome == 'import' for item in self.import_plan)
        new_formats = sum(item.outcome == 'add_format' for item in self.import_plan)
        safe_links = sum(item.outcome == 'link' for item in self.import_plan)
        if not (new_books or new_formats or safe_links):
            return
        size = sum(item.path.stat().st_size for item in self.import_plan
                   if item.outcome in {'import', 'add_format', 'link'})
        answer = QMessageBox.question(
            self, 'Cloud-Bücher nach Calibre übernehmen',
            f'{new_books} neue Bücher importieren, {new_formats} fehlende Formate ergänzen '
            f'und {safe_links} sichere Verknüpfungen speichern?\n\n'
            f'Unveränderte Quelldateien: {size / (1024 ** 3):.2f} GiB. '
            f'{self.import_review_count} mehrdeutige Fälle bleiben unangetastet.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.import_button.setEnabled(False)
        self.applying = True
        self.operation = 'fresh_inventory'
        self.fresh_inventory_path = Path(self.work.name) / 'fresh-inventory.json'
        self.summary.setText('Cloud-Revisionen werden vor dem Calibre-Import erneut geprüft …')
        self.timer.start(90_000)
        self.process.start(str(self.executable), [
            'inventory', '--output', str(self.fresh_inventory_path), '--folder-id', self.folder,
        ])

    def finished_fresh_inventory(self, exit_code):
        self.timer.stop()
        self.applying = False
        try:
            if exit_code != 0:
                raise ValueError('Frische Cloud-Revisionen konnten nicht geprüft werden.')
            fresh = json.loads(self.fresh_inventory_path.read_text(encoding='utf-8'))
            if (fresh.get('root_folder_id') != self.folder or fresh.get('unreadable_count') != 0
                    or fresh.get('unknown_scope_count') != 0):
                raise ValueError('Das aktuelle Cloud-Inventar ist unvollständig oder gehört zu einem anderen Ordner.')
            before = {doc['cloud_id']: doc['cloud_revision'] for doc in self.inventory['documents']
                      if doc['scope'] == 'active' and doc['format'] in {'epub', 'pdf'}}
            after = {doc['cloud_id']: doc['cloud_revision'] for doc in fresh['documents']
                     if doc['scope'] == 'active' and doc['format'] in {'epub', 'pdf'}}
            if before != after:
                raise ValueError('Bücher oder Revisionen haben sich seit der Vorschau geändert. Bitte neu prüfen.')
            gui = self.parent()
            if (gui is not None and str(gui.current_db.new_api.library_id) != self.mapping['library_id']):
                raise ValueError('Die aktive Calibre-Bibliothek wurde seit der Vorschau gewechselt.')
            self.write_import_journal()
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.summary.setText(f'Import gestoppt; keine Bücher wurden durch diesen Lauf übernommen: {error}')
            self.import_button.setEnabled(True)
            return
        self.import_queue = [item for item in self.import_plan
                             if item.outcome in {'import', 'add_format', 'link'}]
        self.imported_count = self.added_format_count = self.linked_count = 0
        self.applying = True
        self.importing = True
        self.apply_next_import()

    def apply_next_import(self):
        if not self.import_queue:
            self.importing = False
            self.applying = False
            self.operation = 'ready'
            self.apply_button.setEnabled(False)
            self.import_button.setEnabled(False)
            self.book_summary.setText(
                f'Buchimport abgeschlossen: {self.imported_count} Bücher importiert, '
                f'{self.added_format_count} Formate ergänzt, {self.linked_count} Verknüpfungen gespeichert; '
                f'{self.import_review_count} Fälle bleiben offen.'
            )
            self.summary.setText('Bitte „Abgleich prüfen“ erneut öffnen, um die importierten Bücher frisch zu verifizieren.')
            return
        item = self.import_queue.pop(0)
        self.summary.setText(f'Calibre wird aktualisiert: {item.metadata.title}')
        try:
            result = apply_cloud_imports(self.database, [item])
            self.save_import_links(result['links'])
            self.imported_count += len(result['imported_book_ids'])
            self.added_format_count += len(result['added_format_book_ids'])
            if item.outcome == 'link':
                self.linked_count += 1
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.importing = False
            self.applying = False
            self.operation = 'ready'
            self.summary.setText(
                f'Import wurde angehalten: {error}. Bereits abgeschlossene Bücher bleiben in Calibre verknüpft; '
                'bitte den Abgleich erneut laden.'
            )
            return
        from qt.core import QTimer
        QTimer.singleShot(0, self.apply_next_import)

    def write_import_journal(self):
        directory = self.mapping_state.parent / f'{self.mapping_state.stem}-importe'
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / f'{uuid4()}.json'
        with open(path, 'x', encoding='utf-8', opener=private_open) as stream:
            json.dump({
                'library_id': self.mapping['library_id'], 'folder_id': self.folder,
                'documents': [{'cloud_id': item.cloud_id, 'revision': item.cloud_revision,
                               'sha256': item.cloud_sha256, 'outcome': item.outcome,
                               'candidate_book_ids': item.candidate_book_ids}
                              for item in self.import_plan],
            }, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())

    def save_import_links(self, records):
        if not records:
            return
        if self.mapping_state is None:
            raise ValueError('Kein dauerhafter Speicher für die Buchzuordnung konfiguriert.')
        links = {item['cloud_id']: item for item in self.mapping['links']}
        local_ids = {item['book_id']: item['cloud_id'] for item in self.mapping['links']}
        documents = {doc['cloud_id']: doc for doc in self.inventory['documents']}
        for record in records:
            other_cloud = local_ids.get(record['book_id'])
            if other_cloud and other_cloud != record['cloud_id']:
                raise ValueError(f'Calibre-Buch ist bereits mit Cloud-Dokument {other_cloud} verknüpft.')
            document = documents.get(record['cloud_id'])
            if document is None:
                raise ValueError('Cloud-Dokument fehlt im bestätigten Inventar.')
            entry = {
                'cloud_id': record['cloud_id'], 'cloud_revision': record['cloud_revision'],
                'cloud_name': document['name'], 'format': record['format'],
                'sha256': record['sha256'], 'book_id': record['book_id'],
                'book_uuid': record['book_uuid'],
            }
            if record['cloud_id'] in links and links[record['cloud_id']] != entry:
                raise ValueError(f'Bestehende Cloud-Zuordnung wurde geändert: {record["cloud_id"]}')
            links[record['cloud_id']] = entry
            local_ids[record['book_id']] = record['cloud_id']
        updated = dict(self.mapping)
        updated['links'] = list(links.values())
        linked_ids = set(links)
        updated['unresolved'] = [row for row in self.mapping.get('unresolved', [])
                                 if row.get('cloud_id') not in linked_ids]
        self.mapping_state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.mapping_state.exists():
            backup = Path(str(self.mapping_state) + '.before-sync')
            if not backup.exists():
                with self.mapping_state.open('rb') as source, open(backup, 'xb', opener=private_open) as target:
                    target.write(source.read())
        stream = NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.mapping_state.parent, delete=False)
        staged = Path(stream.name)
        try:
            with stream:
                json.dump(updated, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            staged.replace(self.mapping_state)
        finally:
            staged.unlink(missing_ok=True)
        self.mapping = updated

    def save_mapping_snapshot(self):
        self.mapping_state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.mapping_state.exists():
            backup = Path(str(self.mapping_state) + '.before-sync')
            if not backup.exists():
                with self.mapping_state.open('rb') as source, open(backup, 'xb', opener=private_open) as target:
                    target.write(source.read())
        stream = NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.mapping_state.parent, delete=False)
        staged = Path(stream.name)
        try:
            with stream:
                json.dump(self.mapping, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            staged.replace(self.mapping_state)
        finally:
            staged.unlink(missing_ok=True)

    def render(self, rows):
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        checked = to_calibre = to_cloud = 0
        for index, row in enumerate(rows):
            plan = row['plan']
            if plan is None:
                cells = row['title'], '', '', row['issue']
            else:
                checked += 1
                to_calibre += len(plan.to_calibre)
                to_cloud += len(plan.to_cloud)
                review = [f'{tag} (Calibre)' for tag in plan.unsupported_in_calibre]
                review.extend(f'{tag} (reMarkable)' for tag in plan.unsupported_in_cloud)
                review.extend(f'{tag} (in Calibre entfernt)' for tag in plan.removed_in_calibre)
                review.extend(f'{tag} (auf reMarkable entfernt)' for tag in plan.removed_in_cloud)
                cells = row['title'], ', '.join(plan.to_calibre), ', '.join(plan.to_cloud), ', '.join(review)
            for column, value in enumerate(cells):
                self.table.setItem(index, column, QTableWidgetItem(value))
        self.table.resizeRowsToContents()
        self.table.setSortingEnabled(True)
        self.summary.setText(
            f'{checked} von {len(rows)} Zuordnungen geprüft. {to_calibre} Tag-Vorschläge nach Calibre, '
            f'{to_cloud} nach reMarkable. Entfernte Tags bleiben zur Prüfung offen.'
        )

    def apply(self):
        answer = QMessageBox.question(
            self, 'Tag-Abgleich anwenden',
            f'Die angezeigten Tag-Ergänzungen für {len(self.rows)} geprüfte Zuordnungen übernehmen?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.apply_button.setEnabled(False)
        try:
            request = cloud_batch(self.database, self.rows)
            attempts = self.state.parent / f'{self.state.stem}-versuche'
            attempts.mkdir(mode=0o700, parents=True, exist_ok=True)
            journal = attempts / f'{uuid4()}.json'
            with open(journal, 'x', encoding='utf-8', opener=private_open) as stream:
                json.dump({'cloud': request, 'calibre': [asdict(row['plan']) for row in self.rows]},
                          stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            request_path = Path(self.work.name) / 'apply.json'
            request_path.write_text(json.dumps(request, ensure_ascii=False), encoding='utf-8')
        except (OSError, KeyError, TypeError, ValueError) as error:
            self.summary.setText(str(error))
            return
        self.applying = True
        self.operation = 'tag_apply'
        self.summary.setText('Bestätigter Tag-Abgleich läuft …')
        self.timer.start(180_000)
        self.process.start(str(self.executable), ['apply-tag-plan', '--input', str(request_path), '--apply'])

    def finished_apply(self, exit_code):
        self.applying = False
        try:
            if exit_code != 0:
                raise ValueError('Cloud-Schreibvorgang konnte nicht bestätigt werden.')
            receipt = json.loads(bytes(self.process.readAllStandardOutput()))
            baseline, changed = complete_tag_batch(self.database, self.rows, receipt, self.baseline)
            if baseline != self.baseline or not self.state.exists():
                stream = NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.state.parent, delete=False)
                staged = Path(stream.name)
                try:
                    with stream:
                        json.dump(baseline, stream, ensure_ascii=False)
                        stream.flush()
                        os.fsync(stream.fileno())
                    staged.replace(self.state)
                finally:
                    staged.unlink(missing_ok=True)
        except (OSError, KeyError, TypeError, ValueError) as error:
            self.summary.setText(f'{error} Bitte eine neue Vorschau laden und den aktuellen Stand prüfen.')
            return
        if changed and self.parent() is not None:
            self.parent().library_view.model().refresh_ids(changed)
        self.summary.setText(f'Abgleich für {len(self.rows)} Zuordnungen bestätigt. '
                             f'Calibre-Tags an {len(changed)} Büchern geändert.')

    def reject(self):
        if not self.applying:
            super().reject()

    def closeEvent(self, event):
        if self.applying:
            event.ignore()
        else:
            super().closeEvent(event)

    def cleanup(self):
        self.timer.stop()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(1000)
        self.work.cleanup()


def private_open(path, flags):
    return os.open(path, flags, 0o600)
