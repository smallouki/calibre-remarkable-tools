"""Calibre-side duplicate review with explicitly selected actions."""
import unicodedata
from collections import defaultdict

from calibre.gui2 import Dispatcher, error_dialog, info_dialog, question_dialog
from calibre.gui2.threaded_jobs import ThreadedJob
from calibre_plugins.remarkable_smart_export.core.format_hash import format_sha256
from qt.core import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QLabel,
                     QTableWidget, QTableWidgetItem, QVBoxLayout, QHeaderView, Qt)


def _key(value):
    value = unicodedata.normalize('NFKD', str(value or '')).casefold()
    return ' '.join(''.join(char if char.isalnum() else ' ' for char in value).split())


def _book_record(database, book_id, abort=None):
    if abort is not None and abort.is_set():
        raise InterruptedError('Dublettenprüfung abgebrochen.')
    mi = database.get_metadata(book_id)
    title = _key(mi.title)
    authors = tuple(sorted(_key(a) for a in (mi.authors or ()) if _key(a)))
    formats = tuple(str(f).upper() for f in (database.formats(book_id) or ()))
    hashes = set()
    for fmt in formats:
        if abort is not None and abort.is_set():
            raise InterruptedError('Dublettenprüfung abgebrochen.')
        try:
            hashes.add((fmt, format_sha256(database, book_id, fmt)))
        except (AttributeError, KeyError, ValueError, OSError):
            continue
    return (str(mi.title or '(ohne Titel)'), ', '.join(mi.authors or ()),
            ', '.join(formats) or '—', title, authors, hashes)


def duplicate_groups(database, abort=None, progress=None):
    """Return groups with exact normalized title/author or identical-format evidence."""
    ids = list(database.all_book_ids())
    records = {}
    total = len(ids)
    for index, book_id in enumerate(ids, 1):
        records[book_id] = _book_record(database, book_id, abort)
        if progress is not None:
            progress(index / max(total, 1), f'{index}/{total} Bücher geprüft')

    parents = {book_id: book_id for book_id in ids}

    def root(book_id):
        while parents[book_id] != book_id:
            parents[book_id] = parents[parents[book_id]]
            book_id = parents[book_id]
        return book_id

    def join(left, right):
        a, b = root(left), root(right)
        if a != b:
            parents[max(a, b)] = min(a, b)

    by_metadata, by_hash = defaultdict(list), defaultdict(list)
    for book_id, record in records.items():
        if record[3] and record[4]:
            by_metadata[(record[3], record[4])].append(book_id)
        for fingerprint in record[5]:
            by_hash[fingerprint].append(book_id)
    evidence = defaultdict(set)
    for label, groups in (("Titel und Autor", by_metadata), ("Identischer Format-Hash", by_hash)):
        for group in groups.values():
            if len(group) < 2:
                continue
            anchor = group[0]
            for other in group[1:]:
                evidence[tuple(sorted((anchor, other)))].add(label)
                join(anchor, other)
    components = defaultdict(set)
    for book_id in ids:
        components[root(book_id)].add(book_id)
    result = []
    for members in components.values():
        if len(members) < 2:
            continue
        group_evidence = sorted({label for pair, labels in evidence.items()
                                 if pair[0] in members and pair[1] in members for label in labels})
        member_ids = sorted(members)
        identities = set()
        complete_hash_coverage = True
        format_digests, format_owners = defaultdict(set), defaultdict(set)
        identity_confirmed = True
        for book_id in member_ids:
            record = records[book_id]
            format_count = len([fmt for fmt in record[2].split(', ') if fmt != '—'])
            complete_hash_coverage = (complete_hash_coverage and bool(record[5])
                                      and len(record[5]) == format_count)
            identity_confirmed = identity_confirmed and bool(record[3]) and bool(record[4])
            identities.add((record[3], record[4]))
            for fmt, digest in record[5]:
                format_digests[fmt].add(digest)
                format_owners[fmt].add(book_id)
        automatic_target = None
        compatible_formats = all(len(digests) == 1 for digests in format_digests.values())
        has_shared_identical_format = any(len(owners) > 1 for owners in format_owners.values())
        if (identity_confirmed and complete_hash_coverage and len(identities) == 1 and compatible_formats
                and has_shared_identical_format):
            automatic_target = member_ids[0]
        result.append({'ids': member_ids, 'evidence': ', '.join(group_evidence),
                       'records': records, 'automatic_target': automatic_target})
    return sorted(result, key=lambda group: min(group['ids']))


def move_to_trash(database, book_ids):
    """Move explicitly selected Calibre records to its recoverable trash."""
    ids = sorted(set(book_ids))
    if ids:
        database.remove_books(ids, permanent=False)


