"""Read-only format inspection within a local library."""
import hashlib
import os
from pathlib import Path
import stat

from .calibre import fingerprint


def format_info(library, book_dir, formats, hashes):
    results = [{'format': fmt.lower(), 'size_bytes': None} for fmt in sorted(formats)]
    if not results:
        return results
    try:
        folder = (library / book_dir).resolve()
        if not book_dir or folder == library or not folder.is_relative_to(library):
            raise ValueError('Buchordner liegt außerhalb der Bibliothek oder fehlt')
        with os.scandir(folder) as entries:
            by_extension = {}
            for entry in entries:
                if not entry.name.startswith('.') and entry.is_file(follow_symlinks=False):
                    extension = Path(entry.name).suffix[1:].lower()
                    by_extension.setdefault(extension, []).append(Path(entry.path))
    except (OSError, ValueError, RuntimeError) as error:
        return [dict(result, error=str(error)) for result in results]

    for result in results:
        try:
            candidates = by_extension.get(result['format'], [])
            if len(candidates) != 1:
                reason = 'Datei fehlt' if not candidates else 'Mehrere Dateien mit dieser Endung'
                raise ValueError(reason)
            path = candidates[0]
            info = path.stat(follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError('Keine reguläre Datei')
            result.update(path=str(path.relative_to(library)), size_bytes=info.st_size)
            if hashes:
                result['sha256'] = hash_file(path, info)
        except (OSError, ValueError) as error:
            result['error'] = str(error)
    return results


def hash_file(path, expected):
    digest = hashlib.sha256()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        if fingerprint(os.fstat(stream.fileno())) != fingerprint(expected):
            raise ValueError('Datei wurde vor dem Hashen geändert')
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
        if fingerprint(os.fstat(stream.fileno())) != fingerprint(expected):
            raise ValueError('Datei wurde während des Hashens geändert')
    return digest.hexdigest()
