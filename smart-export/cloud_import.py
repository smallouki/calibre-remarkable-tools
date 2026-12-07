"""Read and import Cloud books while preserving Calibre formats."""
from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Optional

from calibre.ebooks.metadata.book.base import Metadata
from calibre.ebooks.metadata.meta import get_metadata


@dataclass(frozen=True)
class CloudImportItem:
    cloud_id: str
    cloud_revision: str
    cloud_sha256: str
    book_format: str
    path: Optional[Path]
    metadata: Metadata
    outcome: str
    candidate_book_ids: tuple[int, ...]
    reason: str


def _digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def _read_metadata(document, path):
    book_format = document['format'].lower()
    try:
        with path.open('rb') as stream:
            metadata = get_metadata(stream, book_format)
    except Exception:
        metadata = None
    if metadata is None:
        metadata = Metadata()
    fallback_title = Path(document['name']).stem.strip() or 'Unknown'
    if not metadata.title or metadata.title.casefold() in {'unknown', 'untitled'}:
        metadata.title = fallback_title
    parsed_authors = [author for author in (metadata.authors or ())
                      if author and author.casefold() not in {'unknown', 'unknown author'}]
    cloud_authors = document.get('authors') or ()
    if not parsed_authors and cloud_authors:
        metadata.authors = list(cloud_authors)
    elif parsed_authors:
        metadata.authors = parsed_authors
    metadata.tags = list(dict.fromkeys([*(metadata.tags or ()), *(document.get('tags') or ())]))
    return metadata


def _cloud_metadata(document):
    metadata = Metadata(Path(document['name']).stem.strip() or 'Unknown',
                       list(document.get('authors') or ['Unknown']))
    metadata.tags = list(document.get('tags') or ())
    return metadata


def _identifiers_conflict(database, book_id, metadata):
    current = database.field_for('identifiers', book_id) or {}
    incoming = metadata.identifiers or {}
    return any(key in current and current[key] and value and current[key] != value
               for key, value in incoming.items())


def plan_cloud_imports(database, inventory, source_files, already_linked=(), reserved_book_ids=(),
                       expected_folder_id=None, skipped_cloud_ids=()):
    """Parse downloaded active books and classify them without library writes."""
    if inventory.get('schema_version') != 1 or inventory.get('unreadable_count') != 0 \
            or inventory.get('unknown_scope_count') != 0 \
            or (expected_folder_id and inventory.get('root_folder_id') != expected_folder_id):
        raise ValueError('Nur ein vollständiges Cloud-Inventar ist zulässig.')
    linked = set(already_linked)
    skipped = set(skipped_cloud_ids)
    active_unlinked = {row['cloud_id'] for row in inventory['documents']
                       if row.get('scope') == 'active' and row.get('format') in {'epub', 'pdf'}
                       and row.get('cloud_id') not in linked}
    if not skipped <= active_unlinked:
        raise ValueError('Übersprungene Cloud-IDs gehören nicht zu aktiven, offenen Büchern.')
    result = []
    claimed = set(reserved_book_ids)
    claimed_new_identities = set()
    for document in inventory['documents']:
        if (document.get('scope') != 'active' or document.get('format') not in {'epub', 'pdf'}
                or document.get('cloud_id') in linked):
            continue
        cloud_id = document['cloud_id']
        cloud_hash = document.get('original_body_sha256')
        if cloud_id in skipped:
            if not document.get('cloud_revision') or not cloud_hash:
                raise ValueError(f'Cloud-Inventar für übersprungenes Buch ist unvollständig: {document.get("name")}')
            result.append(CloudImportItem(
                cloud_id, document['cloud_revision'], cloud_hash, document['format'].upper(),
                None, _cloud_metadata(document), 'review', (),
                'Abruf übersprungen; Buch muss später manuell geprüft werden.',
            ))
            continue
        path = Path(source_files[cloud_id])
        if (not document.get('cloud_revision') or not cloud_hash
                or _digest(path) != cloud_hash):
            raise ValueError(f'Abgerufene Cloud-Datei ist unvollständig oder veraltet: {document.get("name")}')
        metadata = _read_metadata(document, path)
        book_format = document['format'].upper()
        if not metadata.title or not metadata.authors or any(
                author.casefold() in {'unknown', 'unknown author'} for author in metadata.authors):
            result.append(CloudImportItem(cloud_id, document['cloud_revision'], cloud_hash,
                                          book_format, path, metadata, 'review', (),
                                          'Buchmetadaten reichen für einen sicheren Import nicht aus.'))
            continue

        candidates = tuple(sorted(database.find_identical_books(metadata)))
        if len(candidates) > 1:
            outcome, reason = 'review', 'Mehrere Calibre-Bücher passen zu Titel und Autor.'
        elif not candidates:
            identity = (metadata.title.casefold().strip(),
                        tuple(sorted(author.casefold().strip() for author in metadata.authors)))
            if identity in claimed_new_identities:
                outcome, reason = 'review', 'Mehrere Cloud-Dokumente haben dieselben Buchmetadaten.'
            else:
                outcome, reason = 'import', 'Kein vorhandenes Calibre-Buch passt zu Titel und Autor.'
                claimed_new_identities.add(identity)
        else:
            book_id = candidates[0]
            formats = {fmt.lower() for fmt in database.formats(book_id)}
            if book_id in claimed:
                outcome, reason = 'review', 'Mehrere Cloud-Dokumente würden dasselbe Calibre-Buch belegen.'
            elif book_format.lower() in formats:
                try:
                    same_file = database.format_hash(book_id, book_format) == cloud_hash
                except (OSError, ValueError):
                    same_file = False
                if same_file:
                    outcome, reason = 'link', 'Calibre-Datei und Cloud-Datei sind identisch.'
                    claimed.add(book_id)
                else:
                    outcome, reason = 'review', 'Das vorhandene Calibre-Format ist verschieden und bleibt erhalten.'
            elif _identifiers_conflict(database, book_id, metadata):
                outcome, reason = 'review', 'Bibliografische Kennungen widersprechen sich.'
            else:
                outcome, reason = 'add_format', 'Eindeutiger Calibre-Treffer ohne dieses Format.'
                claimed.add(book_id)
        result.append(CloudImportItem(cloud_id, document['cloud_revision'], cloud_hash,
                                      book_format, path, metadata, outcome, candidates, reason))
    return tuple(result)