def merge_books(database, target, sources):
    """Merge selected sources into target, preserving every conflicting format."""
    api = getattr(database, 'new_api', database)
    sources = list(dict.fromkeys(source for source in sources if source != target))
    if not sources or not api.has_id(target) or any(not api.has_id(source) for source in sources):
        raise ValueError('Zusammenführungsziel oder Quellbuch fehlt.')
    source_formats = {source: {str(fmt).upper() for fmt in (api.formats(source) or ())}
                      for source in sources}
    target_formats = {str(fmt).upper() for fmt in (api.formats(target) or ())}
    for source, formats in source_formats.items():
        for fmt in sorted(formats - target_formats):
            path = api.format(source, fmt, as_path=True)
            if path:
                with open(path, 'rb') as stream:
                    database.add_format(target, fmt, stream, index_is_id=True, notify=False, replace=False)
                target_formats.add(fmt)
    api.merge_book_metadata(target, sources, False, save_alternate_cover=True)
    api.merge_extra_files(target, sources)
    move_to_trash(api, sources)


def apply_duplicate_plan(database, groups, plans, abort=None, progress=None):
    """Revalidate the scan snapshot, then apply explicitly confirmed actions."""
    api = getattr(database, 'new_api', database)
    affected = set()
    for plan in plans.values():
        affected.update(plan['trash'])
        for target, sources in plan['merges'].items():
            affected.add(target)
            affected.update(sources)
    expected = {}
    for group in groups:
        expected.update(group['records'])
    affected = sorted(affected)
    for index, book_id in enumerate(affected, 1):
        if abort is not None and abort.is_set():
            raise InterruptedError('Dublettenbereinigung abgebrochen.')
        if not api.has_id(book_id) or _book_record(api, book_id, abort) != expected.get(book_id):
            raise ValueError(f'Buch {book_id} wurde seit dem Scan verändert. Bitte Dublettenprüfung erneut starten.')
        if progress is not None:
            progress(0.5 * index / max(len(affected), 1), f'Prüfe aktuellen Stand: {index}/{len(affected)}')

    changed = set()
    total_actions = sum(len(plan['merges']) + bool(plan['trash']) for plan in plans.values())
    done = 0
    for plan in plans.values():
        if abort is not None and abort.is_set():
            raise InterruptedError('Dublettenbereinigung abgebrochen.')
        for target, sources in plan['merges'].items():
            merge_books(database, target, sources)
            changed.add(target)
            changed.update(sources)
            done += 1
            if progress is not None:
                progress(0.5 + 0.5 * done / max(total_actions, 1), f'{done}/{total_actions} Aktionen ausgeführt')
        if plan['trash']:
            move_to_trash(api, plan['trash'])
            changed.update(plan['trash'])
            done += 1
            if progress is not None:
                progress(0.5 + 0.5 * done / max(total_actions, 1), f'{done}/{total_actions} Aktionen ausgeführt')
    return {'changed_ids': sorted(changed), 'merge_count': sum(
        len(sources) for plan in plans.values() for sources in plan['merges'].values()),
        'trash_count': sum(len(plan['trash']) for plan in plans.values())}


def open_duplicate_review(gui):
    if gui.current_view() is not gui.library_view:
        return info_dialog(gui, 'Calibre-Dubletten', 'Bitte zuerst die Bibliotheksansicht öffnen.', show=True)
    calibre_database = gui.current_db
    database = calibre_database.new_api
    library_id = str(database.library_id)

    def work(notifications, abort, log):
        def progress(fraction, message):
            notifications.put((fraction, message))
        log('Scanning Calibre library for duplicate candidates')
        return duplicate_groups(calibre_database.new_api, abort=abort, progress=progress)

    def finished(job):
        if getattr(job, 'killed', False):
            return
        if job.failed:
            return error_dialog(gui, 'Calibre-Dubletten', 'Dublettenprüfung fehlgeschlagen.',
                                det_msg=str(job.exception or job.details), show=True)
        if str(gui.current_db.new_api.library_id) != library_id:
            return error_dialog(gui, 'Calibre-Dubletten',
                                'Die Bibliothek wurde während der Prüfung gewechselt. Bitte erneut starten.',
                                show=True)
        groups = job.result
        if not groups:
            return info_dialog(gui, 'Calibre-Dubletten', 'Keine Kandidatengruppen gefunden.', show=True)
        DuplicateReviewDialog(gui, calibre_database, groups).exec()

    job = ThreadedJob('Calibre', 'Calibre: Dublettenkandidaten prüfen', work, (), {},
                      callback=Dispatcher(finished, parent=gui))
    gui.device_manager.job_manager.run_threaded_job(job)


