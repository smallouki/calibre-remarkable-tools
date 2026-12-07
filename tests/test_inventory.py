import contextlib
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from remarkable_tools.core.inventory import Statistics
from remarkable_tools.inventory.calibre import discover, local_path, snapshot_token
from remarkable_tools.inventory.cli import main
from remarkable_tools.inventory.files import format_info


class InventoryTests(unittest.TestCase):
    def test_discovery_uses_config_without_executing_python(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            library = root / 'Arabic Library'
            library.mkdir()
            (library / 'metadata.db').touch()
            (root / 'gui.json').write_text(json.dumps({'library_usage_stats': {str(library): 4}}))
            (root / 'global.py').write_text(f'raise RuntimeError()\nlibrary_path = {str(library)!r}')
            paths, warnings = discover(root)
            self.assertEqual(set(paths), {library})
            self.assertFalse(warnings)
            with self.assertRaises(ValueError):
                local_path('https://localhost/#library')

    def test_sizes_hash_and_missing_or_ambiguous_format(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            book = root / 'الكتاب'
            book.mkdir()
            (book / 'book.epub').write_bytes(b'test')
            (book / 'one.pdf').touch()
            (book / 'two.pdf').touch()
            azw3, epub, pdf = format_info(root, book.name, ('PDF', 'EPUB', 'AZW3'), True)
            self.assertIn('Datei fehlt', azw3['error'])
            self.assertEqual(epub['size_bytes'], 4)
            self.assertEqual(epub['sha256'], hashlib.sha256(b'test').hexdigest())
            self.assertIn('Mehrere Dateien', pdf['error'])
            self.assertIn('error', format_info(root, '..', ['EPUB'], True)[0])

    def test_metadata_statistics_count_variants_without_merging(self):
        statistics = Statistics()
        statistics.add({'tags': ['Éthique', 'Éthique', 'ethique', 'علوم'],
                        'languages': ['ara', 'fra'], 'formats': [{'format': 'epub', 'size_bytes': 3}],
                        'metadata_gaps': {'missing': ['isbn'], 'incomplete': ['title']}})
        statistics.add({'error': 'synthetic error'})
        result = statistics.summary()
        self.assertEqual(result['tags'], {'Éthique': 1, 'ethique': 1, 'علوم': 1})
        self.assertEqual(result['tag_variants'][0]['tags'], {'Éthique': 1, 'ethique': 1})
        self.assertEqual(result['book_errors'], 1)
        self.assertEqual(result['missing'], {'isbn': 1})

    def test_failed_book_does_not_stop_catalog_and_reports_are_protected(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            library = root / 'library'
            rows = [
                {'id': 1, 'error': 'bad row'},
                {'id': 2, 'uuid': 'valid', 'title': 'Unknown', 'authors': ['Unbekannt'],
                 'languages': ['und'], 'identifiers': {}, 'publisher': None,
                 'pubdate': '0101-01-01', 'tags': [], 'comments': '', 'series': None,
                 'last_modified': None, 'path': '', 'formats': []},
            ]

            @contextlib.contextmanager
            def fixture(path, executable):
                yield {'id': 'example', 'book_count': 2}, iter(rows)

            output = root / 'out'
            args = ['inventory', '--library', str(library), '--output-dir', str(output),
                    '--no-progress', '--calibre-debug', 'unused']
            with patch('remarkable_tools.inventory.cli.read_library', fixture), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(args), 1)
                self.assertEqual(main(args), 2)
                self.assertEqual(main(args + ['--output-dir', str(library / 'out')]), 2)
            result = json.loads((output / 'catalog.json').read_text())
            self.assertEqual(len(result['books']), 2)
            self.assertEqual(result['books'][1]['metadata_gaps']['incomplete'],
                             ['title', 'authors', 'languages', 'pubdate'])

    def test_snapshot_rejects_journal(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / 'metadata.db'
            path.touch()
            path.with_name('metadata.db-wal').touch()
            with self.assertRaisesRegex(ValueError, 'Journal|journal'):
                snapshot_token(path)
