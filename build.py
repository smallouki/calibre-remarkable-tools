#!/usr/bin/env python3
"""Build installable Calibre plugin ZIPs using only the standard library."""
from pathlib import Path
import ast
import zipfile

ROOT = Path(__file__).resolve().parent
PLUGINS = {
    'drivers/paper-pro': 'remarkable_paper_pro_driver',
    'drivers/paper-pro-move': 'remarkable_paper_pro_move_driver',
    'smart-export': 'remarkable_smart_export',
}

def version_of(source):
    tree = ast.parse((source / '__init__.py').read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'version' for t in node.targets):
            return '.'.join(map(str, ast.literal_eval(node.value)))
    raise ValueError(f'No version in {source}')

def build():
    dist = ROOT / 'dist'
    dist.mkdir(exist_ok=True)
    for folder, name in PLUGINS.items():
        source = ROOT / folder
        target = dist / f'{name}_v{version_of(source)}.zip'
        files = sorted(source.glob('*.py')) + sorted(source.glob('plugin-import-name-*.txt'))
        with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for path in files:
                data = path.read_bytes()
                if path.suffix == '.py':
                    compile(data, str(path), 'exec')
                info = zipfile.ZipInfo(path.name, (1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                archive.writestr(info, data)
        print(target.relative_to(ROOT))

if __name__ == '__main__':
    build()
