#!/usr/bin/env python3
"""Compare two build output trees byte-for-byte on every CI platform."""
import sys
from pathlib import Path


def files(root):
    return {path.relative_to(root): path.read_bytes() for path in root.rglob('*') if path.is_file()}


def main(first, second):
    left, right = files(Path(first)), files(Path(second))
    if left != right:
        missing = sorted(str(path) for path in left.keys() - right.keys())
        extra = sorted(str(path) for path in right.keys() - left.keys())
        changed = sorted(str(path) for path in left.keys() & right.keys() if left[path] != right[path])
        raise SystemExit(f'Build-Ausgaben weichen ab. Fehlen: {missing}; zusätzlich: {extra}; geändert: {changed}')
    print(f'{len(left)} Build-Artefakte sind bytegenau reproduzierbar.')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('Verwendung: verify_builds.py ERSTER_ORDNER ZWEITER_ORDNER')
    main(*sys.argv[1:])
