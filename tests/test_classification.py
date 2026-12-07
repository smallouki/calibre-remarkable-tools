import json
import unittest

from remarkable_tools.classification import make_request, validate_result


class ClassificationTests(unittest.TestCase):
    def test_description_only_when_selected_and_no_existing_tags_sent(self):
        book = {'title': 'Fixture', 'authors': ['Example'], 'description': 'Description',
                'book_key': 'private', 'tags': ['private']}
        without = make_request('qwen3:8b', book, ['IT'], False)
        with_description = make_request('qwen3:8b', book, ['IT'], True)
        self.assertNotIn('description', json.loads(without['messages'][1]['content']))
        self.assertNotIn('private', without['messages'][1]['content'])
        self.assertEqual(json.loads(with_description['messages'][1]['content'])['description'],
                         'Description')

    def test_genre_definition_is_supplied_alongside_the_allowed_tag(self):
        genre = 'Krimi & Thriller'
        request = make_request('qwen3:8b', {'title': 'Fixture'}, [genre], False,
                               {genre: 'Kriminalromane und Thriller'})
        self.assertIn('Kriminalromane und Thriller', request['messages'][0]['content'])
        self.assertEqual(request['format']['properties']['tags']['items']['enum'], [genre])

    def test_validates_known_tags_and_allows_abstention(self):
        for tags in ([], ['Fantasy']):
            response = {'message': {'content': json.dumps({'tags': tags, 'reason': 'Fixture'})}}
            self.assertEqual(validate_result(response, {'Fantasy'})['tags'], tags)
        for tags in (['Invented'], ['Fantasy', 'Fantasy']):
            response = {'message': {'content': json.dumps({'tags': tags, 'reason': 'Fixture'})}}
            with self.assertRaises(ValueError):
                validate_result(response, {'Fantasy'})
