"""Build the first review of tags for file-verified Calibre/Cloud links."""
from dataclasses import replace

from .tag_sync import BookLink, plan_tags
from .format_hash import format_sha256


def initial_tag_preview(database, mapping, inventory, baseline=None, require_body_hash=True):
    if (mapping.get('schema_version') != 1 or inventory.get('schema_version') != 1
            or not mapping.get('folder_id') or mapping['folder_id'] != inventory.get('root_folder_id')
            or mapping.get('library_id') != str(database.library_id)
            or inventory.get('unreadable_count') != 0 or inventory.get('unknown_scope_count') != 0
            or (require_body_hash and 'body_hash_unavailable_count' not in inventory)):
        raise ValueError('Zuordnungsbericht, Bibliothek und Cloud-Ordner passen nicht zusammen.')
    documents = {}
    for doc in inventory['documents']:
        if doc['cloud_id'] in documents:
            raise ValueError('Cloud-Inventar enthält doppelte Dokument-IDs.')
        documents[doc['cloud_id']] = doc
    seen_cloud = set()
    seen_local = set()
    calibre_spelling = {tag.casefold(): tag for tag in database.all_field_names('tags')}
    rows = []
    for confirmed in mapping['links']:
        link = BookLink(mapping['library_id'], confirmed['book_id'], confirmed['book_uuid'],
                        mapping['folder_id'], confirmed['cloud_id'])
        local_key = (link.book_id, confirmed['format'].lower())
        if link.cloud_id in seen_cloud or local_key in seen_local:
            raise ValueError('Zuordnungsbericht enthält doppelte Verknüpfungen.')
        seen_cloud.add(link.cloud_id)
        seen_local.add(local_key)
        row = {'title': confirmed['cloud_name'], 'plan': None, 'issue': None,
               'format': confirmed['format'], 'sha256': confirmed.get('sha256')}
        rows.append(row)
        doc = documents.get(link.cloud_id)
        if not doc or doc['scope'] != 'active':
            row['issue'] = 'Cloud-Dokument fehlt im gewählten Ordner.'
        elif (doc['format'] != confirmed['format'] or not confirmed.get('sha256')
              or (require_body_hash and doc.get('original_body_sha256') != confirmed['sha256'])):
            row['issue'] = 'Cloud-Originaldatei hat sich geändert oder fehlt.'
        elif not database.has_id(link.book_id) or database.field_for('uuid', link.book_id) != link.book_uuid:
            row['issue'] = 'Calibre-Buch fehlt oder hat eine andere UUID.'
        else:
            row['title'] = database.field_for('title', link.book_id)
            try:
                local_hash = format_sha256(database, link.book_id, confirmed['format'])
            except (OSError, ValueError):
                local_hash = None
            if local_hash != confirmed['sha256']:
                row['issue'] = 'Calibre-Originaldatei hat sich geändert oder fehlt.'
            else:
                local_tags = database.field_for('tags', link.book_id) or ()
                saved = (baseline or {}).get(link.cloud_id)
                previous = saved['tags'] if saved and saved['book_uuid'] == link.book_uuid else ()
                row['baseline'] = previous
                plan = plan_tags(link, local_tags, inventory, confirmed_tags=previous)
                additions = tuple(calibre_spelling.setdefault(tag.casefold(), tag) for tag in plan.to_calibre)
                row['plan'] = replace(plan, to_calibre=additions)
    return rows
