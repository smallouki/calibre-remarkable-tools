"""Command line entry point for the local library inventory."""
import argparse
from contextlib import contextmanager
import html
import json
from pathlib import Path
import sys
import tempfile
import time

from remarkable_tools.core.inventory import Statistics, gaps

from .calibre import config_dir, discover, find_tool, local_path, read_library
from .files import format_info

REPORTS = ('catalog.json', 'statistics.json', 'report.md')


def parse_args(argv):
    parser = argparse.ArgumentParser(prog='python3 -m remarkable_tools', description='Lokales, lesendes Calibre-Inventar')
    commands = parser.add_subparsers(dest='command', required=True)
    inventory = commands.add_parser('inventory', help='Katalog, Statistik und Bericht erzeugen')
    inventory.add_argument('--library', action='append', default=[],
                           help='Lokaler Bibliothekspfad, wiederholbar; sonst automatische Erkennung')
    inventory.add_argument('--config-dir', type=Path, help='Calibre-Konfigurationsordner für die Erkennung')
    inventory.add_argument('--calibre-debug', help='Pfad zum Calibre-Programm calibre-debug')
    inventory.add_argument('--output-dir', type=Path, default=Path('inventory-output'),
                           help='Ausgabeordner, Standard: inventory-output')
    inventory.add_argument('--sha256', action='store_true', help='SHA-256 für lesbare Formate berechnen')
    inventory.add_argument('--no-progress', action='store_true', help='Fortschrittsmeldungen unterdrücken')
    lookup = commands.add_parser('metadata-lookup', help='ISBNs aus einem Inventar bei Open Library abgleichen')
    lookup.add_argument('catalog', type=Path, help='Pfad zu catalog.json')
    lookup.add_argument('--limit', type=int, default=20, help='Maximale Zahl unterschiedlicher ISBNs (Standard 20)')
    return parser.parse_args(argv)


def book_record(row, library_id, path, hashes):
    identity = {'id': row['id'], 'uuid': row.get('uuid'), 'library_id': library_id,
                'book_key': f"{library_id}:{row['id']}"}
    if 'error' in row:
        return dict(identity, error=row['error'])
    identifiers = row['identifiers'] or {}
    book = dict(identity, title=row['title'], authors=row['authors'] or [],
                languages=row['languages'] or [], isbn=identifiers.get('isbn'),
                identifiers=identifiers, publisher=row['publisher'], pubdate=row['pubdate'],
                tags=row['tags'] or [], description=row['comments'], series=row['series'],
                series_index=row['series_index'] if row['series'] else None,
                last_modified=row['last_modified'],
                formats=format_info(path, row['path'], row['formats'] or (), hashes))
    book['metadata_gaps'] = gaps(book)
    return book


@contextmanager
def report_directory(output, libraries):
    if any(output.is_relative_to(path) for path in libraries) or any(
        (parent / 'metadata.db').exists() for parent in (output, *output.parents)
    ):
        raise ValueError('Ausgabeordner muss außerhalb von Calibre-Bibliotheken liegen')
    output.mkdir(parents=True, exist_ok=True)
    if any((output / name).exists() or (output / name).is_symlink() for name in REPORTS):
        raise ValueError('Berichtsdateien existieren bereits. Anderen Ausgabeordner wählen.')
    with tempfile.TemporaryDirectory(dir=output, prefix='.inventory-') as name:
        staging = Path(name)
        yield staging
        for filename in REPORTS:
            report = staging / filename
            report.chmod(0o600)
            (output / filename).hardlink_to(report)


def dump(value, stream):
    json.dump(value, stream, ensure_ascii=False, sort_keys=True)


def counter_lines(title, counter):
    yield f'### {title}\n'
    for name, count in sorted(counter.items(), key=lambda item: (-item[1], item[0]))[:25]:
        yield f'- {markdown_text(name)} · {count}'
    if not counter:
        yield '- Keine Einträge'
    yield ''


def markdown_text(value):
    escaped = html.escape(' '.join(str(value).split()))
    return ''.join('\\' + char if char in r'\`*_[]' else char for char in escaped)


def markdown_report(summary):
    yield '# Calibre-Bibliotheksinventar\n'
    yield f"Erfasste Bücher **{summary['books']}**, Dateigröße **{summary['total_size_bytes']} Bytes**."
    yield f"Fehler bei **{summary['book_errors']} Büchern** und **{summary['format_errors']} Formaten**.\n"
    yield '## Bibliotheken\n'
    for library in summary['libraries']:
        detail = library.get('error', f"{library['books']} Bücher")
        yield f"- {markdown_text(library['path'])} · {markdown_text(detail)}"
    for warning in summary['warnings']:
        yield f'- Hinweis · {markdown_text(warning)}'
    yield '\n## Verteilungen und Metadatenlücken\n'
    for title, field in (('Schlagwörter (Top 25)', 'tags'), ('Sprachen', 'languages'),
                         ('Formate', 'formats'), ('Fehlende Felder', 'missing'),
                         ('Auffällige Felder', 'incomplete')):
        yield from counter_lines(title, summary[field])
    yield f"## Potenzielle Tag-Varianten ({len(summary['tag_variants'])} Gruppen)\n"
    for group in summary['tag_variants'][:25]:
        yield '- ' + ', '.join(f'{markdown_text(tag)} ({count})'
                              for tag, count in group['tags'].items())
    if not summary['tag_variants']:
        yield 'Keine Varianten nach Normalisierung erkannt.'
    yield '\nDie vollständigen Verteilungen stehen in statistics.json.'


