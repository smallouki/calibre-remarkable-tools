"""Plan additive tag reconciliation for an explicitly paired Cloud document."""
from dataclasses import dataclass


@dataclass(frozen=True)
class BookLink:
    library_id: str
    book_id: int
    book_uuid: str
    folder_id: str
    cloud_id: str


@dataclass(frozen=True)
class TagSyncPlan:
    link: BookLink
    cloud_revision: str
    calibre_before: tuple[str, ...]
    cloud_before: tuple[str, ...]
    to_calibre: tuple[str, ...]
    to_cloud: tuple[str, ...]
    removed_in_calibre: tuple[str, ...]
    removed_in_cloud: tuple[str, ...]
    unsupported_in_calibre: tuple[str, ...]
    unsupported_in_cloud: tuple[str, ...]


def scoped_document(inventory, link):
    if (inventory.get('schema_version') != 1
            or inventory.get('root_folder_id') != link.folder_id):
        raise ValueError('Cloud-Inventar passt nicht zum konfigurierten Ordner')
    matches = [row for row in inventory['documents'] if row['cloud_id'] == link.cloud_id]
    if len(matches) != 1:
        raise ValueError('Zugeordnetes Cloud-Dokument fehlt oder ist mehrdeutig')
    document = matches[0]
    if (document['scope'] != 'active' or document['format'] not in {'epub', 'pdf'}
            or not document.get('cloud_revision')):
        raise ValueError('Zugeordnetes Cloud-Dokument ist kein aktives Buch mit Revision')
    return document


def tag_names(tags):
    names = {}
    for value in tags:
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            raise ValueError('Ungültiger Tag im Abgleich')
        names.setdefault(value.casefold(), value)
    return names


def plan_tags(link, calibre_tags, inventory, confirmed_tags):
    """Compare both sides against the last verified common tags.

    Removal is reported for review. A tag removed from either side is never
    reintroduced automatically. Existing spelling on the destination wins.
    """
    document = scoped_document(inventory, link)
    local = tag_names(calibre_tags)
    remote = tag_names(document['tags'])
    baseline = tag_names(confirmed_tags)
    cloud_additions = [tag for key, tag in local.items() if key not in remote and key not in baseline]
    calibre_additions = [tag for key, tag in remote.items() if key not in local and key not in baseline]
    unsupported_cloud = {tag for tag in cloud_additions if len(tag) > 20 or not tag.isprintable()}
    return TagSyncPlan(
        link=link, cloud_revision=document['cloud_revision'],
        calibre_before=tuple(calibre_tags), cloud_before=tuple(document['tags']),
        to_calibre=tuple(tag for tag in calibre_additions if ',' not in tag),
        to_cloud=tuple(tag for tag in cloud_additions if tag not in unsupported_cloud),
        removed_in_calibre=tuple(tag for key, tag in baseline.items() if key not in local),
        removed_in_cloud=tuple(tag for key, tag in baseline.items() if key not in remote),
        unsupported_in_calibre=tuple(tag for tag in calibre_additions if ',' in tag),
        unsupported_in_cloud=tuple(tag for tag in cloud_additions if tag in unsupported_cloud),
    )
