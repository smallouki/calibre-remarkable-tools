"""Folder choices from a reMarkable Cloud inventory."""
from uuid import UUID


def cloud_folders(report):
    """Return selectable folders with paths reconstructed from parent IDs."""
    folders = {row['cloud_id']: row for row in report['folders'] if row['scope'] == 'active'}
    choices = []
    for key, row in folders.items():
        folder_id = str(UUID(key))
        names = [row['name']]
        seen = {key}
        parent = row['parent_folder_id']
        while parent in folders and parent not in seen:
            seen.add(parent)
            names.append(folders[parent]['name'])
            parent = folders[parent]['parent_folder_id']
        prefix = '…/' if parent is not None else '/'
        choices.append((prefix + '/'.join(reversed(names)), folder_id))
    return sorted(choices, key=lambda pair: (pair[0].casefold(), pair[1]))
