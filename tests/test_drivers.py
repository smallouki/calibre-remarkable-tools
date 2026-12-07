import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]

class DriverMetadataTests(unittest.TestCase):
    def test_metadata(self):
        for folder, product, screen in [('paper-pro', 1, (1620, 2160)), ('paper-pro-move', 2, (954, 1696))]:
            with self.subTest(driver=folder):
                tree = ast.parse((ROOT / 'drivers' / folder / '__init__.py').read_text())
                cls = next(n for n in tree.body if isinstance(n, ast.ClassDef))
                attrs = {n.targets[0].id: n.value for n in cls.body if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
                for key, expected in {'FORMATS': ['epub', 'pdf'], 'SCREEN_SIZE': screen, 'PRODUCT_ID': [product], 'SUPPORTS_SUB_DIRS': False}.items():
                    self.assertEqual(ast.literal_eval(attrs[key]), expected)

    def test_cloud_driver_declares_windows_support(self):
        tree = ast.parse((ROOT / 'drivers' / 'cloud' / '__init__.py').read_text())
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef))
        attrs = {node.targets[0].id: node.value for node in cls.body
                 if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)}
        self.assertIn('windows', ast.literal_eval(attrs['supported_platforms']))
