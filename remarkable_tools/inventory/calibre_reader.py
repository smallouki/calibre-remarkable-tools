"""Executed by calibre-debug against a disposable metadata snapshot."""
import json
import sys

from calibre.library import db

FIELDS = (
    'uuid', 'title', 'authors', 'languages', 'identifiers', 'publisher',
    'pubdate', 'tags', 'comments', 'series', 'series_index', 'last_modified', 'path',
)


def main(snapshot, output, identity_only=False):
    database = db(snapshot).new_api
    try:
        ids = sorted(database.all_book_ids())
        with open(output, 'w', encoding='utf-8') as stream:
            print(json.dumps({'id': database.library_id, 'book_count': len(ids)}), file=stream)
            if identity_only:
                return
            for book_id in ids:
                try:
                    row = {field: database.field_for(field, book_id) for field in FIELDS}
                    row['formats'] = database.formats(book_id, verify_formats=False)
                    row['id'] = book_id
                except Exception as error:
                    row = {'id': book_id, 'error': str(error)}
                print(json.dumps(row, default=str), file=stream)
    finally:
        database.close()


if __name__ == '__main__':
    main(*sys.argv[1:])
