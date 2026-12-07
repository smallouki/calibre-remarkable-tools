import hashlib
import json
import unittest

from remarkable_tools.tag_plan import make_plan


class TagPlanTests(unittest.TestCase):
    def setUp(self):
        self.catalog = json.dumps({
            'inputs': [{'key': 'content'}],
            'model': 'qwen3:8b',
            'allowed_tags': ['Fantasy', 'Liebesroman'],
            'libraries': [
                {'path': 'A', 'library_id': 'a', 'books': [
                    {'id': 1, 'uuid': 'a1', 'key': 'content', 'before': ['fantasy', 'notes']}]},
                {'path': 'B', 'library_id': 'b', 'books': [
                    {'id': 1, 'uuid': 'b1', 'key': 'content', 'before': ['Liebesroman']}]},
            ],
        }).encode()
        self.result = {'input_key': 'content', 'catalog_sha256': hashlib.sha256(self.catalog).hexdigest(),
                       'model': 'qwen3:8b', 'add': ['Fantasy', 'Liebesroman']}

    def test_only_adds_and_preserves_backup_per_library(self):
        a, b = make_plan(self.catalog, [self.result])['libraries']
        self.assertEqual(a['changes'][0]['before'], ['fantasy', 'notes'])
        self.assertEqual(a['changes'][0]['after'], ['fantasy', 'notes', 'Liebesroman'])
        self.assertEqual(b['changes'][0]['after'], ['Liebesroman', 'Fantasy'])

    def test_refuses_partial_or_wrong_input(self):
        with self.assertRaises(ValueError):
            make_plan(self.catalog, [])
        with self.assertRaises(ValueError):
            make_plan(self.catalog, [dict(self.result, catalog_sha256='wrong')])
        with self.assertRaises(ValueError):
            make_plan(self.catalog, [dict(self.result, add=['Unknown'])])
