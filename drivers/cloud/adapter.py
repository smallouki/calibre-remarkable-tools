"""Call the scoped Rust Cloud adapter without a shell or account writes."""
from functools import lru_cache
import hashlib
import json
import os
import pkgutil
import platform
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from uuid import UUID
from zipfile import BadZipFile, ZipFile


def token_file_path():
    """Private Calibre-config location used for a token registered in the GUI."""
    from calibre.utils.config import config_dir
    return Path(config_dir) / 'plugins' / 'remarkable_cloud_driver' / 'device-token'


def adapter_platform_key():
    """Return the platform key used for the native adapter bundled in the plugin."""
    machine = platform.machine().lower()
    if platform.system() == 'Darwin':
        if machine in {'arm64', 'aarch64'}:
            return 'macos-arm64'
        if machine in {'x86_64', 'amd64'}:
            return 'macos-x86_64'
    if os.name == 'posix' and platform.system() == 'Linux':
        if machine in {'x86_64', 'amd64'}:
            return 'linux-x86_64'
        if machine in {'arm64', 'aarch64'}:
            return 'linux-aarch64'
    if os.name == 'nt' and platform.system() == 'Windows':
        if machine in {'x86_64', 'amd64'}:
            return 'windows-x86_64'
    return None


def adapter_binary_name(platform_key=None):
    platform_key = platform_key or adapter_platform_key()
    return 'remarkable-cloud-tagger.exe' if platform_key and platform_key.startswith('windows-') else 'remarkable-cloud-tagger'


@lru_cache(maxsize=4)
def bundled_adapter_path(plugin_archive=None):
    """Extract the platform-matched adapter from this plugin into Calibre config."""
    platform_key = adapter_platform_key()
    if platform_key is None:
        return None
    binary_name = adapter_binary_name(platform_key)
    resource = f'bin/{platform_key}/{binary_name}'
    try:
        payload = pkgutil.get_data(__package__, resource)
    except (ImportError, OSError, ValueError):
        payload = None
    # Calibre's plugin loader can load Python modules from an installed ZIP
    # without exposing its non-Python members through pkgutil's resource API.
    if payload is None and plugin_archive:
        try:
            with ZipFile(plugin_archive) as archive:
                payload = archive.read(resource)
        except (BadZipFile, KeyError, OSError):
            payload = None
    if not payload:
        return None

    target_dir = token_file_path().parent / 'adapter'
    target = target_dir / binary_name
    digest = hashlib.sha256(payload).digest()
    try:
        if target.is_file() and hashlib.sha256(target.read_bytes()).digest() == digest:
            return target
    except OSError:
        pass

    target_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = target.with_name(f'.{target.name}.{os.getpid()}.tmp')
    try:
        temporary.write_bytes(payload)
        if os.name != 'nt':
            os.chmod(temporary, 0o700)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def resolve_adapter_executable(legacy_path=None, plugin_archive=None):
    """Prefer the bundled adapter, retaining compatibility with older installs."""
    try:
        bundled = bundled_adapter_path(str(plugin_archive) if plugin_archive else None)
    except OSError:
        bundled = None
    if bundled is not None:
        return bundled
    if legacy_path:
        candidate = Path(legacy_path).expanduser()
        executable = candidate.suffix.lower() == '.exe' if os.name == 'nt' else os.access(candidate, os.X_OK)
        if candidate.is_absolute() and candidate.is_file() and executable:
            return candidate
    return None


def has_credentials():
    """Check only Calibre's own token, never credentials from another client."""
    token_file = token_file_path()
    try:
        return token_file.is_file() and token_file.stat().st_size > 0
    except OSError:
        return False


def configure_process_auth(process):
    """Pass the private token path to a QProcess without exposing the token."""
    from qt.core import QProcessEnvironment
    path = token_file_path()
    environment = QProcessEnvironment.systemEnvironment()
    environment.insert('REMARKABLE_DEVICE_TOKEN_FILE', str(path))
    process.setProcessEnvironment(environment)


