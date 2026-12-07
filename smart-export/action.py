import os
import traceback
from calibre.gui2.actions import InterfaceAction
from calibre.gui2 import error_dialog, info_dialog, question_dialog
from calibre.customize.conversion import OptionRecommendation
from calibre.customize.ui import available_input_formats
from calibre.gui2.convert.single import Config
from calibre.ptempfile import PersistentTemporaryFile
from calibre_plugins.remarkable_smart_export.core.export import choose

DEVICES = {'reMarkable Paper Pro (Folder)', 'reMarkable Paper Pro Move (Folder)', 'reMarkable Cloud'}

class SmartExportAction(InterfaceAction):
    name = 'reMarkable Smart Export'
    action_spec = ('reMarkable Smart Export', 'sync.png', 'EPUB bevorzugen; PDF nur als Alternative', None)
    dont_add_to = frozenset(('context-menu-device',))
    action_add_menu = True

    def genesis(self):
        self.qaction.triggered.connect(self.export)
        self.create_menu_action(self.qaction.menu(), 'remarkable-cloud-tag-preview', 'Abgleich prüfen',
                                triggered=self.preview_cloud_tags)

    def preview_cloud_tags(self, checked=False):
        from .tag_preview import open_preview
        open_preview(self.gui)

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
            conversions, missing = [], []
            for bid in ids:
                target, source = choose(db.new_api.formats(bid), supported)
                if source:
                    conversions.append((bid, source))
                elif target:
                    groups[target].append(bid)
                else:
                    missing.append(str(db.new_api.field_for('title', bid)))
            if conversions and not question_dialog(gui, 'reMarkable Smart Export', f'{len(conversions)} Buch/Bücher nach EPUB konvertieren und exportieren? Originalformate bleiben erhalten. Bitte während der Konvertierung Gerät und Bibliothek nicht wechseln.'):
                return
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
