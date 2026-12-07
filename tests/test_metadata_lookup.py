import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from remarkable_tools.inventory.cli import main
from remarkable_tools.metadata_lookup import OpenLibrary, isbn13, proposals


class MetadataLookupTests(unittest.TestCase):
    def test_isbn_validation(self):
        self.assertEqual(isbn13('0-14-032872-6'), '9780140328721')
        self.assertEqual(isbn13('9780140328721'), '9780140328721')
        self.assertIsNone(isbn13('9780140328722'))

    def test_cli_proposes_fields_without_changing_catalog(self):
        edition = {'isbn_13': ['9780140328721'], 'title': 'Matilda',
                   'publishers': ['Puffin'], 'publish_date': 'March 1990',
                   'languages': [{'key': '/languages/eng'}]}
        catalog = {'schema_version': 1, 'books': [
            {'book_key': 'lib:1', 'isbn': '0140328726', 'title': 'Eigener Titel',
             'pubdate': '1990-03-01', 'languages': ['deu']},
            {'book_key': 'lib:2', 'isbn': '9780140328721'},
            {'book_key': 'lib:3'},
            {'book_key': 'lib:4', 'isbn': '9780140328722'},
            {'book_key': 'lib:5', 'isbn': '9780306406157'},
        ]}
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'catalog.json'
            original = json.dumps(catalog)
            path.write_text(original, encoding='utf-8')
            output = io.StringIO()
            with patch('remarkable_tools.metadata_lookup.urlopen',
                       return_value=io.BytesIO(json.dumps(edition).encode())) as request:
                with redirect_stdout(output):
                    self.assertEqual(main(['metadata-lookup', str(path), '--limit', '1']), 0)
                request.assert_called_once()
                self.assertEqual(request.call_args.args[0].full_url,
                                 'https://openlibrary.org/isbn/9780140328721.json')
            self.assertEqual(path.read_text(encoding='utf-8'), original)
        books = json.loads(output.getvalue())['books']
        self.assertEqual([book['status'] for book in books],
                         ['matched', 'matched', 'missing_isbn', 'invalid_isbn', 'lookup_limit'])
        fields = {field['field']: field for field in books[0]['fields']}
        self.assertEqual(fields['title']['current'], 'Eigener Titel')
        self.assertEqual(fields['title']['status'], 'review')
        self.assertEqual(fields['languages']['status'], 'review')
        self.assertEqual(fields['publisher']['status'], 'missing')
        self.assertEqual(fields['publication_year']['status'], 'unchanged')

    def test_unavailable_missing_and_wrong_editions(self):
        book = {'book_key': 'lib:1', 'isbn': '9780140328721'}
        with patch('remarkable_tools.metadata_lookup.urlopen') as request:
            request.side_effect = URLError(TimeoutError())
            self.assertEqual(proposals([book], OpenLibrary(), 1)[0]['status'], 'timeout')
            request.side_effect = HTTPError('', 503, '', {}, None)
            self.assertEqual(proposals([book], OpenLibrary(), 1)[0]['status'], 'source_error')
            request.side_effect = HTTPError('', 404, '', {}, None)
            self.assertEqual(proposals([book], OpenLibrary(), 1)[0]['status'], 'not_found')
            request.side_effect = None
            request.return_value = io.BytesIO(b'{"isbn_13":["9780306406157"]}')
            result = proposals([book], OpenLibrary(), 1)[0]
            self.assertEqual(result['status'], 'isbn_mismatch')
            self.assertEqual(result['fields'], [])

    def test_work_subjects_are_cached_and_only_explicit_genres_are_proposed(self):
        source = OpenLibrary()
        work = {'subjects': [' Historical Fiction ', 'France', 'History', 'historical novels']}
        edition = {'works': [{'key': '/works/OL1W'}]}
        with patch.object(source, 'fetch', return_value=work) as fetch:
            result = source.lookup_genres(edition)
            self.assertEqual(source.lookup_genres(edition), result)
            fetch.assert_called_once_with('https://openlibrary.org/works/OL1W.json')
        self.assertEqual(result['subjects'], work['subjects'])
        self.assertEqual(result['proposals'], [
            {'genre': 'Historischer Roman', 'subjects': [' Historical Fiction ', 'historical novels']}
        ])

    def test_work_failure_keeps_edition_fields(self):
        source = OpenLibrary()
        book = {'book_key': 'lib:1', 'isbn': '9780140328721'}
        edition = {'isbn_13': [book['isbn']], 'title': 'Example', 'works': [{'key': '/works/OL1W'}]}
        with patch.object(source, 'fetch', side_effect=[edition, TimeoutError()]):
            result = proposals([book], source, 1)[0]
        self.assertEqual(result['status'], 'matched')
        self.assertEqual(result['fields'][0]['proposed'], 'Example')
        self.assertEqual(result['genres']['status'], 'timeout')