class CloudAdapter:
    def __init__(self, executable, folder):
        self.executable = Path(executable).expanduser()
        self.folder = str(UUID(folder))
        self.token_file = token_file_path()

    def run(self, *args, timeout=180):
        environment = os.environ.copy()
        environment['REMARKABLE_DEVICE_TOKEN_FILE'] = str(self.token_file)
        try:
            return subprocess.run([self.executable, *args], check=True, capture_output=True,
                                  timeout=timeout, text=True, env=environment)
        except subprocess.CalledProcessError as error:
            detail = (error.stderr or error.stdout or '').strip()
            if detail:
                detail = detail[-2000:]
                raise OSError(detail) from None
            raise OSError('Cloud-Abruf fehlgeschlagen; der Adapter lieferte keine Diagnose.') from None
        except subprocess.TimeoutExpired:
            raise OSError(f'Cloud-Abruf hat das Zeitlimit von {timeout} Sekunden überschritten.') from None

    def inventory(self):
        with TemporaryDirectory(prefix='remarkable-cloud-index-') as name:
            output = Path(name) / 'inventory.json'
            self.run('inventory', '--output', output, '--folder-id', self.folder)
            inventory = json.loads(output.read_text(encoding='utf-8'))
        if (inventory.get('schema_version') != 1 or inventory.get('root_folder_id') != self.folder
                or inventory.get('unreadable_count') != 0 or inventory.get('unknown_scope_count') != 0):
            raise ValueError('Cloud-Inventar ist unvollständig oder gehört zu einem anderen Ordner.')
        return inventory

    def apply_tag_plan(self, plan):
        """Apply a revision- and source-hash-checked additive tag plan."""
        if plan.get('schema_version') != 1 or plan.get('folder_id') != self.folder:
            raise ValueError('Tag-Plan gehört nicht zum konfigurierten Cloud-Ordner.')
        documents = plan.get('documents')
        if not isinstance(documents, list) or not documents:
            raise ValueError('Tag-Plan enthält keine geprüften Bücher.')
        expected = {}
        for row in documents:
            cloud_id = str(UUID(row['cloud_id']))
            if cloud_id in expected or row.get('format') not in {'epub', 'pdf'}:
                raise ValueError('Tag-Plan enthält doppelte oder ungültige Zuordnungen.')
            expected[cloud_id] = (set(row['before']) | set(row['add']), row['cloud_revision'])
        with TemporaryDirectory(prefix='remarkable-tag-sync-') as name:
            path = Path(name) / 'tag-plan.json'
            path.write_text(json.dumps(plan, ensure_ascii=False), encoding='utf-8')
            result = self.run('apply-tag-plan', '--input', path, '--apply', timeout=600)
        try:
            receipt = json.loads(result.stdout)
            actual_rows = receipt['documents']
            actual = {str(UUID(row['cloud_id'])): row for row in actual_rows}
            if (receipt.get('folder_id') != self.folder or len(actual) != len(actual_rows)
                    or set(actual) != set(expected)
                    or any(set(actual[key].get('tags', ())) != tags for key, (tags, _) in expected.items())
                    or any(not isinstance(actual[key].get('cloud_revision'), str)
                           or len(actual[key]['cloud_revision']) != 64
                           or any(char not in '0123456789abcdef' for char in actual[key]['cloud_revision'].lower())
                           for key in expected)):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise OSError('Cloud-Tag-Abgleich lieferte keine vollständige Bestätigung.') from None
        return receipt

    def download(self, document, outfile):
        with TemporaryDirectory(prefix='remarkable-cloud-book-') as name:
            output = Path(name) / f'book.{document["format"]}'
            self.run('fetch-book', '--folder-id', self.folder, '--id', document['cloud_id'],
                     '--revision', document['cloud_revision'], '--output', output)
            with output.open('rb') as source:
                shutil.copyfileobj(source, outfile)

    def reading_state(self, documents):
        """Fetch reading positions and text highlights for linked Cloud revisions."""
        with TemporaryDirectory(prefix='remarkable-cloud-reading-') as name:
            manifest = Path(name) / 'linked-books.json'
            output = Path(name) / 'reading-state.json'
            manifest.write_text(json.dumps({
                'schema_version': 1,
                'folder_id': self.folder,
                'documents': [{
                    'cloud_id': row['cloud_id'],
                    'cloud_revision': row['cloud_revision'],
                    'format': row['format'],
                } for row in documents],
            }, ensure_ascii=False), encoding='utf-8')
            self.run('reading-state', '--folder-id', self.folder,
                     '--manifest', manifest, '--output', output)
            report = json.loads(output.read_text(encoding='utf-8'))
        expected = {row['cloud_id']: (row['cloud_revision'], row['format']) for row in documents}
        actual = {row.get('cloud_id'): row for row in report.get('documents', ())
                  if isinstance(row, dict)}
        if (report.get('schema_version') != 1 or report.get('folder_id') != self.folder
                or not isinstance(report.get('documents'), list)
                or len(actual) != len(report['documents']) or set(actual) != set(expected)
                or any(actual[key].get('cloud_revision') != expected[key][0]
                       or actual[key].get('format') != expected[key][1]
                       for key in expected)):
            raise OSError('Lesestand-Abruf lieferte keinen vollständigen, passenden Report.')
        return report

    def apply_reading_state(self, manifest, report_path, apply=False):
        """Dry-run or apply an explicitly selected reading/highlight plan."""
        args = ['apply-reading-state', '--folder-id', self.folder,
                '--manifest', str(manifest), '--report', str(report_path)]
        if apply:
            args.append('--apply')
        result = self.run(*args, timeout=600)
        report = json.loads(Path(report_path).read_text(encoding='utf-8'))
        if (report.get('schema_version') != 1 or report.get('folder_id') != self.folder
                or report.get('mode') != ('applied' if apply else 'dry_run')
                or not isinstance(report.get('planned'), list)
                or not isinstance(report.get('errors'), list)):
            raise OSError('Lesestand-Schreibplan lieferte keinen gültigen Prüfbericht.')
        # stdout is a second, independent receipt; require it to match the durable report.
        try:
            receipt = json.loads(result.stdout)
        except ValueError:
            raise OSError('Lesestand-Schreibplan lieferte keine gültige Bestätigung.') from None
        if receipt != report:
            raise OSError('Lesestand-Bericht und Adapterbestätigung weichen voneinander ab.')
        return report

    def fetch_batch(self, documents, workdir):
        """Fetch selected Cloud documents into a caller-owned temporary directory."""
        workdir = Path(workdir)
        workdir.mkdir(mode=0o700, parents=True, exist_ok=True)
        rows = []
        for document in documents:
            if document.get('format') not in {'epub', 'pdf'}:
                raise ValueError('Nur EPUB- und PDF-Dateien können importiert werden.')
            target = workdir / f'{document["cloud_id"]}.{document["format"]}'
            rows.append({
                'cloud_id': document['cloud_id'], 'cloud_revision': document['cloud_revision'],
                'name': document.get('name') or document['cloud_id'], 'output': str(target),
            })
        manifest = workdir / 'fetch-manifest.json'
        report_path = workdir / 'fetch-report.json'
        manifest.write_text(json.dumps({'schema_version': 1, 'folder_id': self.folder,
                                        'documents': rows}, ensure_ascii=False), encoding='utf-8')
        self.run('fetch-batch', '--folder-id', self.folder,
                 '--manifest', manifest, '--report', report_path, timeout=900)
        report = json.loads(report_path.read_text(encoding='utf-8'))
        expected = {row['cloud_id']: row for row in rows}
        actual = {row.get('cloud_id'): row for row in report.get('documents', ())
                  if isinstance(row, dict)}
        if (report.get('schema_version') != 1 or report.get('folder_id') != self.folder
                or not isinstance(report.get('documents'), list)
                or len(actual) != len(report['documents']) or set(actual) != set(expected)
                or any(actual[key].get('cloud_revision') != expected[key]['cloud_revision']
                       for key in expected)):
            raise OSError('Batch-Abruf lieferte keinen vollständigen, passenden Report.')
        files = {}
        for cloud_id, result in actual.items():
            if result.get('status') == 'downloaded':
                path = Path(expected[cloud_id]['output'])
                if not path.is_file() or result.get('output') != str(path):
                    raise OSError(f'Abgerufene Cloud-Datei fehlt oder hat einen unerwarteten Pfad: {cloud_id}')
                files[cloud_id] = path
            elif result.get('status') != 'skipped':
                raise OSError(f'Unerwarteter Batch-Status für Cloud-Buch {cloud_id}.')
        return files, report

    def upload_selected(self, path, name, metadata):
        values = {
            'title': getattr(metadata, 'title', None),
            'authors': list(getattr(metadata, 'authors', None) or ()),
            'tags': list(getattr(metadata, 'tags', None) or ()),
        }
        try:
            result = subprocess.run(
                [str(self.executable), 'upload-selected', '--folder-id', self.folder,
                 '--input', str(path), '--name', name, '--metadata', json.dumps(values, ensure_ascii=False)],
                check=True, capture_output=True, timeout=300, text=True,
            )
            receipt = json.loads(result.stdout)
        except subprocess.CalledProcessError as error:
            detail = error.stderr or error.stdout or ''
            if isinstance(detail, bytes):
                detail = detail.decode('utf-8', 'replace')
            detail = str(detail).strip()
            detail = re.sub(r'(?i)bearer\s+[^\s,;]+', 'Bearer [redacted]', detail)
            detail = re.sub(r'(?i)(access[_ -]?token|refresh[_ -]?token|authorization)(\s*[:=]\s*)[^\s,;]+',
                            r'\1\2[redacted]', detail)
            detail = ''.join(char for char in detail if char in '\n\t' or ord(char) >= 32)[-1200:]
            suffix = f' Details: {detail}' if detail else ''
            raise OSError('Cloud-Upload fehlgeschlagen. Prüfe Verbindung, Tags und Zielordner.' + suffix) from None
        except subprocess.TimeoutExpired:
            raise OSError('Cloud-Upload dauerte zu lange; vor erneutem Senden zuerst die Geräteansicht aktualisieren.') from None
        except (ValueError, KeyError, TypeError):
            raise OSError('Cloud-Upload lieferte keinen gültigen Beleg; vor erneutem Senden Geräteansicht aktualisieren.') from None
        return receipt

    def trash_selected(self, documents):
        if not documents:
            return {'documents': []}
        expected = {row['cloud_id'] for row in documents}
        with TemporaryDirectory(prefix='remarkable-cloud-trash-') as name:
            manifest = Path(name) / 'selected.json'
            report = Path(name) / 'receipt.json'
            manifest.write_text(json.dumps({
                'schema_version': 1,
                'folder_id': self.folder,
                'documents': [{
                    'cloud_id': row['cloud_id'],
                    'cloud_revision': row['cloud_revision'],
                    'format': row['format'],
                } for row in documents],
            }), encoding='utf-8')
            self.run('trash-selected', '--folder-id', self.folder,
                     '--manifest', manifest, '--report', report)
            receipt = json.loads(report.read_text(encoding='utf-8'))
        rows = receipt.get('documents')
        if (receipt.get('schema_version') != 1 or receipt.get('folder_id') != self.folder
                or not isinstance(rows, list)
                or any(not isinstance(row, dict) for row in rows)
                or {row.get('cloud_id') for row in rows} != expected
                or len(rows) != len(expected)
                or any(row.get('scope') != 'trash' for row in rows)):
            raise OSError('Cloud-Löschung wurde nicht für alle ausgewählten Bücher bestätigt.')
        return receipt
