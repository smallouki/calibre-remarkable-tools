"""Pure inventory validation and aggregation rules."""
from collections import Counter, defaultdict
import unicodedata


def normalized(value):
    decomposed = unicodedata.normalize('NFKD', value.strip().casefold())
    return ''.join(char for char in decomposed if char.isalnum())


def gaps(book):
    missing = []
    incomplete = []
    for field in ('title', 'authors', 'languages', 'publisher', 'pubdate',
                  'isbn', 'identifiers', 'tags', 'description', 'formats'):
        value = book[field]
        if not value or isinstance(value, str) and not value.strip():
            missing.append(field)
    placeholders = {'unknown', 'unbekannt', 'inconnu', 'untitled', 'مجهول'}
    if normalized(book['title'] or '') in placeholders:
        incomplete.append('title')
    if book['authors'] and all(normalized(author) in placeholders or not author.strip()
                               for author in book['authors']):
        incomplete.append('authors')
    if book['languages'] and all(lang.lower() in {'und', 'zxx', ''} for lang in book['languages']):
        incomplete.append('languages')
    if str(book['pubdate'] or '').startswith('0101-'):
        incomplete.append('pubdate')
    return {'missing': missing, 'incomplete': incomplete}


class Statistics:
    def __init__(self):
        self.books = 0
        self.bytes = 0
        self.book_errors = 0
        self.format_errors = 0
        self.tags = Counter()
        self.languages = Counter()
        self.formats = Counter()
        self.missing = Counter()
        self.incomplete = Counter()

    def add(self, book):
        self.books += 1
        if 'error' in book:
            self.book_errors += 1
            return
        self.tags.update(set(book['tags']))
        self.languages.update(set(book['languages']))
        for entry in book['formats']:
            self.formats[entry['format']] += 1
            self.bytes += entry.get('size_bytes') or 0
            self.format_errors += 'error' in entry
        self.missing.update(book['metadata_gaps']['missing'])
        self.incomplete.update(book['metadata_gaps']['incomplete'])

    def summary(self):
        groups = defaultdict(list)
        for tag in sorted(self.tags):
            key = normalized(tag)
            if key:
                groups[key].append(tag)
        return {
            'books': self.books, 'total_size_bytes': self.bytes,
            'book_errors': self.book_errors, 'format_errors': self.format_errors,
            'tags': dict(self.tags), 'languages': dict(self.languages),
            'formats': dict(self.formats), 'missing': dict(self.missing),
            'incomplete': dict(self.incomplete),
            'tag_variants': [
                {'normalized': key, 'tags': {tag: self.tags[tag] for tag in group}}
                for key, group in sorted(groups.items()) if len(group) > 1
            ],
        }
