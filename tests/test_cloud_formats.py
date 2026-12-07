import unittest

from remarkable_tools.core.cloud_formats import plan_cloud_formats


FOLDER = 'folder'
LIBRARY = 'library'


def inventory(*documents, **changes):
    value = {
        'schema_version': 1, 'root_folder_id': FOLDER,
        'unreadable_count': 0, 'unknown_scope_count': 0,
        'documents': list(documents),
    }
    value.update(changes)
    return value


def document(cloud_id, book_format, scope='active'):
    return {'cloud_id': cloud_id, 'format': book_format, 'scope': scope}


def link(cloud_id, book_id=1, book_format='epub', book_uuid='book-uuid'):
    return {'cloud_id': cloud_id, 'book_id': book_id, 'book_uuid': book_uuid,
            'format': book_format}


def mapping(*links):
    return {'schema_version': 1, 'folder_id': FOLDER, 'library_id': LIBRARY,
            'links': list(links)}


class CloudFormatPlanTests(unittest.TestCase):
    def test_combines_active_formats_and_deduplicates_duplicate_cloud_files(self):
        result = plan_cloud_formats(
            LIBRARY, FOLDER,
            inventory(document('epub-a', 'epub'), document('epub-b', 'epub'),
                      document('pdf', 'pdf'), document('trashed', 'pdf', 'trash')),
            mapping(link('epub-a'), link('epub-b'), link('pdf', book_format='pdf'),
                    link('trashed', book_format='pdf')),
            None,
            lambda book_id, book_uuid: book_id == 1 and book_uuid == 'book-uuid',
        )
        self.assertEqual(result, {1: 'EPUB, PDF'})

    def test_device_aliases_overlay_canonical_links_without_changing_other_books(self):
        aliases = mapping(link('stale-cloud-id', book_id=2, book_format='pdf', book_uuid='uuid-2'))
        result = plan_cloud_formats(
            LIBRARY, FOLDER,
            inventory(document('stale-cloud-id', 'pdf')),
            mapping(link('stale-cloud-id', book_id=1)), aliases,
            lambda book_id, book_uuid: (book_id, book_uuid) == (2, 'uuid-2'),
        )
        self.assertEqual(result, {2: 'PDF'})

    def test_ignores_format_mismatches_and_invalid_library_uuids(self):
        result = plan_cloud_formats(
            LIBRARY, FOLDER,
            inventory(document('wrong-format', 'pdf'), document('wrong-book', 'epub')),
            mapping(link('wrong-format', book_format='epub'),
                    link('wrong-book', book_id=9, book_uuid='stale-uuid')),
            None,
            lambda book_id, book_uuid: book_id == 1 and book_uuid == 'book-uuid',
        )
        self.assertEqual(result, {})

    def test_rejects_foreign_or_incomplete_inventory_and_mapping(self):
        valid = inventory(document('epub', 'epub'))
        with self.assertRaisesRegex(ValueError, 'Cloud-Inventar'):
            plan_cloud_formats(LIBRARY, FOLDER, dict(valid, unreadable_count=1), mapping(), None,
                               lambda *_: True)
        with self.assertRaisesRegex(ValueError, 'anderen Ordner'):
            plan_cloud_formats(LIBRARY, FOLDER, dict(valid, root_folder_id='other'), mapping(), None,
                               lambda *_: True)
        with self.assertRaisesRegex(ValueError, 'Buchzuordnung'):
            plan_cloud_formats(LIBRARY, FOLDER, valid,
                               dict(mapping(), library_id='other'), None, lambda *_: True)


if __name__ == '__main__':
    unittest.main()
