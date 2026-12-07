"""Read and import Cloud books while preserving Calibre formats."""
from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Optional

from calibre.ebooks.metadata.book.base import Metadata
from calibre.ebooks.metadata.meta import get_metadata

from .core.format_hash import format_sha256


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


def plan_cloud_imports(database, inventory, source_files, already_linked=(), reserved_book_formats=(),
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
    claimed = {(book_id, book_format.lower()) for book_id, book_format in reserved_book_formats}
    claimed_new_identities = set()
    local_file_matches = {}
    for book_id in database.all_book_ids():
        for existing_format in database.formats(book_id) or ():
            existing_format = str(existing_format).lower()
            if existing_format not in {'epub', 'pdf'}:
                continue
            try:
                digest = format_sha256(database, book_id, existing_format)
            except (OSError, ValueError, KeyError):
                continue
            if digest:
                local_file_matches.setdefault((existing_format, str(digest)), set()).add(book_id)
    for document in inventory['documents']:
        if (document.get('scope') != 'active' or document.get('format') not in {'epub', 'pdf'}
                or document.get('cloud_id') in linked):
            continue
        cloud_id = document['cloud_id']
        cloud_hash = document.get('original_body_sha256')
        if cloud_id in skipped:
            if not document.get('cloud_revision'):
                raise ValueError(f'Cloud-Inventar für übersprungenes Buch ist unvollständig: {document.get("name")}')
            metadata = _cloud_metadata(document)
            candidates = tuple(sorted(database.find_identical_books(metadata)))
            result.append(CloudImportItem(
                cloud_id, document['cloud_revision'], cloud_hash or '', document['format'].upper(),
                None, metadata, 'review', candidates,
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

        exact_matches = tuple(sorted(local_file_matches.get((book_format.lower(), cloud_hash), ())))
        if exact_matches:
            available = tuple(book_id for book_id in exact_matches
                              if (book_id, book_format.lower()) not in claimed)
            if len(available) == 1 and len(exact_matches) == 1:
                book_id = available[0]
                claimed.add((book_id, book_format.lower()))
                result.append(CloudImportItem(
                    cloud_id, document['cloud_revision'], cloud_hash, book_format,
                    path, metadata, 'link', (book_id,),
                    'Die Calibre-Datei ist bytegleich mit der geladenen Cloud-Revision.',
                ))
                continue
            result.append(CloudImportItem(
                cloud_id, document['cloud_revision'], cloud_hash, book_format,
                path, metadata, 'review', exact_matches,
                'Mehrere identische Calibre-Dateien oder eine bereits belegte Format-Zuordnung.',
            ))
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
            target = (book_id, book_format.lower())
            formats = {fmt.lower() for fmt in database.formats(book_id)}
            if target in claimed:
                outcome, reason = 'review', 'Mehrere Cloud-Dokumente würden dasselbe Calibre-Format belegen.'
            elif book_format.lower() in formats:
                try:
                    same_file = format_sha256(database, book_id, book_format) == cloud_hash
                except (OSError, ValueError):
                    same_file = False
                if same_file:
                    outcome, reason = 'link', 'Calibre-Datei und Cloud-Datei sind identisch.'
                    claimed.add(target)
                else:
                    outcome, reason = 'review', 'Das vorhandene Calibre-Format ist verschieden und bleibt erhalten.'
            elif _identifiers_conflict(database, book_id, metadata):
                outcome, reason = 'review', 'Bibliografische Kennungen widersprechen sich.'
            else:
                outcome, reason = 'add_format', 'Eindeutiger Calibre-Treffer ohne dieses Format.'
                claimed.add(target)
        result.append(CloudImportItem(cloud_id, document['cloud_revision'], cloud_hash,
                                      book_format, path, metadata, outcome, candidates, reason))
    return tuple(result)


def apply_cloud_imports(database, plan):
    """Apply only planned imports and format additions; never replace a format."""
    # Revalidate every target and duplicate decision before the first write.
    for item in plan:
        if item.outcome == 'review':
            continue
        if item.outcome == 'manual_link':
            if (len(item.candidate_book_ids) != 1 or not database.has_id(item.candidate_book_ids[0])
                    or not item.cloud_revision or not item.cloud_sha256):
                raise ValueError(f'Manuelle Zuordnung ist nicht mehr gültig: {item.metadata.title}')
            continue
        if item.path is None:
            raise ValueError(f'Quelldatei fehlt für den geplanten Import: {item.metadata.title}')
        if _digest(item.path) != item.cloud_sha256:
            raise ValueError(f'Quelldatei seit der Vorschau geändert: {item.metadata.title}')
        candidates = tuple(sorted(database.find_identical_books(item.metadata)))
        if item.outcome == 'link':
            if (len(item.candidate_book_ids) != 1
                    or not database.has_id(item.candidate_book_ids[0])):
                raise ValueError(f'Calibre-Link seit der Vorschau geändert: {item.metadata.title}')
            if format_sha256(database, item.candidate_book_ids[0], item.book_format) != item.cloud_sha256:
                raise ValueError(f'Calibre-Datei seit der Vorschau geändert: {item.metadata.title}')
            continue
        if item.outcome == 'import':
            if candidates != item.candidate_book_ids or candidates:
                raise ValueError(f'Calibre-Bestand seit der Vorschau geändert: {item.metadata.title}')
        if item.outcome == 'manual_add_format':
            if (len(item.candidate_book_ids) != 1
                    or not database.has_id(item.candidate_book_ids[0])
                    or item.book_format.lower() in {
                        fmt.lower() for fmt in database.formats(item.candidate_book_ids[0])
                    }):
                raise ValueError(f'Manuelle Format-Zuordnung ist nicht mehr gültig: {item.metadata.title}')
        if item.outcome == 'add_format':
            if candidates != item.candidate_book_ids or len(candidates) != 1:
                raise ValueError(f'Calibre-Zuordnung seit der Vorschau geändert: {item.metadata.title}')
            if item.book_format.lower() in {fmt.lower() for fmt in database.formats(candidates[0])}:
                raise ValueError(f'Zielformat ist inzwischen vorhanden: {item.metadata.title}')

    links = []
    imported = []
    added_formats = []
    for item in plan:
        if item.outcome in {'link', 'manual_link'}:
            book_id = item.candidate_book_ids[0]
        elif item.outcome in {'import', 'manual_import'}:
            ids, duplicates = database.add_books(
                [(item.metadata, {item.book_format: str(item.path)})],
                add_duplicates=item.outcome == 'manual_import',
                apply_import_tags=False, run_hooks=False,
            )
            if duplicates or len(ids) != 1:
                raise ValueError(f'Dublettenstatus änderte sich beim Import: {item.metadata.title}')
            book_id = ids[0]
            imported.append(book_id)
        elif item.outcome in {'add_format', 'manual_add_format'}:
            book_id = item.candidate_book_ids[0]
            if not database.add_format(book_id, item.book_format, str(item.path),
                                       replace=False, run_hooks=False):
                raise ValueError(f'Format konnte ohne Ersetzen nicht ergänzt werden: {item.metadata.title}')
            added_formats.append(book_id)
        else:
            continue

        if item.outcome in {'import', 'manual_import', 'add_format', 'manual_add_format'}:
            local_tags = list(database.field_for('tags', book_id) or ())
            merged = list(dict.fromkeys([*local_tags, *(item.metadata.tags or ())]))
            if merged != local_tags:
                database.set_field('tags', {book_id: merged})
            if format_sha256(database, book_id, item.book_format) != item.cloud_sha256:
                raise ValueError(f'Calibre hat die Quelldatei beim Import verändert: {item.metadata.title}')
        links.append({'cloud_id': item.cloud_id, 'cloud_revision': item.cloud_revision,
                      'cloud_sha256': item.cloud_sha256, 'book_id': book_id,
                      'book_uuid': database.field_for('uuid', book_id),
                      'format': item.book_format.lower(), 'cloud_name': item.metadata.title,
                      'sha256': item.cloud_sha256})
    return {'links': links, 'imported_book_ids': imported, 'added_format_book_ids': added_formats,
            'review': [item for item in plan if item.outcome == 'review']}
