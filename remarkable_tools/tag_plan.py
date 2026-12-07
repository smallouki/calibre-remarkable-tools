"""Build an additive, reversible Calibre tag plan from completed proposals."""
import argparse
import hashlib
import json
from pathlib import Path

from .classification import private_open


def make_plan(catalog_bytes, proposals):
    catalog = json.loads(catalog_bytes)
    catalog_id = hashlib.sha256(catalog_bytes).hexdigest()
    expected = {entry['key'] for entry in catalog['inputs']}
    allowed = set(catalog['allowed_tags'])
    results = {}
    for row in proposals:
        key = row['input_key']
        if key not in expected or row['catalog_sha256'] != catalog_id or row['model'] != catalog['model']:
            raise ValueError('Vorschlag gehört zu einem anderen Auftragsstand')
        if 'error' in row:
            continue
        additions = row['add']
        if (not isinstance(additions, list) or len(additions) > 3
                or any(not isinstance(tag, str) or tag not in allowed for tag in additions)
                or len({tag.casefold() for tag in additions}) != len(additions)):
            raise ValueError('Unzulässige Tags im Vorschlag')
        if key in results and results[key] != additions:
            raise ValueError('Widersprüchliche Ergebnisse für eine Eingabe')
        results[key] = additions
    missing = expected - results.keys()
    if missing:
        raise ValueError(f'{len(missing)} Eingaben ohne gültiges Ergebnis. Kein vollständiger Schreibplan.')
    plan = {'schema_version': 1, 'source_catalog_sha256': catalog_id,
            'model': catalog['model'], 'libraries': []}
    seen_ids = set()
    for library in catalog['libraries']:
        library_id = library['library_id']
        if not library_id or library_id in seen_ids:
            raise ValueError('Bibliotheksidentität ist leer oder doppelt')
        seen_ids.add(library_id)
        changes = []
        for book in library['books']:
            before = book['before']
            existing = {tag.casefold() for tag in before}
            additions = [tag for tag in results[book['key']] if tag.casefold() not in existing]
            if additions:
                changes.append({'id': book['id'], 'uuid': book['uuid'],
                                'before': before, 'after': before + additions})
        plan['libraries'].append({'path': library['path'], 'library_id': library_id, 'changes': changes})
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', type=Path, required=True)
    parser.add_argument('--proposals', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with args.proposals.open(encoding='utf-8') as stream:
        plan = make_plan(args.catalog.read_bytes(), (json.loads(line) for line in stream))
    with open(args.output, 'x', encoding='utf-8', opener=private_open) as stream:
        json.dump(plan, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    books = added = 0
    for library in plan['libraries']:
        changes = library['changes']
        books += len(changes)
        added += sum(len(row['after']) - len(row['before']) for row in changes)
        print(f'{Path(library["path"]).name}: {len(changes)} Bücher mit Ergänzungen')
    print(f'Dry-Run: {books} Bücher, {added} Tag-Zuordnungen vorgeschlagen, keine Entfernungen.')


if __name__ == '__main__':
    main()
