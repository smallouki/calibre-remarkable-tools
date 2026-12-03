import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('policy', Path(__file__).resolve().parents[1] / 'smart-export' / 'policy.py')
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)

class ExportPolicyTests(unittest.TestCase):
    def test_formats(self):
        supported = {'EPUB', 'PDF', 'MOBI', 'AZW3', 'FB2', 'TXT', 'CBZ'}
        cases = [
            (['EPUB'], ('epub', None)),
            (['PDF'], ('pdf', None)),
            (['MOBI'], ('epub', 'mobi')),
            (['MOBI', 'PDF'], ('epub', 'mobi')),
            (['AZW3', 'PDF'], ('epub', 'azw3')),
            (['EPUB', 'PDF', 'MOBI'], ('epub', None)),
            (['MOBI', 'AZW3'], ('epub', 'azw3')),
            (['UNKNOWN', 'PDF'], ('pdf', None)),
            (['UNKNOWN'], (None, None)),
            ([], (None, None)),
            (['fb2', 'txt'], ('epub', 'fb2')),
            (['CBZ', 'PDF'], ('epub', 'cbz')),
        ]
        for formats, expected in cases:
            with self.subTest(formats=formats):
                self.assertEqual(policy.choose(formats, supported), expected)
