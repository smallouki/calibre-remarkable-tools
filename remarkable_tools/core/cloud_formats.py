"""Plan the reMarkable formats to display for each linked Calibre book."""
from collections import defaultdict


SUPPORTED_FORMATS = ('epub', 'pdf')
FORMAT_LABELS = {'epub': 'EPUB', 'pdf': 'PDF'}


def plan_cloud_formats(library_id, folder_id, inventory, mapping, aliases, is_valid_book):
    """Return Calibre book IDs and active Cloud formats, after validating identity.

    ``aliases`` are device-view-only associations for Cloud files whose canonical
    sync mapping is absent or stale. They may contribute to this display column,
    but are not written into the canonical tag or reading-state mapping.
    """
    if (inventory.get('schema_version') != 1 or inventory.get('root_folder_id') != folder_id
            or inventory.get('unreadable_count') != 0
            or inventory.get('unknown_scope_count') != 0):
        raise ValueError('Cloud-Inventar ist unvollständig oder gehört zu einem anderen Ordner.')
    if (mapping.get('schema_version') != 1 or mapping.get('library_id') != library_id
            or mapping.get('folder_id') != folder_id):
        raise ValueError('Buchzuordnung gehört zu einer anderen Bibliothek oder Cloud.')

    links = {}
    for source in (mapping, aliases or {}):
        if not source:
            continue
        if (source.get('schema_version') != 1 or source.get('library_id') != library_id
                or source.get('folder_id') != folder_id):
            raise ValueError('Gerätezuordnung gehört zu einer anderen Bibliothek oder Cloud.')
        for link in source.get('links', ()):
            if isinstance(link, dict) and link.get('cloud_id'):
                links[link['cloud_id']] = link

    by_book = defaultdict(set)
    for document in inventory.get('documents', ()):
        book_format = document.get('format')
        if (document.get('scope') != 'active' or book_format not in SUPPORTED_FORMATS):
            continue
        link = links.get(document.get('cloud_id'))
        if not isinstance(link, dict) or link.get('format') != book_format:
            continue
        book_id, book_uuid = link.get('book_id'), link.get('book_uuid')
        if (not isinstance(book_id, int) or isinstance(book_id, bool) or book_id < 1
                or not isinstance(book_uuid, str) or not book_uuid
                or not is_valid_book(book_id, book_uuid)):
            continue
        by_book[book_id].add(book_format)

    return {
        book_id: ', '.join(FORMAT_LABELS[fmt] for fmt in SUPPORTED_FORMATS if fmt in formats)
        for book_id, formats in by_book.items()
    }
