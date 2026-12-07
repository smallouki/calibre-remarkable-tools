#!/usr/bin/env python3
"""Build installable Calibre plugin ZIPs, including its native Cloud adapter."""
import argparse
import ast
import platform
from pathlib import Path
import shutil
import subprocess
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


def adapter_platform_key(system=None, machine=None):
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    if system == 'Darwin':
        if machine in {'arm64', 'aarch64'}:
            return 'macos-arm64'
        if machine in {'x86_64', 'amd64'}:
            return 'macos-x86_64'
    if system == 'Linux':
        if machine in {'x86_64', 'amd64'}:
            return 'linux-x86_64'
        if machine in {'arm64', 'aarch64'}:
            return 'linux-aarch64'
    if system == 'Windows' and machine in {'x86_64', 'amd64'}:
        return 'windows-x86_64'
    raise RuntimeError(f'Kein gebündelter Cloud-Adapter für {system}/{machine}.')


def adapter_binary_name(platform_key):
    return 'remarkable-cloud-tagger.exe' if platform_key.startswith('windows-') else 'remarkable-cloud-tagger'


def build_cloud_adapter():
    cargo = shutil.which('cargo')
    if not cargo:
        raise RuntimeError('Zum Bauen des vollständigen Cloud-Plugins wird Rust/Cargo benötigt.')
    manifest = ROOT / 'remarkable-tagger' / 'Cargo.toml'
    result = subprocess.run(
        [cargo, 'build', '--locked', '--release', '--manifest-path', str(manifest)],
        cwd=ROOT, capture_output=True, text=True,
    )
    if result.returncode:
        raise RuntimeError('Cloud-Adapter konnte nicht gebaut werden:\n' + result.stderr[-5000:])
    binary_name = adapter_binary_name(adapter_platform_key())
    binary = ROOT / 'remarkable-tagger' / 'target' / 'release' / binary_name
    if not binary.is_file():
        raise RuntimeError(f'Cargo-Build hat den Adapter nicht erzeugt: {binary}')
    return binary, adapter_platform_key()


def build(dist=ROOT / 'dist'):
    dist.mkdir(parents=True, exist_ok=True)
    adapter_binary, adapter_key = build_cloud_adapter()
    plugin_archives = []
    for folder, name in PLUGINS.items():
        source = ROOT / folder
        suffix = f'_{adapter_key}' if folder == 'drivers/cloud' else ''
        target = dist / f'{name}_v{version_of(source)}{suffix}.zip'
        files = {path.name: path for pattern in ('*.py', 'plugin-import-name-*.txt')
                 for path in source.glob(pattern)}
        if folder == 'drivers/cloud':
            files[f'bin/{adapter_key}/{adapter_binary_name(adapter_key)}'] = adapter_binary
        if folder in {'smart-export', 'drivers/cloud'}:
            core = ROOT / 'remarkable_tools' / 'core'
            modules = ['__init__.py', 'cloud_folders.py']
            if folder == 'smart-export':
                modules.extend(('export.py', 'tag_sync.py', 'tag_preview.py', 'tag_apply.py',
                                'cloud_book_sync.py', 'cloud_formats.py', 'format_hash.py'))
            for module in modules:
                files[f'core/{module}'] = core / module
        with zipfile.ZipFile(target, 'w') as archive:
            for member, path in sorted(files.items()):
                data = path.read_bytes()
                if path.suffix == '.py':
                    compile(data, str(path), 'exec')
                info = zipfile.ZipInfo(member, (1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                mode = 0o100755 if member.startswith('bin/') else 0o100644
                info.external_attr = mode << 16
                archive.writestr(info, data)
        print(target)
        plugin_archives.append(target)

    cloud_version = version_of(ROOT / 'drivers/cloud')
    smart_export_version = version_of(ROOT / 'smart-export')
    bundle = dist / (f'remarkable_tools_calibre_cloud-{cloud_version}_'
                     f'smart-export-{smart_export_version}_{adapter_key}.zip')
    with zipfile.ZipFile(bundle, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        install_text = [
            'reMarkable Tools for Calibre',
            '',
            f'Cloud plugin: {cloud_version} ({adapter_key})',
            f'Smart Export: {smart_export_version}',
            '',
            'Dieses Download-Bundle enthält die einzelnen Calibre-Plugin-ZIPs unter plugins/.',
            'Das Cloud-Plugin enthält bereits den nativen Adapter für diese Plattform.',
            'Rust/Cargo wird auf dem Calibre-Rechner nicht benötigt.',
            '',
            'Installation:',
            '1. In Calibre Einstellungen → Plugins → Plugin aus Datei laden öffnen.',
            '2. Die gewünschten ZIP-Dateien aus plugins/ nacheinander installieren.',
            '3. Calibre nach der Installation neu starten.',
            '',
            'Enthaltene Plugins:',
            *[f'- plugins/{path.name}' for path in plugin_archives],
            '',
        ]
        install_info = zipfile.ZipInfo('INSTALL.txt', (1980, 1, 1, 0, 0, 0))
        install_info.create_system = 3
        install_info.external_attr = 0o100644 << 16
        archive.writestr(install_info, '\n'.join(install_text).encode('utf-8'))
        for path in plugin_archives:
            info = zipfile.ZipInfo(f'plugins/{path.name}', (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_STORED)
    print(bundle)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'dist')
    build(parser.parse_args().output_dir)
