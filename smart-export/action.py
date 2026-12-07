import os
import traceback
from calibre.gui2.actions import InterfaceAction
from calibre.gui2 import error_dialog, info_dialog
from calibre.customize.conversion import OptionRecommendation
from calibre.customize.ui import available_input_formats
from calibre.gui2.convert.single import Config
from calibre.ptempfile import PersistentTemporaryFile
from calibre_plugins.remarkable_smart_export.core.export import choose, unexportable_reason
from qt.core import QDialog, QDialogButtonBox, QMessageBox, QProcess, QTimer, QVBoxLayout

DEVICES = {'reMarkable Paper Pro (Folder)', 'reMarkable Paper Pro Move (Folder)', 'reMarkable Cloud'}

class SmartExportAction(InterfaceAction):
    name = 'reMarkable Smart Export'
    action_spec = ('reMarkable Smart Export', 'sync.png', 'EPUB bevorzugen; PDF nur als Alternative', None)
    dont_add_to = frozenset(('context-menu-device',))
    action_add_menu = True

    def genesis(self):
        self.qaction.triggered.connect(self.export)
        menu = self.qaction.menu()
        self.login_action = self.create_menu_action(
            menu, 'remarkable-cloud-login', 'Bei reMarkable anmelden',
            triggered=self.login_to_remarkable,
        )
        self.cloud_actions = [
            self.create_menu_action(menu, 'remarkable-cloud-tag-preview', 'Abgleich prüfen',
                                    triggered=self.preview_cloud_tags),
            self.create_menu_action(menu, 'remarkable-cloud-tag-sync', 'Tags jetzt abgleichen',
                                    triggered=self.sync_cloud_tags),
            self.create_menu_action(menu, 'remarkable-calibre-duplicates', 'Calibre-Dubletten prüfen',
                                    triggered=self.check_duplicates),
            self.create_menu_action(menu, 'remarkable-reading-state', 'Lesestand und Anmerkungen abrufen',
                                    triggered=self.sync_reading_state),
            self.create_menu_action(menu, 'remarkable-reading-state-export', 'Lesestand und Anmerkungen senden',
                                    triggered=self.send_reading_state),
            self.create_menu_action(menu, 'remarkable-background-import', 'Cloud-Bücher im Hintergrund abgleichen',
                                    triggered=self.background_sync),
            self.create_menu_action(menu, 'remarkable-cloud-formats', 'Formate auf reMarkable aktualisieren',
                                    triggered=self.refresh_cloud_formats),
            self.create_menu_action(menu, 'remarkable-full-sync',
                                    'Komplettabgleich: Bücher, Lesestand & Anmerkungen',
                                    triggered=self.full_sync),
        ]
        descriptions = {
            'remarkable-cloud-login': 'Melde Calibre mit deinem reMarkable-Konto an und wähle den Cloud-Ordner.',
            'remarkable-cloud-tag-preview': 'Prüfe erkannte Tag-Änderungen und Zuordnungen vor dem Übernehmen.',
            'remarkable-cloud-tag-sync': 'Gleicht bestätigte Tags mit dem ausgewählten Cloud-Ordner ab.',
            'remarkable-calibre-duplicates': 'Prüft Calibre auf mögliche Dubletten; Änderungen bleiben auswählbar.',
            'remarkable-reading-state': 'Ruft Lesestand und Anmerkungen aus der reMarkable Cloud ab.',
            'remarkable-reading-state-export': 'Zeigt eine Vorschau und sendet ausgewählte Lesedaten zurück.',
            'remarkable-background-import': 'Importiert Cloud-Bücher und ergänzt fehlende Formate in Calibre.',
            'remarkable-cloud-formats': 'Aktualisiert die Anzeige aktiver EPUB- und PDF-Dateien je Calibre-Buch.',
            'remarkable-full-sync': 'Führt Buch-, Tag- und Lesedaten-Abgleiche nacheinander aus.',
        }
        for action in [self.login_action, *self.cloud_actions]:
            action.setWhatsThis(descriptions.get(getattr(action, 'calibre_shortcut_unique_name', ''), ''))
        menu.addSeparator()
        self.help_action = self.create_menu_action(
            menu, 'remarkable-smart-export-help', 'Hilfe zu reMarkable Smart Export',
            triggered=self.show_help,
        )
        self.context_help_action = self.create_menu_action(
            menu, 'remarkable-smart-export-context-help', 'Kontexthilfe (Umschalt+F1)',
            triggered=self.show_context_help,
        )
        self.help_action.setWhatsThis('Öffnet die vollständige Offline-Anleitung zu Smart Export.')
        self.context_help_action.setWhatsThis('Danach ein Bedienelement anklicken, um dessen Kurzhilfe zu sehen.')
        menu.aboutToShow.connect(self.update_cloud_menu)
        self.update_cloud_menu()
        QTimer.singleShot(2500, self.auto_background_sync)

    @staticmethod
    def cloud_authenticated():
        try:
            from calibre_plugins.remarkable_cloud_driver.adapter import has_credentials
            return has_credentials()
        except (ImportError, OSError):
            return False

    def update_cloud_menu(self):
        authenticated = self.cloud_authenticated()
        self.login_action.setVisible(not authenticated)
        for action in self.cloud_actions:
            action.setVisible(authenticated)

    def show_help(self, checked=False):
        from .help import open_help
        open_help(self.gui)

    def show_context_help(self, checked=False):
        from .help import enter_context_help
        enter_context_help()

    def login_to_remarkable(self, checked=False):
        """Use the Cloud driver's own setup widget for Calibre-owned login."""
        try:
            from calibre.customize.ui import initialized_plugins
            driver = next(plugin for plugin in initialized_plugins()
                          if plugin.name == 'reMarkable Cloud')
        except (ImportError, StopIteration) as error:
            return error_dialog(
                self.gui, 'reMarkable Cloud',
                'Der reMarkable-Cloud-Treiber ist nicht installiert oder nicht geladen.',
                det_msg=str(error), show=True,
            )

        widget = driver.config_widget()
        # This entry is the first-run setup path, so a successful login should
        # leave the cloud device enabled after the user picks its sync folder.
        widget.enabled.setChecked(True)
        dialog = QDialog(self.gui)
        dialog.setWindowTitle('Bei reMarkable anmelden')
        layout = QVBoxLayout(dialog)
        layout.addWidget(widget)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=dialog,
        )
        layout.addWidget(buttons)

        def accept_setup():
            if widget.process.state() != QProcess.ProcessState.NotRunning:
                return info_dialog(
                    dialog, 'reMarkable Cloud',
                    'Bitte warte, bis Anmeldung oder Ordnerabruf abgeschlossen ist.', show=True,
                )
            if widget.validate():
                driver.save_settings(widget)
                dialog.accept()

        buttons.accepted.connect(accept_setup)
        buttons.rejected.connect(dialog.reject)
        try:
            dialog.exec()
        finally:
            # Closing the dialog must not leave a registration or inventory
            # process running in the background.
            widget.timeout.stop()
            if widget.process.state() != QProcess.ProcessState.NotRunning:
                widget.process.kill()
                widget.process.waitForFinished(1000)
            if widget.pending_token_path is not None:
                widget.pending_token_path.unlink(missing_ok=True)
            if widget.work is not None:
                widget.work.cleanup()
        self.update_cloud_menu()

    def preview_cloud_tags(self, checked=False):
        from .tag_preview import open_preview
        open_preview(self.gui)

    def sync_cloud_tags(self, checked=False):
        from .tag_background import start_background_tag_sync
        start_background_tag_sync(self.gui, force=True)

    def check_duplicates(self, checked=False):
        from .duplicates import open_duplicate_review
        open_duplicate_review(self.gui)

    def sync_reading_state(self, checked=False):
        from .reading_sync import open_reading_state_sync
        open_reading_state_sync(self.gui)

    def send_reading_state(self, checked=False):
        from .reading_sync import open_reading_state_export
        open_reading_state_export(self.gui)

    def background_sync(self, checked=False):
        from .background_sync import start_background_sync
        start_background_sync(
            self.gui, automatic=False,
            on_complete=self._refresh_cloud_formats_automatically,
        )

    def full_sync(self, checked=False):
        from .full_sync import start_full_sync
        start_full_sync(self.gui)

    def refresh_cloud_formats(self, checked=False):
        from .cloud_formats import start_cloud_formats_refresh
        start_cloud_formats_refresh(self.gui)

    def auto_background_sync(self):
        if not self.cloud_authenticated():
            return
        from .config import PREFERENCES
        if PREFERENCES.get('auto_cloud_import', False):
            from .background_sync import start_background_sync
            start_background_sync(
                self.gui, automatic=True,
                on_complete=self._after_startup_cloud_import,
            )
        else:
            self._start_automatic_tag_sync()
            self._refresh_cloud_formats_automatically()

    def _after_startup_cloud_import(self):
        self._start_automatic_tag_sync()
        self._refresh_cloud_formats_automatically()

    def _start_automatic_tag_sync(self):
        from .tag_background import start_background_tag_sync
        start_background_tag_sync(self.gui)

    def _refresh_cloud_formats_automatically(self):
        from .cloud_formats import start_cloud_formats_refresh
        start_cloud_formats_refresh(self.gui, automatic=True)

    def export(self, checked=False):
        gui = self.gui
        try:
            device = gui.device_manager.device
            if device is None or device.name not in DEVICES:
                return info_dialog(gui, 'reMarkable Smart Export', 'Bitte zuerst einen Exportordner mit einem unserer reMarkable-Treiber verbinden.', show=True)
            if gui.current_view() is not gui.library_view:
                return info_dialog(gui, 'reMarkable Smart Export', 'Bitte Bücher in der Calibre-Bibliothek auswählen.', show=True)
            view = gui.library_view
            rows = view.selectionModel().selectedRows()
            ids = [view.model().id(r) for r in rows]
            if not ids:
                return
            db = gui.current_db
            supported = available_input_formats()
            groups = {'epub': [], 'pdf': []}
            conversions, missing, skipped = [], [], []
            for bid in ids:
                formats = {str(fmt).lower() for fmt in db.new_api.formats(bid)}
                target, source = choose(formats, supported)
                if source:
                    title = db.new_api.field_for('title', bid) or f'Buch {bid}'
                    decision = ask_epub_decision(gui, title, source, 'pdf' in formats)
                    if decision == 'epub':
                        conversions.append((bid, source))
                    elif decision == 'pdf':
                        groups['pdf'].append(bid)
                    else:
                        skipped.append(title)
                elif target:
                    groups[target].append(bid)
                else:
                    title = db.new_api.field_for('title', bid) or f'Buch {bid}'
                    reason = unexportable_reason(formats, supported)
                    missing.append(f'{title}\n{reason}')
            jobs = []
            failed = []
            for bid, source in conversions:
                try:
                    jobs.append(self.make_job(db, bid, source))
                except Exception:
                    failed.append(str(db.new_api.field_for('title', bid)) + '\n' + traceback.format_exc())
            for fmt, book_ids in groups.items():
                if book_ids:
                    gui.sync_to_device(None, False, specific_format=fmt, send_ids=book_ids, do_auto_convert=False)
            if jobs:
                convert = gui.iactions['Convert Books']
                def completed(job):
                    # Native conversion adds the EPUB to the library. Do not send
                    # to a different device if the user disconnected in the meantime.
                    temp_files, fmt, bid = convert.conversion_jobs[job][:3]
                    if gui.current_db is not db:
                        convert.conversion_jobs.pop(job, None)
                        for f in temp_files:
                            try: os.unlink(f.name)
                            except OSError: pass
                        return error_dialog(gui, 'reMarkable Smart Export', 'Bibliothek wurde gewechselt; Konvertierung nicht übernommen.', show=True)
                    if job.failed:
                        return convert.book_converted(job)
                    if 'EPUB' in {x.upper() for x in db.new_api.formats(bid)}:
                        # Avoid overwriting an EPUB added while the job was running.
                        convert.conversion_jobs.pop(job, None)
                        for f in temp_files:
                            try: os.unlink(f.name)
                            except OSError: pass
                    else:
                        convert.book_converted(job)
                    if gui.device_manager.device is device and db.new_api.has_id(bid) and 'EPUB' in {x.upper() for x in db.new_api.formats(bid)}:
                        gui.sync_to_device(None, False, specific_format='epub', send_ids=[bid], do_auto_convert=False)
                    else:
                        info_dialog(gui, 'reMarkable Smart Export', 'EPUB erstellt, aber Zielgerät nicht mehr verbunden. Bitte erneut exportieren.', show=True)
                convert.queue_convert_jobs(jobs, True, [], [r.row() for r in rows], view.currentIndex(), completed)
            if missing or failed:
                error_dialog(gui, 'reMarkable Smart Export', 'Einige Bücher konnten nicht vorbereitet werden.', det_msg='\n\n'.join(missing + failed), show=True)
            if skipped:
                info_dialog(gui, 'reMarkable Smart Export',
                            f'{len(skipped)} Bücher wurden auf Wunsch nicht gesendet: ' + ', '.join(skipped),
                            show=True)
        except Exception:
            error_dialog(gui, 'reMarkable Smart Export', 'Export konnte nicht gestartet werden.', det_msg=traceback.format_exc(), show=True)

    def make_job(self, db, bid, source):
        d = Config(self.gui, db, bid, source, 'epub')
        files = []
        try:
            d.accept()
            if d.input_format.lower() != source or d.output_format.lower() != 'epub':
                raise ValueError('Unexpected conversion format')
            inp = PersistentTemporaryFile('.' + source)
            files.append(inp)
            with inp:
                db.copy_format_to(bid, source, inp, index_is_id=True)
            out = PersistentTemporaryFile('.epub')
            files.append(out)
            out.close()
            recs = list(d.recommendations)
            for attr, option in [('opf_file', 'read_metadata_from_opf'), ('cover_file', 'cover')]:
                f = getattr(d, attr, None)
                if f is not None:
                    files.insert(-1, f)
                    recs.append((option, f.name, OptionRecommendation.HIGH))
            # Keep full-resolution images and original styling where possible.
            overrides = {"output_profile": "tablet"}
            recs = [r for r in recs if r[0] not in overrides]
            recs.extend((k, v, OptionRecommendation.HIGH) for k, v in overrides.items())
            title = db.new_api.field_for('title', bid)
            return ('gui_convert_override', [inp.name, out.name, recs], 'reMarkable: ' + str(title), 'EPUB', bid, files)
        except Exception:
            for f in files:
                try: f.close(); os.unlink(f.name)
                except OSError: pass
            raise
        finally:
            d.break_cycles()


def ask_epub_decision(parent, title, source_format, has_pdf):
    """Ask per book whether to create EPUB, send PDF unchanged, or skip."""
    box = QMessageBox(parent)
    box.setWindowTitle('EPUB für reMarkable erzeugen?')
    box.setText(f'„{title}“ hat kein EPUB. Calibre kann ein EPUB aus {source_format.upper()} erzeugen. '
                'Die Originalformate bleiben erhalten.')
    epub_button = box.addButton('EPUB erzeugen und senden', QMessageBox.ButtonRole.AcceptRole)
    pdf_button = None
    if has_pdf:
        pdf_button = box.addButton('PDF unverändert senden', QMessageBox.ButtonRole.ActionRole)
    box.addButton('Überspringen', QMessageBox.ButtonRole.RejectRole)
    box.exec()
    selected = box.clickedButton()
    if selected is epub_button:
        return 'epub'
    if pdf_button is not None and selected is pdf_button:
        return 'pdf'
    return 'skip'
