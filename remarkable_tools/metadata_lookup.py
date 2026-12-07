"""Read-only, edition-level bibliographic proposals from Open Library."""
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

GENRE_SUBJECTS = {
    'Abenteuerroman': ('adventure fiction', 'action and adventure fiction'),
    'Biografie': ('biography', 'autobiography', 'memoirs'),
    'Historischer Roman': ('historical fiction', 'historical novels'),
    'Humor & Satire': ('humorous fiction', 'satire', 'satirical fiction'),
    'Krimi & Thriller': ('crime fiction', 'detective and mystery fiction', 'thrillers (fiction)'),
    'Liebesroman': ('romance fiction', 'romance novels', 'love stories'),
}


def isbn13(value):
    if not isinstance(value, str):
        return None
    value = re.sub(r'[\s-]', '', value).upper()
    if re.fullmatch(r'[0-9]{9}[0-9X]', value):
        digits = [int(digit) for digit in value[:9]] + [10 if value[-1] == 'X' else int(value[-1])]
        if sum(weight * digit for weight, digit in zip(range(10, 0, -1), digits)) % 11:
            return None
        value = '978' + value[:9]
        check = sum(int(digit) * (1 if index % 2 == 0 else 3) for index, digit in enumerate(value))
        return value + str(-check % 10)
    if re.fullmatch(r'97[89][0-9]{10}', value):
        check = sum(int(digit) * (1 if index % 2 == 0 else 3) for index, digit in enumerate(value))
        if check % 10 == 0:
            return value
    return None


class OpenLibrary:
    name = 'Open Library'

    def __init__(self):
        self.next_request = 0
        self.works = {}

    def fetch(self, url):
        time.sleep(max(0, self.next_request - time.monotonic()))
        self.next_request = time.monotonic() + 1
        request = Request(url, headers={'User-Agent': 'remarkable-tools', 'Accept': 'application/json'})
        with urlopen(request, timeout=10) as response:
            return json.load(response)

    def lookup(self, isbn):
        url = f'https://openlibrary.org/isbn/{isbn}.json'
        try:
            edition = self.fetch(url)
        except HTTPError as error:
            if error.code == 404:
                return 'not_found', url, {}, None
            raise
        if not isinstance(edition, dict):
            raise ValueError('Ungültiger Ausgabedatensatz')
        identifiers = edition.get('isbn_10', []) + edition.get('isbn_13', [])
        if isbn not in {isbn13(value) for value in identifiers}:
            return 'isbn_mismatch', url, {}, None
        title = edition.get('title')
        publishers = [name.strip() for name in edition.get('publishers', [])
                      if isinstance(name, str) and name.strip()]
        years = set(re.findall(r'\b[0-9]{4}\b', edition.get('publish_date') or ''))
        languages = sorted({entry['key'].rsplit('/', 1)[-1] for entry in edition.get('languages', [])
                            if re.fullmatch(r'/languages/[a-z]{3}', entry.get('key', ''))})
        fields = {}
        if isinstance(title, str) and title.strip():
            fields['title'] = title.strip()
        if len(publishers) == 1:
            fields['publisher'] = publishers[0]
        if len(years) == 1:
            fields['publication_year'] = years.pop()
        if languages:
            fields['languages'] = languages
        return 'matched', url, fields, self.lookup_genres(edition)

    def lookup_genres(self, edition):
        works = edition.get('works') or []
        if len(works) != 1:
            return {'status': 'ambiguous_work' if works else 'missing_work'}
        key = works[0].get('key', '')
        if not re.fullmatch(r'/works/OL[0-9]+W', key):
            return {'status': 'invalid_work'}
        if key not in self.works:
            url = f'https://openlibrary.org{key}.json'
            try:
                work = self.fetch(url)
                subjects = list(dict.fromkeys(subject for subject in work.get('subjects', [])
                                              if isinstance(subject, str)))
            except (OSError, ValueError, TypeError, AttributeError) as error:
                self.works[key] = {'status': lookup_error_status(error), 'source_url': url}
            else:
                matches = []
                for genre, aliases in GENRE_SUBJECTS.items():
                    evidence = [subject for subject in subjects
                                if ' '.join(subject.casefold().split()) in aliases]
                    if evidence:
                        matches.append({'genre': genre, 'subjects': evidence})
                self.works[key] = {'status': 'matched' if matches else 'no_genre_match',
                                   'source_url': url, 'subjects': subjects, 'proposals': matches}
        return self.works[key]


def lookup_error_status(error):
    reason = error.reason if isinstance(error, URLError) else error
    return 'timeout' if isinstance(reason, TimeoutError) else 'source_error'


def proposals(books, source, limit):
    results = []
    cache = {}
    for book in books:
        result = {'book_key': book['book_key'], 'status': 'inventory_error'}
        results.append(result)
        if 'error' in book:
            continue
        raw_isbn = book.get('isbn')
        isbn = isbn13(raw_isbn)
        result.update(isbn=isbn or raw_isbn)
        if not isbn:
            result['status'] = 'invalid_isbn' if raw_isbn else 'missing_isbn'
            continue
        if isbn not in cache:
            if len(cache) >= limit:
                result['status'] = 'lookup_limit'
                continue
            try:
                cache[isbn] = source.lookup(isbn)
            except (OSError, ValueError, TypeError, AttributeError) as error:
                cache[isbn] = (lookup_error_status(error), None, {}, None)
        status, url, fields, genres = cache[isbn]
        if genres is not None:
            result['genres'] = genres
        current = dict(book, publication_year=str(book.get('pubdate') or '')[:4] or None)
        result.update(status=status, source=source.name, source_url=url, fields=[
            {'field': field, 'current': current.get(field), 'proposed': value,
             'status': ('unchanged' if current.get(field) == value else
                        'review' if current.get(field) else 'missing')}
            for field, value in fields.items()
        ])
    return results
