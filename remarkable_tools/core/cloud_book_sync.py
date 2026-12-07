"""Plan the Cloud-to-Calibre book reconciliation for one selected folder."""
from dataclasses import dataclass
from .format_hash import format_sha256


@dataclass(frozen=True)
class BookReconciliation:
    active_cloud_ids: frozenset[str]
    linked_cloud_ids: frozenset[str]
    unlinked_cloud_ids: frozenset[str]
    stale_cloud_ids: frozenset[str]

    @property
    def is_complete(self):
        return not self.unlinked_cloud_ids and not self.stale_cloud_ids


@dataclass(frozen=True)
class CloudBookDecision:
    cloud_id: str
    outcome: str
    candidate_book_ids: tuple[int, ...]
    reason: str


def discover_exact_links(database, mapping, inventory):
    """Add unique same-format SHA-256 links, allowing one Cloud document per local format."""
    links = list(mapping.get('links', ()))
    used_cloud = {row['cloud_id'] for row in links}
    used_book_formats = {(row['book_id'], row['format'].lower()) for row in links}
    local = {}
    for book_id in database.all_book_ids():
        for book_format in database.formats(book_id):
            fmt = str(book_format).lower()
            if fmt not in {'epub', 'pdf'}:
                continue
            try:
                digest = format_sha256(database, book_id, fmt)
            except (OSError, ValueError):
                continue
            local.setdefault((fmt, digest), []).append(book_id)
    cloud = {}
    for row in inventory.get('documents', ()):
        if (row.get('scope') == 'active' and row.get('format') in {'epub', 'pdf'}
                and row.get('cloud_id') not in used_cloud and row.get('original_body_sha256')):
            cloud.setdefault((row['format'], row['original_body_sha256']), []).append(row)
    additions = []
    for key, docs in cloud.items():
        books = sorted(book_id for book_id in set(local.get(key, ()))
                       if (book_id, key[0]) not in used_book_formats)
        if len(docs) != 1 or len(books) != 1:
            continue
        row, = docs
        (book_id,) = books
        if (book_id, key[0]) in used_book_formats:
            continue
        title = database.field_for('title', book_id)
        authors = list(database.field_for('authors', book_id) or ())
        link = {
            'cloud_id': row['cloud_id'], 'cloud_revision': row.get('cloud_revision'),
            'cloud_name': row['name'], 'format': row['format'],
            'sha256': row['original_body_sha256'], 'book_id': book_id,
            'book_uuid': database.field_for('uuid', book_id),
            'calibre_title': title, 'calibre_authors': authors,
        }
        links.append(link)
        additions.append(link)
        used_book_formats.add((book_id, key[0]))
    enriched = dict(mapping)
    enriched['links'] = links
    current = {row.get('cloud_id'): row for row in inventory.get('documents', ())}
    # Keep legacy links usable while adding local display metadata for the driver.
    for link in enriched['links']:
        document = current.get(link.get('cloud_id'))
        if (document and document.get('scope') == 'active' and document.get('format') == link.get('format')
                and document.get('original_body_sha256') == link.get('sha256')):
            link.setdefault('cloud_revision', document.get('cloud_revision'))
        if database.has_id(link['book_id']):
            link.setdefault('calibre_title', database.field_for('title', link['book_id']))
            link.setdefault('calibre_authors', list(database.field_for('authors', link['book_id']) or ()))
    return enriched, tuple(additions)


