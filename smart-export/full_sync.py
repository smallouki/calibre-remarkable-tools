"""Run safe Cloud book reconciliation followed by reading-state import."""
from calibre.gui2 import error_dialog, info_dialog

from .background_sync import start_background_sync
from .reading_sync import _ensure_position_column, open_reading_state_sync


def start_full_sync(gui):
    """Reconcile Cloud books, review uncertain cases, then import reading state."""
    try:
        if not _ensure_position_column(gui.current_db.new_api):
            return info_dialog(
                gui, 'Calibre-Neustart erforderlich',
                'Die Calibre-Spalte „reMarkable Lesestand“ wurde angelegt. Bitte Calibre neu starten '
                'und danach den Komplettabgleich erneut ausführen.', show=True,
            )
    except (ValueError, KeyError, TypeError) as error:
        return error_dialog(gui, 'reMarkable-Komplettabgleich', str(error), show=True)

    def books_reconciled(outcome):
        from .cloud_formats import start_cloud_formats_refresh
        start_cloud_formats_refresh(gui, automatic=True)
        summary = outcome['summary']
        if summary['review'] or summary['skipped'] or summary['limit_exceeded']:
            # The existing review dialog offers per-book resolutions and safe rechecks.
            from .tag_preview import open_preview
            open_preview(gui)

        def reading_state_imported(reading):
            message = (
                f'{summary["imported"]} Bücher importiert, {summary["formats_added"]} Formate ergänzt, '
                f'{summary["linked"]} exakte Dateien verknüpft. '
                f'{reading["positions"]} Lesestände aktualisiert, '
                f'{reading["annotation_archives"]} Anmerkungsarchive hinzugefügt, '
                f'{reading["unchanged"]} unverändert, {reading["skipped"]} übersprungen.'
            )
            if summary['review'] or summary['skipped'] or summary['limit_exceeded']:
                message += (f'\n{len(summary["review"])} Buchfälle wurden zur Einzelprüfung vorgelegt; '
                            f'{len(summary["skipped"])} Cloud-Dateien nach Wiederholungen übersprungen.')
                message += f'\nBericht: {outcome["report_path"]}'
            if summary['limit_exceeded']:
                message += '\n' + summary.get('message', '')
            info_dialog(gui, 'reMarkable-Komplettabgleich', message, show=True)

        open_reading_state_sync(gui, on_complete=reading_state_imported)

    start_background_sync(gui, on_success=books_reconciled)