def apply_cloud_imports(database, plan):
    """Apply only planned imports and format additions; never replace a format."""
    actionable = [item for item in plan if item.outcome in {'import', 'add_format'}]
    # Revalidate every target and duplicate decision before the first write.
    for item in plan:
        if item.outcome == 'review':
            continue
        if item.path is None:
            raise ValueError(f'Quelldatei fehlt für den geplanten Import: {item.metadata.title}')
        if _digest(item.path) != item.cloud_sha256:
            raise ValueError(f'Quelldatei seit der Vorschau geändert: {item.metadata.title}')
        candidates = tuple(sorted(database.find_identical_books(item.metadata)))
        if item.outcome == 'link':
            if candidates != item.candidate_book_ids or len(candidates) != 1:
                raise ValueError(f'Calibre-Link seit der Vorschau geändert: {item.metadata.title}')
            if database.format_hash(candidates[0], item.book_format) != item.cloud_sha256:
                raise ValueError(f'Calibre-Datei seit der Vorschau geändert: {item.metadata.title}')
            continue
        if item.outcome == 'import' and candidates:
            raise ValueError(f'Calibre-Bestand seit der Vorschau geändert: {item.metadata.title}')
        if item.outcome == 'add_format':
            if candidates != item.candidate_book_ids or len(candidates) != 1:
                raise ValueError(f'Calibre-Zuordnung seit der Vorschau geändert: {item.metadata.title}')
            if item.book_format.lower() in {fmt.lower() for fmt in database.formats(candidates[0])}:
                raise ValueError(f'Zielformat ist inzwischen vorhanden: {item.metadata.title}')

    links = []
    imported = []
    added_formats = []
    for item in plan:
        if item.outcome == 'link':
            book_id = item.candidate_book_ids[0]
        elif item.outcome == 'import':
            ids, duplicates = database.add_books(
                [(item.metadata, {item.book_format: str(item.path)})],
                add_duplicates=False, apply_import_tags=False, run_hooks=False,
            )
            if duplicates or len(ids) != 1:
                raise ValueError(f'Dublettenstatus änderte sich beim Import: {item.metadata.title}')
            book_id = ids[0]
            imported.append(book_id)
        elif item.outcome == 'add_format':
            book_id = item.candidate_book_ids[0]
            if not database.add_format(book_id, item.book_format, str(item.path),
                                       replace=False, run_hooks=False):
                raise ValueError(f'Format konnte ohne Ersetzen nicht ergänzt werden: {item.metadata.title}')
            added_formats.append(book_id)
        else:
            continue

        if item.outcome in {'import', 'add_format'}:
            local_tags = list(database.field_for('tags', book_id) or ())
            merged = list(dict.fromkeys([*local_tags, *(item.metadata.tags or ())]))
            if merged != local_tags:
                database.set_field('tags', {book_id: merged})
            if database.format_hash(book_id, item.book_format) != item.cloud_sha256:
                raise ValueError(f'Calibre hat die Quelldatei beim Import verändert: {item.metadata.title}')
        links.append({'cloud_id': item.cloud_id, 'cloud_revision': item.cloud_revision,
                      'cloud_sha256': item.cloud_sha256, 'book_id': book_id,
                      'book_uuid': database.field_for('uuid', book_id),
                      'format': item.book_format.lower(), 'cloud_name': item.metadata.title,
                      'sha256': item.cloud_sha256})
    return {'links': links, 'imported_book_ids': imported, 'added_format_book_ids': added_formats,
            'review': [item for item in plan if item.outcome == 'review']}