class DuplicateReviewDialog(QDialog):
    """Review candidates; delete or merge actions are only run on explicit request."""

    def __init__(self, gui, database, groups):
        super().__init__(gui)
        self.gui, self.database, self.groups = gui, database, groups
        self.setWindowTitle('Calibre-Dubletten prüfen')
        self.resize(1180, 620)
        automatic_count = sum(len(group['ids']) - 1 for group in groups if group['automatic_target'] is not None)
        self.summary = QLabel(
            f'{sum(len(group["ids"]) for group in groups)} Bücher in {len(groups)} Kandidatengruppen. '
            f'{automatic_count} eindeutige Dubletten mit übereinstimmenden Metadaten und kollisionsfreien Formaten '
            'sind als Quellen vorausgewählt. '
            'Das jeweilige Ziel bleibt erhalten und ist ebenfalls als Zeile sichtbar; seine Calibre-ID steht in der Tabelle. '
            'Wähle die Aktionen ganz rechts und klicke danach auf „Bereinigen“.', self)
        self.summary.setWordWrap(True)
        self.table = QTableWidget(0, 7, self)
        self.table.setHorizontalHeaderLabels(
            ['Gruppe', 'Calibre-ID', 'Titel', 'Autor', 'Formate', 'Treffergrund', 'Aktion'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.item_ids, self.group_ids, self.actions = {}, {}, {}
        for group_index, group in enumerate(groups):
            for book_id in group['ids']:
                title, authors, formats, *_ = group['records'][book_id]
                row = self.table.rowCount()
                self.table.insertRow(row)
                values = [str(group_index + 1), str(book_id), title, authors, formats, group['evidence']]
                for col, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setData(Qt.ItemDataRole.UserRole, book_id)
                    if col == 1 and book_id == group['automatic_target']:
                        item.setToolTip('Vorausgewähltes Zielbuch: Dieser Calibre-Datensatz bleibt erhalten.')
                    self.table.setItem(row, col, item)
                self.item_ids[row] = book_id
                self.group_ids[row] = group_index
                action = QComboBox(self.table)
                action.setWhatsThis('Lege fest, ob dieses Buch erhalten, in den Papierkorb verschoben oder in ein anderes '
                                     'Buch dieser Gruppe übernommen wird. Beim Zusammenführen bleibt das angegebene Ziel erhalten.')
                action.addItem('Dieses Buch behalten', None)
                action.addItem('Dieses Buch in den Papierkorb verschieben', ('trash', None))
                for target_id in group['ids']:
                    if target_id != book_id:
                        target_record = group['records'][target_id]
                        target_title, target_authors = target_record[0], target_record[1]
                        label = (f'Dieses Buch → Ziel #{target_id}: {target_title} — {target_authors} '
                                 '(Ziel bleibt erhalten)')
                        action.addItem(label, ('merge', target_id))
                        action.setItemData(action.count() - 1, label, Qt.ItemDataRole.ToolTipRole)
                if group['automatic_target'] is not None and book_id != group['automatic_target']:
                    action.setCurrentIndex(next(
                        index for index in range(action.count())
                        if action.itemData(index) == ('merge', group['automatic_target'])))
                self.actions[row] = action
                self.table.setCellWidget(row, 6, action)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        self.clean_button = buttons.addButton('Bereinigen', QDialogButtonBox.ButtonRole.ActionRole)
        self.clean_button.setWhatsThis('Führt die in der letzten Spalte ausgewählten Aktionen aus. '
                                       'Zusammenführungsziele bleiben erhalten; gelöschte Calibre-Bücher landen im Papierkorb.')
        self.clean_button.clicked.connect(self.clean_selected)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.summary)
        layout.addWidget(self.table)
        layout.addWidget(buttons)

    def clean_selected(self):
        plans = {}
        for row, action in self.actions.items():
            value = action.currentData()
            if value is None:
                continue
            group_index = self.group_ids[row]
            book_id = self.item_ids[row]
            plan = plans.setdefault(group_index, {'merges': defaultdict(list), 'trash': []})
            kind, target = value
            if kind == 'trash':
                plan['trash'].append(book_id)
            else:
                plan['merges'][target].append(book_id)

        if not plans:
            return info_dialog(self, 'Calibre-Dubletten', 'Es wurden keine Bereinigungsaktionen ausgewählt.', show=True)
        for group_index, plan in plans.items():
            member_ids = set(self.groups[group_index]['ids'])
            sources = {source for items in plan['merges'].values() for source in items}
            targets = set(plan['merges'])
            if not (sources | targets | set(plan['trash'])) <= member_ids:
                return error_dialog(self, 'Aktionen prüfen',
                                    'Eine Aktion verweist auf ein Buch außerhalb ihrer Dublettengruppe.', show=True)
            if sources & targets:
                return error_dialog(self, 'Aktionen prüfen',
                                    'Ein Buch kann nicht zugleich Zusammenführungsquelle und Ziel sein.', show=True)
            if sources & set(plan['trash']):
                return error_dialog(self, 'Aktionen prüfen',
                                    'Ein Buch kann nicht zugleich zusammengeführt und in den Papierkorb verschoben werden.',
                                    show=True)
            if set(plan['trash']) & targets:
                return error_dialog(self, 'Aktionen prüfen',
                                    'Ein Zusammenführungsziel kann nicht zugleich in den Papierkorb verschoben werden.',
                                    show=True)
            records = self.groups[group_index]['records']
            for target, merge_sources in plan['merges'].items():
                target_formats = {fmt for fmt, _digest in records[target][5]}
                source_hashes = defaultdict(set)
                for source in merge_sources:
                    for fmt, digest in records[source][5]:
                        if fmt not in target_formats:
                            source_hashes[fmt].add(digest)
                conflicts = [fmt for fmt, digests in source_hashes.items() if len(digests) > 1]
                if conflicts:
                    return error_dialog(
                        self, 'Formatkonflikt zwischen Quellbüchern',
                        f'{", ".join(sorted(conflicts))} ist in mehreren Quellbüchern verschieden vorhanden. '
                        'Wähle für diese Formate nur ein Quellbuch zum Zusammenführen oder verschiebe die anderen '
                        'explizit in den Papierkorb.', show=True)
        merge_count = sum(len(items) for plan in plans.values() for items in plan['merges'].values())
        trash_count = sum(len(plan['trash']) for plan in plans.values())
        action_details = []
        for group_index, plan in plans.items():
            records = self.groups[group_index]['records']
            for target, sources_for_target in plan['merges'].items():
                target_title = records[target][0]
                source_list = ', '.join(f'#{source} {records[source][0]}' for source in sources_for_target)
                action_details.append(
                    f'Ziel #{target} „{target_title}“ bleibt erhalten; Quelle(n) {source_list} '
                    'werden übernommen und danach in den Papierkorb verschoben.')
            for source in plan['trash']:
                action_details.append(f'Buch #{source} „{records[source][0]}“ kommt in den Papierkorb.')
        summary = (f'{merge_count} Buch/Bücher werden in die jeweils ausgewählten Zielbücher übernommen; '
                   f'{trash_count} Buch/Bücher kommen in Calibres wiederherstellbaren Papierkorb. '
                   'Fehlende Formate und Zusatzdateien werden ergänzt. Vorhandene Zielformate werden nicht überschrieben.')
        if len(action_details) <= 12:
            summary += '\n\n' + '\n'.join(action_details)
        else:
            summary += (f'\n\n{len(action_details)} Einzelaktionen sind in der Dublettentabelle aufgeführt. '
                        'Die Ziel-ID steht in der Spalte „Calibre-ID“; das Ziel bleibt erhalten.')
        if not question_dialog(self, 'Dubletten bereinigen', summary):
            return

        self.clean_button.setEnabled(False)

        def work(notifications, abort, log):
            def progress(fraction, message):
                notifications.put((fraction, message))
            log('Revalidating selected duplicate actions before changing the Calibre library')
            return apply_duplicate_plan(self.database, self.groups, plans, abort=abort, progress=progress)

        def finished(job):
            if job.failed:
                self.clean_button.setEnabled(True)
                return error_dialog(self, 'Dublettenbereinigung fehlgeschlagen',
                                    'Calibre konnte die Bereinigung nicht vollständig abschließen. Bereits ausgeführte '
                                    'Aktionen können bestehen bleiben; Quellbücher liegen im Papierkorb.',
                                    det_msg=str(job.exception or job.details), show=True)
            if str(self.gui.current_db.new_api.library_id) != str(self.database.new_api.library_id):
                return error_dialog(self, 'Bibliothek gewechselt',
                                    'Bereinigung wurde abgeschlossen. Bitte die aktuelle Bibliothek neu laden.',
                                    show=True)
            model = self.gui.library_view.model()
            model.refresh_ids(job.result['changed_ids'], self.gui.library_view.currentIndex().row())
            info_dialog(self, 'Dublettenbereinigung',
                        f'{job.result["merge_count"]} Buch/Bücher zusammengeführt; '
                        f'{job.result["trash_count"]} in Calibres Papierkorb verschoben.', show=True)
            self.accept()

        job = ThreadedJob('Calibre', 'Calibre: Dubletten bereinigen', work, (), {},
                          callback=Dispatcher(finished, parent=self.gui),
                          killable=False)
        self.gui.device_manager.job_manager.run_threaded_job(job)
