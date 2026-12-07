import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from remarkable_tools.bulk_classification import batch_request, parse_batch, run


class BulkClassificationTests(unittest.TestCase):
    def test_strict_book_ids_and_casefolded_additions(self):
        books = [{'title': 'First', 'existing_tags': ['fantasy']}, {'title': 'Second', 'existing_tags': []}]
        allowed = ['Fantasy', 'Abenteuerroman']
        response = {'message': {'content': json.dumps({'1': [1, 2], '2': []})}}
        self.assertEqual(parse_batch(response, books, allowed), [['Abenteuerroman'], []])
        for bad in ({'1': []}, {'1': [], '2': [9]}, {'1': [1, 1], '2': []}):
            with self.assertRaises(ValueError):
                parse_batch({'message': {'content': json.dumps(bad)}}, books, allowed)

    def test_batch_schema_assigns_one_result_per_input(self):
        request = batch_request([{'title': 'Sample', 'existing_tags': []}], ['Liebesroman'],
                                {'Liebesroman': 'Romantik'}, 'qwen3:8b')
        self.assertEqual(request['format']['required'], ['1'])
        self.assertEqual(json.loads(request['messages'][1]['content'])[0]['id'], '1')
        self.assertIn('Liebesroman', request['messages'][0]['content'])

    def test_resume_reuses_success_and_retries_only_failed_inputs(self):
        with tempfile.TemporaryDirectory() as name, contextlib.redirect_stdout(io.StringIO()):
            root = Path(name)
            source = root / 'catalog.json'
            output = root / 'proposals.jsonl'
            source.write_text(json.dumps({
                'inputs': [{'key': 'a', 'input': {}}, {'key': 'b', 'input': {}}],
                'model': 'qwen3:8b', 'allowed_tags': ['Fantasy'], 'genre_definitions': {},
            }))
            with patch('remarkable_tools.bulk_classification.predict', return_value=[[], None]):
                self.assertEqual(run(source, 'http://localhost:11434', output, 2), 1)
            with patch('remarkable_tools.bulk_classification.predict', return_value=[['Fantasy']]) as retry:
                self.assertEqual(run(source, 'http://localhost:11434', output, 2), 0)
                self.assertEqual(retry.call_args.args[2], [{'key': 'b', 'input': {}}])
            with patch('remarkable_tools.bulk_classification.predict') as offline:
                self.assertEqual(run(source, 'http://localhost:11434', output, 2), 0)
                offline.assert_not_called()
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
