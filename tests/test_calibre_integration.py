import contextlib
import hashlib
import io
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import zipfile

from build import adapter_binary_name, adapter_platform_key, build
from remarkable_tools.inventory.calibre import find_tool
from remarkable_tools.inventory.cli import main


def run(tool, *args, environment):
    return subprocess.run([tool, *map(str, args)], check=True, env=environment,
                          capture_output=True, text=True)


class BuildTests(unittest.TestCase):
    def test_windows_adapter_platform_and_executable_name(self):
        from unittest.mock import patch
        with patch('build.platform.system', return_value='Windows'), \
                patch('build.platform.machine', return_value='AMD64'):
            key = adapter_platform_key()
        self.assertEqual(key, 'windows-x86_64')
        self.assertEqual(adapter_binary_name(key), 'remarkable-cloud-tagger.exe')

    @unittest.skipUnless(shutil.which('cargo'), 'Rust/Cargo nicht installiert')
    def test_reproducible_plugin_archives(self):
        with tempfile.TemporaryDirectory() as name, contextlib.redirect_stdout(io.StringIO()):
            root = Path(name)
            build(root / 'first')
            build(root / 'second')
            files = sorted((root / 'first').glob('*.zip'))
            self.assertEqual(len(files), 5)
            for path in files:
                self.assertEqual(path.read_bytes(), (root / 'second' / path.name).read_bytes())
                with zipfile.ZipFile(path) as archive:
                    self.assertIsNone(archive.testzip())
                    if path.name.startswith('remarkable_tools_calibre_'):
                        members = archive.namelist()
                        self.assertIn('INSTALL.txt', members)
                        plugin_members = [name for name in members if name.startswith('plugins/')]
                        self.assertEqual(len(plugin_members), 4)
                        cloud_name = next(name for name in plugin_members
                                          if 'remarkable_cloud_driver' in name)
                        with zipfile.ZipFile(io.BytesIO(archive.read(cloud_name))) as cloud:
                            key = adapter_platform_key()
                            adapter = f'bin/{key}/{adapter_binary_name(key)}'
                            self.assertIn(adapter, cloud.namelist())
                    else:
                        self.assertIn('__init__.py', archive.namelist())
                    if 'smart_export' in path.name:
                        self.assertIn('core/export.py', archive.namelist())
                        self.assertIn('core/cloud_book_sync.py', archive.namelist())
                    if 'remarkable_cloud_driver' in path.name:
                        key = adapter_platform_key()
                        member = f'bin/{key}/{adapter_binary_name(key)}'
                        self.assertIn(member, archive.namelist())
                        self.assertTrue(archive.read(member))
                        self.assertTrue((archive.getinfo(member).external_attr >> 16) & 0o111)


@unittest.skipUnless(find_tool('calibredb') and find_tool('calibre-debug'),
                     'Calibre CLI nicht installiert')
class CalibreIntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.config = self.root / 'config'
        self.config.mkdir()
        self.environment = dict(os.environ, CALIBRE_CONFIG_DIRECTORY=str(self.config),
                                CALIBRE_CACHE_DIRECTORY=str(self.root / 'cache'))
        self.environment.pop('CALIBRE_OVERRIDE_DATABASE_PATH', None)

    def cli(self, output, *paths):
        args = ['inventory', '--output-dir', str(output), '--no-progress', '--sha256']
        for path in paths:
            args.extend(['--library', str(path)])
        if not paths:
            args.extend(['--config-dir', str(self.config)])
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            status = main(args)
        return status, json.loads((output / 'catalog.json').read_text())

    def test_inventory_identity_formats_discovery_and_copy_conflict(self):
        source = self.root / 'source.txt'
        source.write_text('fixture')
        libraries = [self.root / 'A Library', self.root / 'B Library']
        for library in libraries:
            library.mkdir()
            run(find_tool('calibredb'), 'add', '--with-library', library, '--title', 'كتاب',
                '--authors', 'Test Author', '--languages', 'ara', '--isbn', '9780306406157',
                '--tags', 'Éthique,علوم', source, environment=self.environment)
            run(find_tool('calibredb'), 'set_metadata', '--with-library', library, '1',
                '--field', 'publisher:Fixture', '--field', 'pubdate:2021-06-10',
                '--field', 'series:Fixture Series', '--field', 'series_index:2',
                '--field', 'comments:Fixture description', environment=self.environment)
        (self.config / 'gui.json').write_text(json.dumps(
            {'library_usage_stats': {str(path): 1 for path in libraries}}))

        def contents(library):
            return {path.relative_to(library): (path.stat().st_mtime_ns, path.read_bytes())
                    for path in library.rglob('*') if path.is_file()}

        before = [contents(path) for path in libraries]
        status, catalog = self.cli(self.root / 'discovered')
        self.assertEqual(status, 0, catalog)
        self.assertEqual(len(catalog['books']), 2)
        first, second = catalog['books']
        self.assertEqual(first['id'], second['id'])
        self.assertNotEqual(first['book_key'], second['book_key'])
        self.assertEqual(first['isbn'], '9780306406157')
        self.assertEqual(first['languages'], ['ara'])
        self.assertEqual(first['series'], 'Fixture Series')
        self.assertEqual(first['publisher'], 'Fixture')
        self.assertIn('Fixture description', first['description'])
        self.assertEqual(first['formats'][0]['sha256'], hashlib.sha256(b'fixture').hexdigest())
        status, rerun = self.cli(self.root / 'repeat-result')
        self.assertEqual(status, 0)
        self.assertEqual(rerun, catalog)
        self.assertEqual(before, [contents(path) for path in libraries])
        moved = libraries[0].rename(self.root / 'Moved')
        status, moved_catalog = self.cli(self.root / 'moved-result', moved)
        self.assertEqual(status, 0, moved_catalog)
        self.assertEqual(moved_catalog['books'][0]['book_key'], first['book_key'])
        copy = self.root / 'Z Copy'
        shutil.copytree(moved, copy)
        status, duplicate = self.cli(self.root / 'copy-result', moved, copy)
        self.assertEqual(status, 1)
        self.assertIn('Identitätskonflikt', duplicate['libraries'][1]['error'])

    @unittest.skipUnless(find_tool('calibre-customize'), 'calibre-customize nicht installiert')
    def test_plugin_installation_and_export_policy_import(self):
        customize = find_tool('calibre-customize')
        version = run(customize, '--version', environment=self.environment).stdout.strip()
        match = re.search(r'(\d+)\.(\d+)(?:\.(\d+))?', version)
        if not match or tuple(int(part or 0) for part in match.groups()) < (9, 18, 0):
            self.skipTest(f'Calibre 9.18.0 für Plugin-Installation erforderlich ({version})')
        dist = self.root / 'dist'
        with contextlib.redirect_stdout(io.StringIO()):
            build(dist)
        for archive in dist.glob('*.zip'):
            if archive.name.startswith('remarkable_tools_calibre_'):
                continue
            run(customize, '--add-plugin', archive, environment=self.environment)
        run(find_tool('calibre-debug'), '-c',
            'from calibre.customize.ui import initialized_plugins; '
            'names = {p.name for p in initialized_plugins()}; '
            'assert {"reMarkable Paper Pro (Folder)", "reMarkable Paper Pro Move (Folder)", '
            '"reMarkable Smart Export", "reMarkable Cloud"} <= names; '
            'from calibre_plugins.remarkable_smart_export.core.export import choose; '
            'from calibre_plugins.remarkable_smart_export.action import SmartExportAction; '
            'assert choose(["MOBI", "PDF"], ["MOBI"]) == ("epub", "mobi")',
            environment=self.environment)
        run(find_tool('calibre-debug'), '-e', Path(__file__).with_name('calibre_folder_smoke.py'),
            '--', self.root, environment=self.environment)
        run(find_tool('calibre-debug'), '-e', Path(__file__).with_name('calibre_cloud_smoke.py'),
            '--', self.root, environment=self.environment)