def collect(paths, staging, executable, hashes, progress, warnings):
    statistics = Statistics()
    libraries = []
    seen = {}
    with (staging / 'catalog.json').open('w', encoding='utf-8') as catalog:
        catalog.write('{"schema_version":1,"books":[\n')
        separator = ''
        for path in paths:
            library = {'path': str(path), 'books': 0}
            libraries.append(library)
            if progress:
                print(f'Bibliothek: {path}', file=sys.stderr, flush=True)
            try:
                with read_library(path, executable) as (header, rows):
                    library_id = str(header['id'] or '')
                    if not library_id:
                        raise ValueError('Calibre liefert keine persistente Bibliotheks-ID')
                    library['id'] = library_id
                    if library_id in seen:
                        raise ValueError(f'Identitätskonflikt mit {seen[library_id]} (mögliche Bibliothekskopie)')
                    seen[library_id] = path
                    last_update = 0
                    for index, row in enumerate(rows, 1):
                        try:
                            book = book_record(row, library_id, path, hashes)
                        except (OSError, TypeError, KeyError, ValueError) as error:
                            book = book_record({'id': row.get('id'), 'error': str(error)},
                                               library_id, path, hashes)
                        statistics.add(book)
                        catalog.write(separator)
                        dump(book, catalog)
                        separator = ',\n'
                        library['books'] = index
                        now = time.monotonic()
                        if progress and (now - last_update >= 1 or index == header['book_count']):
                            print(f"  {index}/{header['book_count']} Bücher", file=sys.stderr, flush=True)
                            last_update = now
            except (OSError, ValueError) as error:
                library['error'] = str(error)
        catalog.write('\n],"libraries":')
        dump(libraries, catalog)
        catalog.write(',"warnings":')
        dump(warnings, catalog)
        catalog.write('}\n')

    summary = dict(statistics.summary(), schema_version=1, libraries=libraries, warnings=warnings)
    with (staging / 'statistics.json').open('w', encoding='utf-8') as stream:
        dump(summary, stream)
        stream.write('\n')
    (staging / 'report.md').write_text('\n'.join(markdown_report(summary)) + '\n', encoding='utf-8')
    return summary


def main(argv=None):
    args = parse_args(argv)
    if args.command == 'metadata-lookup':
        return lookup_metadata(args.catalog, args.limit)
    warnings = []
    try:
        if args.library:
            requested = args.library
        else:
            requested, warnings = discover(args.config_dir or config_dir())
        paths = sorted(set(map(local_path, requested)))
        for warning in warnings:
            print(warning, file=sys.stderr)
        if not paths:
            raise ValueError('Keine Calibre-Bibliothek gefunden. Pfad mit --library angeben.')
        executable = args.calibre_debug or find_tool('calibre-debug')
        if not executable:
            raise ValueError('calibre-debug nicht gefunden. Pfad mit --calibre-debug angeben.')
        output = args.output_dir.expanduser().resolve()
        with report_directory(output, paths) as staging:
            summary = collect(paths, staging, executable, args.sha256, not args.no_progress, warnings)
    except (OSError, RuntimeError, ValueError) as error:
        print(f'Inventar fehlgeschlagen: {error}', file=sys.stderr)
        return 2
    library_errors = sum('error' in library for library in summary['libraries'])
    errors = library_errors + summary['book_errors'] + summary['format_errors']
    print(f"{len(paths) - library_errors}/{len(paths)} Bibliotheken, {summary['books']} Bücher, "
          f"{sum(summary['formats'].values())} Formate, {errors} Fehler")
    print(f"{len(summary['tags'])} Tags, {len(summary['languages'])} Sprachen, "
          f"{len(summary['tag_variants'])} Gruppen potenzieller Tag-Varianten")
    for library in summary['libraries']:
        if 'error' in library:
            print(f"{library['path']}: {library['error']}", file=sys.stderr)
    print(f'Berichte: {output}')
    return 1 if errors or warnings else 0


def lookup_metadata(path, limit):
    from remarkable_tools.metadata_lookup import OpenLibrary, proposals

    try:
        if limit < 1:
            raise ValueError('--limit muss positiv sein')
        with path.open(encoding='utf-8') as stream:
            catalog = json.load(stream)
        if (not isinstance(catalog, dict) or catalog.get('schema_version') != 1
                or not isinstance(catalog.get('books'), list)
                or any(not isinstance(book, dict) or not isinstance(book.get('book_key'), str)
                       for book in catalog['books'])):
            raise ValueError('Ungültiger Inventarkatalog')
        results = proposals(catalog['books'], OpenLibrary(), limit)
        dump({'schema_version': 1, 'books': results}, sys.stdout)
        print()
    except (OSError, ValueError) as error:
        print(f'Metadatenabgleich fehlgeschlagen: {error}', file=sys.stderr)
        return 2
    errors = {'inventory_error', 'source_error', 'timeout'}
    return int(any(book['status'] in errors or book.get('genres', {}).get('status') in errors
                   for book in results))
