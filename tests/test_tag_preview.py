import unittest

from remarkable_tools.core.tag_preview import initial_tag_preview
from remarkable_tools.core.tag_apply import cloud_batch, complete_tag_batch


HASH = 'a' * 64
LINK = {'book_id': 1, 'book_uuid': 'local', 'cloud_id': 'cloud', 'cloud_name': 'Cloud title',
        'cloud_revision': 'old', 'format': 'epub', 'sha256': HASH}


class Library:
    library_id = 'library'

    def __init__(self, digest=HASH):
        self.digest = digest
        self.tags = ['Both', 'Local']

    def all_field_names(self, field):
        assert field == 'tags'
        return {*self.tags, 'Existing spelling'}

    def has_id(self, book_id):
        return book_id == 1

    def field_for(self, field, book_id):
        assert book_id == 1
        return {'uuid': 'local', 'title': 'Local title', 'tags': self.tags}[field]

    def format_hash(self, book_id, book_format):
        assert (book_id, book_format) == (1, 'EPUB')
        return self.digest

    def set_field(self, field, changes):
        assert field == 'tags'
        self.tags = changes[1]


def mapping(*links):
    return {'schema_version': 1, 'folder_id': 'folder', 'library_id': 'library', 'links': list(links)}


def cloud(**changes):
    document = {'cloud_id': 'cloud', 'original_body_sha256': HASH,
                'cloud_revision': 'current', 'format': 'epub', 'scope': 'active', 'tags': ['Both', 'Remote']}
    document.update(changes)
    return {'schema_version': 1, 'root_folder_id': 'folder', 'unreadable_count': 0,
            'unknown_scope_count': 0, 'body_hash_unavailable_count': 0, 'documents': [document]}


class TagPreviewTests(unittest.TestCase):
    def test_plans_from_current_tags_when_the_original_file_is_unchanged(self):
        row, = initial_tag_preview(Library(), mapping(LINK), cloud())
        self.assertEqual(row['title'], 'Local title')
        self.assertEqual(row['plan'].cloud_revision, 'current')
        self.assertEqual(row['plan'].to_calibre, ('Remote',))
        self.assertEqual(row['plan'].to_cloud, ('Local',))
        self.assertIsNone(row['issue'])

    def test_reports_changed_file_or_missing_cloud_document(self):
        for database, inventory in [
            (Library(), cloud(original_body_sha256='different')),
            (Library(), cloud(scope='trash')),
            (Library('different'), cloud()),
        ]:
            with self.subTest(database=database, inventory=inventory):
                row, = initial_tag_preview(database, mapping(LINK), inventory)
                self.assertIsNone(row['plan'])
                self.assertIsNotNone(row['issue'])

    def test_rejects_foreign_or_duplicate_links(self):
        with self.assertRaisesRegex(ValueError, 'Cloud-Ordner'):
            initial_tag_preview(Library(), dict(mapping(LINK), folder_id='other'), cloud())
        with self.assertRaisesRegex(ValueError, 'doppelte Verknüpfungen'):
            initial_tag_preview(Library(), mapping(LINK, LINK), cloud())

    def test_receipt_must_be_verified_before_writing_calibre_and_baseline(self):
        library = Library()
        rows = initial_tag_preview(library, mapping(LINK), cloud())
        batch = cloud_batch(library, rows)
        self.assertEqual(batch['documents'][0]['add'], ['Local'])
        receipt = {'folder_id': 'folder', 'documents': [
            {'cloud_id': 'cloud', 'tags': ['Both', 'Remote']}
        ]}
        with self.assertRaisesRegex(ValueError, 'Bestätigung'):
            complete_tag_batch(library, rows, receipt, {})
        self.assertEqual(library.tags, ['Both', 'Local'])
        receipt['documents'][0]['tags'].append('Local')
        baseline, changed = complete_tag_batch(library, rows, receipt, {})
        self.assertEqual(changed, [1])
        self.assertEqual(baseline['cloud']['tags'], ['Both', 'Local', 'Remote'])
        self.assertEqual(complete_tag_batch(library, rows, receipt, baseline)[1], [])

    def test_one_sided_removal_remains_pending_across_reconciliation(self):
        library = Library()
        baseline = {'cloud': {'book_uuid': 'local', 'tags': ['Both', 'Local', 'Remote']}}
        rows = initial_tag_preview(library, mapping(LINK), cloud(), baseline)
        self.assertEqual(rows[0]['plan'].removed_in_calibre, ('Remote',))
        self.assertEqual(rows[0]['plan'].to_calibre, ())
        receipt = {'folder_id': 'folder', 'documents': [
            {'cloud_id': 'cloud', 'tags': ['Both', 'Remote']}
        ]}
        updated, changed = complete_tag_batch(library, rows, receipt, baseline)
        self.assertEqual(updated, baseline)
        self.assertEqual(changed, [])
