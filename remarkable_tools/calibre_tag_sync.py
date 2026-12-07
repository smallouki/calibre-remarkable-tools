"""Apply the Calibre side of a tag plan through Calibre's Cache API."""
from .core.tag_sync import scoped_document


def apply_calibre_tags(database, plan, current_inventory):
    link = plan.link
    if str(database.library_id) != link.library_id or database.field_for('uuid', link.book_id) != link.book_uuid:
        raise ValueError('Calibre-Bibliothek oder Buch stimmt nicht mit dem Plan überein')
    current = scoped_document(current_inventory, link)
    if current['cloud_revision'] != plan.cloud_revision or set(current['tags']) != set(plan.cloud_before):
        raise ValueError('Cloud-Dokument wurde seit der Vorschau verändert')
    before = set(plan.calibre_before)
    after = before | set(plan.to_calibre)
    actual = set(database.field_for('tags', link.book_id) or ())
    if actual == after:
        return False
    if actual != before:
        raise ValueError('Calibre-Tags wurden seit der Vorschau verändert')
    database.set_field('tags', {link.book_id: (*plan.calibre_before, *plan.to_calibre)})
    if set(database.field_for('tags', link.book_id) or ()) != after:
        raise ValueError('Calibre-Tags konnten nach dem Schreiben nicht verifiziert werden')
    return True
