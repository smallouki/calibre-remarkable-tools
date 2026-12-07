import unittest

from remarkable_tools.cloud_mapping import make_mapping


FOLDER = 'folder'
HASH = 'a' * 64
OTHER = 'b' * 64


def book(book_id, title, *formats):
    return {'library_id': 'library', 'id': book_id, 'uuid': f'uuid-{book_id}', 'title': title,
            'formats': [{'format': kind, 'sha256': sha} for kind, sha in formats]}


def document(cloud_id, title, digest, kind='epub'):
    return {'cloud_id': cloud_id, 'cloud_revision': 'revision', 'name': title, 'scope': 'active',
            'format': kind, 'original_body_sha256': digest}


def map_books(books, documents, folder=FOLDER):
    return make_mapping(
        {'schema_version': 1, 'libraries': [{'id': 'library'}], 'books': books},
        {'schema_version': 1, 'root_folder_id': folder, 'unreadable_count': 0,
         'unknown_scope_count': 0, 'body_hash_unavailable_count': 0, 'documents': documents},
        FOLDER,
    )


class CloudMappingTests(unittest.TestCase):
    def test_links_exact_files_despite_rename_and_leaves_title_candidates_open(self):
        actual = map_books(
            [book(1, 'Local Title', ('epub', HASH)), book(2, 'Same Title', ('epub', OTHER))],
            [document('renamed', 'Renamed in Cloud', HASH), document('different', 'Same Title', 'c' * 64)],
        )
        self.assertEqual([(row['cloud_id'], row['book_id']) for row in actual['links']], [('renamed', 1)])
        self.assertEqual(actual['unresolved'][0]['title_candidate_ids'], [2])
        self.assertEqual(actual['unresolved'][0]['reason'], 'no_equal_file')

    def test_multiple_candidates_on_either_side_remain_open(self):
        source = book(1, 'Same', ('epub', HASH))
        result = map_books([source, book(2, 'Another', ('epub', HASH))], [document('one', 'Same', HASH)])
        self.assertEqual(result['links'], [])
        self.assertEqual(result['unresolved'][0]['exact_file_book_ids'], [1, 2])
        result = map_books([source], [document('one', 'Same', HASH), document('two', 'Same Again', HASH)])
        self.assertEqual(result['links'], [])
        self.assertEqual([row['reason'] for row in result['unresolved']], ['ambiguous_file'] * 2)

    def test_different_formats_of_same_book_do_not_create_two_links(self):
        result = map_books([book(1, 'Book', ('epub', HASH), ('pdf', OTHER))],
                           [document('one', 'Book', HASH), document('two', 'Book', OTHER, 'pdf')])
        self.assertEqual(result['links'], [])
        self.assertEqual({row['reason'] for row in result['unresolved']}, {'multiple_cloud_documents_for_book'})

    def test_requires_matching_scope_and_compatible_format(self):
        with self.assertRaisesRegex(ValueError, 'Cloud-Inventar'):
            map_books([], [], 'other-folder')
        result = map_books([book(1, 'Book', ('pdf', HASH))],
                           [document('one', 'Book', HASH), document('two', 'Other', None)])
        self.assertEqual(result['links'], [])
        self.assertEqual([row['reason'] for row in result['unresolved']], ['no_equal_file', 'missing_cloud_hash'])
