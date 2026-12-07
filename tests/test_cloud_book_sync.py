import unittest
import hashlib
import tempfile
from pathlib import Path

from remarkable_tools.core.cloud_book_sync import discover_exact_links, plan_book_reconciliation, plan_unlinked_cloud_books


def inventory(*documents):
    return {'schema_version': 1, 'root_folder_id': 'folder', 'unreadable_count': 0,
            'unknown_scope_count': 0, 'documents': list(documents)}


def document(cloud_id, kind='epub', scope='active'):
    return {'cloud_id': cloud_id, 'format': kind, 'scope': scope}


def mapping(*cloud_ids):
    return {'schema_version': 1, 'folder_id': 'folder',
            'links': [{'cloud_id': cloud_id} for cloud_id in cloud_ids]}


class CloudBookSyncTests(unittest.TestCase):
    def test_discovers_only_one_to_one_hash_matches_and_adds_display_metadata(self):
        class Database:
            library_id = 'library'
            files = {}
            def all_book_ids(self): return [1, 2]
            def has_id(self, book_id): return book_id in (1, 2)
            def formats(self, book_id): return ['EPUB']
            def format(self, book_id, book_format, as_path=False):
                if book_id not in self.files:
                    path = Path(tempfile.mkstemp()[1])
                    path.write_bytes(b'one' if book_id == 1 else b'two')
                    self.files[book_id] = path
                return str(self.files[book_id])
            def field_for(self, field, book_id):
                return {'uuid': f'uuid-{book_id}', 'title': f'Local {book_id}', 'authors': ['Writer']}[field]
        source = {'schema_version': 1, 'folder_id': 'folder', 'library_id': 'library', 'links': []}
        inv = inventory(
            dict(document('exact'), name='Cloud title', original_body_sha256=hashlib.sha256(b'one').hexdigest(), cloud_revision='r1'),
            dict(document('ambiguous-1'), name='Duplicate', original_body_sha256=hashlib.sha256(b'two').hexdigest(), cloud_revision='r2'),
            dict(document('ambiguous-2'), name='Duplicate', original_body_sha256=hashlib.sha256(b'two').hexdigest(), cloud_revision='r4'),
            dict(document('new'), name='New', original_body_sha256='c' * 64, cloud_revision='r3'),
        )
        database = Database()
        result, added = discover_exact_links(database, source, inv)
        self.assertEqual([link['cloud_id'] for link in added], ['exact'])
        self.assertEqual(result['links'][0]['calibre_title'], 'Local 1')
        self.assertEqual(result['links'][0]['cloud_revision'], 'r1')

    def test_reports_unlinked_active_books_and_ignores_non_books(self):
        result = plan_book_reconciliation(
            mapping('linked'),
            inventory(document('linked'), document('incoming', 'pdf'),
                      document('notebook', 'notebook'), document('trashed', scope='trash')),
            {'linked'},
        )
        self.assertEqual(result.active_cloud_ids, {'linked', 'incoming'})
        self.assertEqual(result.unlinked_cloud_ids, {'incoming'})
        self.assertFalse(result.is_complete)

    def test_requires_every_link_to_be_revalidated_before_complete(self):
        inv = inventory(document('one'), document('two', 'pdf'))
        result = plan_book_reconciliation(mapping('one', 'two'), inv, {'one'})
        self.assertEqual(result.stale_cloud_ids, {'two'})
        self.assertFalse(result.is_complete)
        complete = plan_book_reconciliation(mapping('one', 'two'), inv, {'one', 'two'})
        self.assertTrue(complete.is_complete)

    def test_rejects_duplicate_or_foreign_links(self):
        with self.assertRaisesRegex(ValueError, 'doppelte oder fremde'):
            plan_book_reconciliation(mapping('one', 'one'), inventory(document('one')))
        with self.assertRaisesRegex(ValueError, 'doppelte oder fremde'):
            plan_book_reconciliation(mapping('other'), inventory(document('one')))

    def test_requires_complete_inventory_for_same_folder(self):
        with self.assertRaisesRegex(ValueError, 'vollständige Inventare'):
            plan_book_reconciliation(mapping(), dict(inventory(document('one')), root_folder_id='other'))
        with self.assertRaisesRegex(ValueError, 'vollständige Inventare'):
            plan_book_reconciliation(mapping(), dict(inventory(), unreadable_count=1))

    def test_import_planner_links_exact_files_and_adds_only_missing_formats(self):
        inv = inventory(document('exact'), document('add-format', 'pdf'), document('new', 'epub'))
        inv['documents'][0]['original_body_sha256'] = 'a' * 64
        inv['documents'][1]['original_body_sha256'] = 'b' * 64
        inv['documents'][2]['original_body_sha256'] = 'c' * 64
        decisions = plan_unlinked_cloud_books(
            inv, set(), {('epub', 'a' * 64): [1]},
            {'add-format': [2]}, {1: {'epub'}, 2: {'epub'}},
        )
        self.assertEqual([(x.cloud_id, x.outcome) for x in decisions], [
            ('exact', 'link'), ('add-format', 'add_format'), ('new', 'import'),
        ])

    def test_import_planner_never_overwrites_or_silently_duplicates(self):
        inv = inventory(document('changed', 'pdf'), document('ambiguous'), document('already-linked'))
        decisions = plan_unlinked_cloud_books(
            inv, set(), {}, {'changed': [3], 'ambiguous': [4, 5], 'already-linked': [6]},
            {3: {'pdf'}, 6: {'epub'}}, reserved_book_formats={(6, 'epub')},
        )
        self.assertEqual([x.outcome for x in decisions], ['review', 'review', 'review'])


if __name__ == '__main__':
    unittest.main()
