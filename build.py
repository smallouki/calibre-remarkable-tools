#!/usr/bin/env python3
"""Build installable Calibre plugin ZIPs using only the standard library."""
import argparse
import ast
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent
PLUGINS = {
    'drivers/paper-pro': 'remarkable_paper_pro_driver',
    'drivers/paper-pro-move': 'remarkable_paper_pro_move_driver',
    'drivers/cloud': 'remarkable_cloud_driver',
    'smart-export': 'remarkable_smart_export',
}


def version_of(source):
    tree = ast.parse((source / '__init__.py').read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'version' for t in node.targets):
            return '.'.join(map(str, ast.literal_eval(node.value)))
    raise ValueError(f'No version in {source}')


def build(dist=ROOT / 'dist'):
    dist.mkdir(parents=True, exist_ok=True)
    for folder, name in PLUGINS.items():
        source = ROOT / folder
        target = dist / f'{name}_v{version_of(source)}.zip'
        files = {path.name: path for pattern in ('*.py', 'plugin-import-name-*.txt')
                 for path in source.glob(pattern)}
        if folder in {'smart-export', 'drivers/cloud'}:
            core = ROOT / 'remarkable_tools' / 'core'
            modules = ['__init__.py', 'cloud_folders.py']
            if folder == 'smart-export':
                modules.extend(('export.py', 'tag_sync.py', 'tag_preview.py', 'tag_apply.py',
                                'cloud_book_sync.py'))
            for module in modules:
                files[f'core/{module}'] = core / module
        with zipfile.ZipFile(target, 'w') as archive:
            for member, path in sorted(files.items()):
                data = path.read_bytes()
                if path.suffix == '.py':
                    compile(data, str(path), 'exec')
                info = zipfile.ZipInfo(member, (1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, data)
        print(target)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'dist')
    build(parser.parse_args().output_dir)
