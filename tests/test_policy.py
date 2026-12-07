import unittest

from remarkable_tools.core import export as policy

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

    def test_unexportable_reason_names_unsupported_format(self):
        reason = policy.unexportable_reason({'TPZ'}, {'mobi', 'pdf', 'epub'})
        self.assertIn('TPZ', reason)
        self.assertIn('keine EPUB erzeugen', reason)
        self.assertIn('EPUB oder PDF', reason)

    def test_unexportable_reason_reports_missing_files(self):
        self.assertIn('keine Buchdateien', policy.unexportable_reason(set(), {'epub', 'pdf'}))
