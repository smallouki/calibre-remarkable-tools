"""Call the scoped Rust Cloud adapter without a shell or account writes."""
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from uuid import UUID


class CloudAdapter:
    def __init__(self, executable, folder):
        self.executable = Path(executable).expanduser()
        self.folder = str(UUID(folder))

    def run(self, *args):
        try:
            return subprocess.run([self.executable, *args], check=True, capture_output=True,
                                  timeout=180, text=True)
        except subprocess.CalledProcessError as error:
            detail = (error.stderr or error.stdout or '').strip()
            if detail:
                detail = detail[-2000:]
                raise OSError(detail) from None
            raise OSError('Cloud-Abruf fehlgeschlagen; der Adapter lieferte keine Diagnose.') from None
        except subprocess.TimeoutExpired:
            raise OSError('Cloud-Abruf hat das Zeitlimit von 180 Sekunden überschritten.') from None

    def inventory(self):
        with TemporaryDirectory(prefix='remarkable-cloud-index-') as name:
            output = Path(name) / 'inventory.json'
            self.run('inventory', '--output', output, '--folder-id', self.folder)
            inventory = json.loads(output.read_text(encoding='utf-8'))
        if (inventory.get('schema_version') != 1 or inventory.get('root_folder_id') != self.folder
                or inventory.get('unreadable_count') != 0 or inventory.get('unknown_scope_count') != 0):
            raise ValueError('Cloud-Inventar ist unvollständig oder gehört zu einem anderen Ordner.')
        return inventory

    def download(self, document, outfile):
        with TemporaryDirectory(prefix='remarkable-cloud-book-') as name:
            output = Path(name) / f'book.{document["format"]}'
            self.run('fetch-book', '--folder-id', self.folder, '--id', document['cloud_id'],
                     '--revision', document['cloud_revision'], '--output', output)
            with output.open('rb') as source:
                shutil.copyfileobj(source, outfile)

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
        except subprocess.CalledProcessError:
            raise OSError('Cloud-Upload fehlgeschlagen. Prüfe Verbindung, Tags und Zielordner.') from None
        except subprocess.TimeoutExpired:
            raise OSError('Cloud-Upload dauerte zu lange; vor erneutem Senden zuerst die Geräteansicht aktualisieren.') from None
        except (ValueError, KeyError, TypeError):
            raise OSError('Cloud-Upload lieferte keinen gültigen Beleg; vor erneutem Senden Geräteansicht aktualisieren.') from None
        return receipt
