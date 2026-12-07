"""Revalidate a reviewed tag plan and confirm the resulting common state."""

def check_calibre_spelling(database, rows):
    names = {tag.casefold(): tag for tag in database.all_field_names('tags')}
    for row in rows:
        for tag in row['plan'].to_calibre:
            if names.setdefault(tag.casefold(), tag) != tag:
                raise ValueError(f'Calibre-Tag-Schreibweise seit der Vorschau geändert: {tag}')


def checked_local_tags(database, row):
    plan = row['plan']
    link = plan.link
    if (str(database.library_id) != link.library_id or not database.has_id(link.book_id)
            or database.field_for('uuid', link.book_id) != link.book_uuid
            or database.format_hash(link.book_id, row['format'].upper()) != row['sha256']):
        raise ValueError(f'Calibre-Buch oder Datei geändert: {row["title"]}')
    return set(database.field_for('tags', link.book_id) or ())


def cloud_batch(database, rows):
    check_calibre_spelling(database, rows)
    documents = []
    folder = None
    for row in rows:
        plan = row['plan']
        if checked_local_tags(database, row) != set(plan.calibre_before):
            raise ValueError(f'Calibre-Tags seit der Vorschau geändert: {row["title"]}')
        if folder is not None and folder != plan.link.folder_id:
            raise ValueError('Tag-Plan enthält mehrere Cloud-Ordner.')
        folder = plan.link.folder_id
        documents.append({'cloud_id': plan.link.cloud_id, 'cloud_revision': plan.cloud_revision,
                          'before': list(plan.cloud_before), 'add': list(plan.to_cloud)})
    if not documents:
        raise ValueError('Keine überprüfbaren Buchzuordnungen.')
    return {'schema_version': 1, 'folder_id': folder, 'documents': documents}


def complete_tag_batch(database, rows, receipt, previous):
    expected_ids = {row['plan'].link.cloud_id for row in rows}
    receipts = {doc['cloud_id']: doc for doc in receipt['documents']}
    if (not rows or receipt.get('folder_id') != rows[0]['plan'].link.folder_id
            or len(receipt['documents']) != len(receipts) or set(receipts) != expected_ids):
        raise ValueError('Die Cloud-Bestätigung gehört nicht zum vollständigen Tag-Plan.')
    check_calibre_spelling(database, rows)
    changes = {}
    verified = {}
    for row in rows:
        plan = row['plan']
        link = plan.link
        remote = set(receipts[link.cloud_id]['tags'])
        if remote != set(plan.cloud_before) | set(plan.to_cloud):
            raise ValueError(f'Cloud-Tag-Bestätigung weicht ab: {row["title"]}')
        local = checked_local_tags(database, row)
        before = set(plan.calibre_before)
        after = before | set(plan.to_calibre)
        if local != before and local != after:
            raise ValueError(f'Calibre-Tags seit der Vorschau geändert: {row["title"]}')
        if local != after:
            changes[link.book_id] = [*plan.calibre_before, *plan.to_calibre]
        local_names = {tag.casefold(): tag for tag in after}
        remote_keys = {tag.casefold() for tag in remote}
        common = {key: name for key, name in local_names.items() if key in remote_keys}
        # Keep a one-sided deletion pending until resolved by the user.
        for tag in row['baseline']:
            key = tag.casefold()
            if key in local_names or key in remote_keys:
                common.setdefault(key, tag)
        verified[link.cloud_id] = {
            'book_uuid': link.book_uuid, 'tags': sorted(common.values(), key=str.casefold),
        }

    if changes:
        database.set_field('tags', changes)
    for row in rows:
        plan = row['plan']
        if checked_local_tags(database, row) != set(plan.calibre_before) | set(plan.to_calibre):
            raise ValueError(f'Calibre-Nachprüfung fehlgeschlagen: {row["title"]}')
    return previous | verified, sorted(changes)