def plan_unlinked_cloud_books(inventory, already_linked, local_file_matches, metadata_matches,
                              local_formats, reserved_book_formats=()):
    """Classify unmatched Cloud books without writing to Calibre or Cloud.

    ``local_file_matches`` maps ``(format, sha256)`` to Calibre book IDs.
    ``metadata_matches`` maps Cloud IDs to Calibre IDs returned by Calibre's
    own duplicate detection for the embedded source metadata. ``local_formats``
    maps Calibre IDs to their existing format names.
    """
    linked = set(already_linked)
    claimed_book_formats = {(book_id, fmt.lower()) for book_id, fmt in reserved_book_formats}
    decisions = []
    rows = [row for row in inventory.get('documents', ())
            if row.get('scope') == 'active' and row.get('format') in {'epub', 'pdf'}
            and row.get('cloud_id') not in linked]
    for row in rows:
        cloud_id = row['cloud_id']
        file_key = (row['format'], row.get('original_body_sha256'))
        exact = tuple(sorted(set(local_file_matches.get(file_key, ())))) if file_key[1] else ()
        candidates = exact or tuple(sorted(set(metadata_matches.get(cloud_id, ()))))
        if len(candidates) > 1:
            decisions.append(CloudBookDecision(cloud_id, 'review', candidates, 'Mehrere Calibre-Kandidaten.'))
            continue
        if not candidates:
            decisions.append(CloudBookDecision(cloud_id, 'import', (), 'Kein Calibre-Kandidat erkannt.'))
            continue

        book_id = candidates[0]
        target = (book_id, row['format'].lower())
        if target in claimed_book_formats:
            decisions.append(CloudBookDecision(cloud_id, 'review', candidates,
                                               'Calibre-Buch wäre mehreren Cloud-Dokumenten zugeordnet.'))
            continue
        claimed_book_formats.add(target)
        if exact:
            decisions.append(CloudBookDecision(cloud_id, 'link', candidates, 'Datei-Hash stimmt exakt.'))
            continue

        existing_formats = {str(fmt).lower() for fmt in local_formats.get(book_id, ())}
        if row['format'] in existing_formats:
            decisions.append(CloudBookDecision(
                cloud_id, 'review', candidates,
                'Gleicher Titel, aber das Calibre-Format enthält andere Daten; nichts wird ersetzt.',
            ))
        else:
            decisions.append(CloudBookDecision(
                cloud_id, 'add_format', candidates,
                'Eindeutiger Calibre-Treffer; das fehlende Format kann ohne Ersetzen ergänzt werden.',
            ))
    return tuple(decisions)


def plan_book_reconciliation(mapping, inventory, verified_cloud_ids=()):
    """Report linked, missing, and stale active EPUB/PDF documents.

    A mapping entry only counts as linked when the current Cloud revision,
    local Calibre identity, and source-file hash have all been revalidated by
    the caller. The function itself never changes either library.
    """
    folder_id = mapping.get('folder_id')
    if (mapping.get('schema_version') != 1 or not folder_id
            or inventory.get('schema_version') != 1
            or inventory.get('root_folder_id') != folder_id
            or inventory.get('unreadable_count') != 0
            or inventory.get('unknown_scope_count') != 0):
        raise ValueError('Buchabgleich benötigt vollständige Inventare desselben Cloud-Ordners.')

    active = set()
    for row in inventory.get('documents', ()):
        if row.get('scope') == 'active' and row.get('format') in {'epub', 'pdf'}:
            cloud_id = row.get('cloud_id')
            if not isinstance(cloud_id, str) or not cloud_id or cloud_id in active:
                raise ValueError('Cloud-Inventar enthält fehlende oder doppelte Buch-IDs.')
            active.add(cloud_id)

    links = mapping.get('links')
    if not isinstance(links, list):
        raise ValueError('Zuordnungsbericht enthält keine gültige Linkliste.')
    linked = set()
    for link in links:
        cloud_id = link.get('cloud_id')
        if not isinstance(cloud_id, str) or not cloud_id or cloud_id in linked or cloud_id not in active:
            raise ValueError('Zuordnungsbericht enthält doppelte oder fremde Cloud-Buch-IDs.')
        linked.add(cloud_id)

    verified = set(verified_cloud_ids)
    if not verified <= linked:
        raise ValueError('Bestätigte Cloud-Buch-IDs gehören nicht zum Zuordnungsbericht.')
    return BookReconciliation(
        active_cloud_ids=frozenset(active),
        linked_cloud_ids=frozenset(linked),
        unlinked_cloud_ids=frozenset(active - linked),
        stale_cloud_ids=frozenset(linked - verified),
    )
