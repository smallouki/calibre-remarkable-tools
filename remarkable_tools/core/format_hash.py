"""Byte-level SHA-256 helpers for Calibre format files."""
import hashlib


def format_sha256(database, book_id, book_format):
    """Hash a Calibre format's bytes; Calibre's format_hash uses another digest."""
    path = database.format(book_id, str(book_format).upper(), as_path=True)
    if not path:
        raise OSError(f'Calibre-Format fehlt: {book_id}/{book_format}')
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()
