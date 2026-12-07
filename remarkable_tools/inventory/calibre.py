"""Local Calibre discovery and snapshot adapter."""
import ast
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile


def find_tool(name):
    candidate = shutil.which(name)
    if candidate:
        return candidate
    bundled = Path('/Applications/calibre.app/Contents/MacOS') / name
    if sys.platform == 'darwin' and bundled.is_file():
        return str(bundled)
    return None


def config_dir():
    if 'CALIBRE_CONFIG_DIRECTORY' in os.environ:
        return Path(os.environ['CALIBRE_CONFIG_DIRECTORY']).expanduser()
    if sys.platform == 'darwin':
        return Path.home() / 'Library/Preferences/calibre'
    return Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'calibre'


def discover(config):
    candidates = []
    warnings = []
    for filename in ('gui.json', 'global.py.json', 'global.py'):
        path = config / filename
        try:
            source = path.read_text(encoding='utf-8')
            if filename == 'gui.json':
                usage = json.loads(source).get('library_usage_stats', {})
                candidates.extend(usage.keys())
            elif filename == 'global.py.json':
                candidates.append(json.loads(source).get('library_path'))
            else:
                for node in ast.parse(source).body:
                    if isinstance(node, ast.Assign) and any(
                        isinstance(target, ast.Name) and target.id == 'library_path'
                        for target in node.targets
                    ):
                        candidates.append(ast.literal_eval(node.value))
        except FileNotFoundError:
            continue
        except (OSError, ValueError, SyntaxError, AttributeError) as error:
            warnings.append(f'{path}: {error}')
    paths = []
    for value in candidates:
        if isinstance(value, str) and Path(value).expanduser().is_absolute():
            path = Path(value).expanduser()
            if (path / 'metadata.db').is_file():
                paths.append(path)
            else:
                warnings.append(f'Konfigurierte Bibliothek nicht verfügbar: {path}')
    return paths, warnings


def local_path(value):
    if '://' in str(value) or str(value).startswith('//'):
        raise ValueError(f'Nur lokale Bibliothekspfade sind zulässig: {value}')
    return Path(value).expanduser().resolve()


def fingerprint(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def snapshot_token(database):
    info = database.stat()
    if database.is_symlink() or not stat.S_ISREG(info.st_mode):
        raise ValueError('metadata.db muss eine reguläre, lokale Datei sein')
    for suffix in ('-wal', '-journal'):
        if database.with_name(database.name + suffix).exists():
            raise ValueError('Offenes Datenbankjournal. Calibre schließen und erneut versuchen.')
    return fingerprint(info)


def copy_snapshot(database, target, original):
    target.parent.mkdir()
    if original != snapshot_token(database):
        raise ValueError('Bibliothek wurde vor der Momentaufnahme verändert')
    shutil.copyfile(database, target)
    if original != snapshot_token(database):
        raise ValueError('Bibliothek wurde während der Momentaufnahme verändert')


def run_reader(executable, work, database, output, *options):
    env = dict(os.environ, CALIBRE_CONFIG_DIRECTORY=str(work / 'config'),
               CALIBRE_CACHE_DIRECTORY=str(work / 'cache'),
               CALIBRE_OVERRIDE_DATABASE_PATH=str(database))
    command = [executable, '-e', str(Path(__file__).with_name('calibre_reader.py')),
               '--', str(database.parent), str(output), *options]
    result = subprocess.run(command, env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True, errors='replace')
    if result.returncode:
        raise ValueError(f'Calibre ({result.returncode}): {result.stderr.strip()[-2000:]}')


@contextmanager
def read_library(path, executable):
    database = path / 'metadata.db'
    with tempfile.TemporaryDirectory(prefix='remarkable-inventory-') as name:
        work = Path(name)
        snapshot = work / 'library' / database.name
        original = snapshot_token(database)
        copy_snapshot(database, snapshot, original)
        initial_snapshot = fingerprint(snapshot.stat())
        output = work / 'metadata.jsonl'
        (work / 'config').mkdir()
        run_reader(executable, work, snapshot, output)
        with output.open(encoding='utf-8') as stream:
            header = json.loads(stream.readline())
            # Calibre may initialize a missing library ID while opening the copy.
            # If it changed the snapshot, check the ID against an independent copy.
            if fingerprint(snapshot.stat()) != initial_snapshot:
                check = work / 'identity-check' / database.name
                copy_snapshot(database, check, original)
                identity = work / 'identity.json'
                run_reader(executable, work, check, identity, '--identity-only')
                if json.loads(identity.read_text(encoding='utf-8'))['id'] != header['id']:
                    raise ValueError('Calibre liefert keine persistente Bibliotheks-ID')
            yield header, (json.loads(line) for line in stream)
