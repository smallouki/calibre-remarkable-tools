"""Build verified file-based Calibre links for one scoped Cloud inventory."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import unicodedata

from .classification import private_open

BOOK_FORMATS = frozenset({'epub', 'pdf'})
SHA256 = re.compile(r'[0-9a-f]{64}')


def title_key(title):
    return ' '.join(unicodedata.normalize('NFKC', title).casefold().split())


def make_mapping(catalog, inventory, folder_id):
    libraries = catalog.get('libraries', [])
    if (catalog.get('schema_version') != 1 or len(libraries) != 1
            or 'error' in libraries[0] or not libraries[0].get('id')):
        raise ValueError('Ein einzelner vollständiger Calibre-Bibliothekskatalog ist erforderlich')
    if (inventory.get('schema_version') != 1 or inventory.get('root_folder_id') != folder_id
            or not folder_id or inventory.get('unreadable_count') != 0
            or inventory.get('unknown_scope_count') != 0 or 'body_hash_unavailable_count' not in inventory):
        raise ValueError('Ein vollständiges Cloud-Inventar mit Originaldatei-Hashes für diesen Ordner ist erforderlich')

    library_id = libraries[0]['id']
    local_titles = defaultdict(list)
    local_assets = defaultdict(list)
    local_format_errors = 0
    book_ids = set()
    for book in catalog['books']:
        if book['library_id'] != library_id or book['id'] in book_ids:
            raise ValueError('Buch-ID im Calibre-Katalog ist mehrdeutig oder gehört zu einer anderen Bibliothek')
        book_ids.add(book['id'])
        if 'error' in book:
            raise ValueError(f'Calibre-Buch {book["id"]} konnte nicht gelesen werden')
        if not book.get('uuid'):
            raise ValueError(f'Calibre-Buch {book["id"]} hat keine UUID')
        local_titles[title_key(book['title'])].append(book['id'])
        for fmt in book['formats']:
            if fmt['format'] not in BOOK_FORMATS:
                continue
            if 'error' in fmt:
                local_format_errors += 1
                continue
            if not SHA256.fullmatch(fmt.get('sha256') or ''):
                raise ValueError('Calibre-Katalog enthält EPUB/PDF-Dateien ohne Hash')
            local_assets[fmt['format'], fmt['sha256']].append(book)

    cloud_books = [row for row in inventory['documents']
                   if row['scope'] == 'active' and row['format'] in BOOK_FORMATS]
    cloud_ids = set()
    counts = Counter()
    for row in cloud_books:
        if not row.get('cloud_id') or row['cloud_id'] in cloud_ids or not row.get('cloud_revision'):
            raise ValueError('Cloud-Dokument-ID oder Revision fehlt oder ist mehrdeutig')
        cloud_ids.add(row['cloud_id'])
        digest = row.get('original_body_sha256')
        if digest is not None and not SHA256.fullmatch(digest):
            raise ValueError('Ungültiger Cloud-Originaldatei-Hash')
        counts[row['format'], digest] += 1

    candidates = []
    unresolved = []
    for row in cloud_books:
        key = (row['format'], row.get('original_body_sha256'))
        books = local_assets.get(key, [])
        base = {'cloud_id': row['cloud_id'], 'cloud_revision': row['cloud_revision'],
                'format': row['format'], 'cloud_name': row['name']}
        if len(books) == 1 and counts[key] == 1:
            candidates.append(dict(base, book_id=books[0]['id'], book_uuid=books[0]['uuid'],
                                   sha256=key[1]))
        else:
            reason = ('ambiguous_file' if books else
                      'missing_cloud_hash' if key[1] is None else 'no_equal_file')
            unresolved.append(dict(base, reason=reason, exact_file_book_ids=[book['id'] for book in books],
                                   title_candidate_ids=local_titles[title_key(row['name'])]))

    links = []
    per_book = Counter(row['book_id'] for row in candidates)
    for row in candidates:
        if per_book[row['book_id']] == 1:
            links.append(row)
        else:
            unresolved.append(dict(row, reason='multiple_cloud_documents_for_book'))
    return {'schema_version': 1, 'folder_id': folder_id, 'library_id': library_id,
            'links': links, 'unresolved': unresolved, 'local_format_errors': local_format_errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', type=Path, required=True)
    parser.add_argument('--cloud-inventory', type=Path, required=True)
    parser.add_argument('--folder-id', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        catalog = json.loads(args.catalog.read_text(encoding='utf-8'))
        cloud = json.loads(args.cloud_inventory.read_text(encoding='utf-8'))
        mapping = make_mapping(catalog, cloud, args.folder_id)
        with TemporaryDirectory(prefix='.cloud-mapping-', dir=args.output.parent) as name:
            staged = Path(name) / 'mapping.json'
            with open(staged, 'x', encoding='utf-8', opener=private_open) as stream:
                json.dump(mapping, stream, ensure_ascii=False, indent=2)
                stream.write('\n')
            args.output.hardlink_to(staged)
    except (OSError, KeyError, TypeError, ValueError) as error:
        print(f'Cloud-Zuordnung fehlgeschlagen: {error}', file=sys.stderr)
        return 2
    print(f'{len(mapping["links"])} eindeutige Dateizuordnungen, {len(mapping["unresolved"])} offen')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
