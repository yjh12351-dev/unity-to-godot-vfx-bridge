"""Resource budgets and filesystem boundaries for disposable conversions."""
from contextlib import chdir
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from adapters.godot4 import mesh_asset as mesh
from adapters.unity_urp import unity_assets as assets
from scripts.author_shuriken import build, NATIVE_CASES
from tests.test_mesh_asset import make_glb
from vfx_ir_bridge import converter


class InputLimits(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / 'Long Unity Assets Directory'
        self.source.mkdir()
        self.prefab = self.source / 'Effect.prefab'
        self.prefab.write_bytes(b'VisualEffect: {}')
        self.out = self.root / 'bundle'

    def test_parent_prefix_only_for_bundle_arguments(self):
        prefab = build(NATIVE_CASES[0], self.root / 'project')
        with chdir(self.root / 'project'):
            result = converter.convert(prefab, prefab.parents[1], '../bundle')
            self.assertEqual(result['status'], 'converted')
            self.assertEqual(converter.verify_bundle('../bundle')['status'], 'pass')
            with self.assertRaises(ValueError):
                converter.convert(prefab, prefab.parents[1], '../project/Assets/nested/output')
            with chdir('Assets'):
                self.assertEqual(converter.verify_bundle('../../bundle')['status'], 'pass')

    @unittest.skipUnless(os.name == 'nt', 'Windows short names')
    def test_short_directory_alias_cannot_bypass_output_boundary(self):
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        self.assertTrue(ctypes.windll.kernel32.GetShortPathNameW(str(self.source), buf, len(buf)))
        alias = Path(buf.value)
        if alias == self.source:
            self.skipTest('8.3 names unavailable on this volume')
        with self.assertRaisesRegex(ValueError, 'outside'):
            converter.convert(self.prefab, self.source, alias / 'nested/new')
        self.assertFalse((self.source / 'nested').exists())

    def test_recheck_output_on_rename_retry(self):
        def replace_target(*args):
            self.out.mkdir()
            raise PermissionError('retry')

        with patch.object(Path, 'rename', replace_target), self.assertRaises(FileExistsError):
            converter.convert(self.prefab, self.source, self.out)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_link_replacement_after_inventory(self):
        converter.convert(self.prefab, self.source, self.out)
        original = converter.inventory
        report = self.out / converter.REPORT
        other = self.root / 'other'

        def swap(folder):
            result = original(folder)
            if not other.exists():
                report.rename(other)
                report.hardlink_to(other)
            return result

        with patch.object(converter, 'inventory', swap), self.assertRaises(ValueError):
            converter.verify_bundle(self.out)

    def test_opened_file_size_limit_checked(self):
        self.assertEqual(assets.read_limited(self.prefab), b'VisualEffect: {}')
        with patch('builtins.open', side_effect=AssertionError('opened oversized file')):
            with self.assertRaises(ValueError):
                assets.read_limited(self.prefab, 3)

    def test_yaml_and_metadata_limits(self):
        with self.prefab.open('wb') as stream:
            stream.truncate(assets.MAX_YAML_BYTES + 1)
        with patch.object(converter, 'parse_prefab', side_effect=AssertionError('read oversized prefab')):
            with self.assertRaises(ValueError):
                converter.convert(self.prefab, self.source, self.out)
        self.assertFalse(self.out.exists())
        meta = self.source / 'a.meta'
        with meta.open('wb') as stream:
            stream.truncate(assets.MAX_META_BYTES + 1)
        with self.assertRaises(ValueError):
            assets.Assets(self.source, None)._index()
        with self.assertRaisesRegex(ValueError, 'complexity'):
            list(assets.documents(b'Object: {a: ' + b'[' * 100 + b']' * 100 + b'}'))
        with patch.object(assets, 'MAX_YAML_NODES', 5), self.assertRaisesRegex(ValueError, 'complexity'):
            list(assets.documents(b'--- !u!1 &1\nObj: {}\n--- !u!1 &2\nObj: {}'))

    def test_json_size_and_duplicates(self):
        path = self.root / 'ir.json'
        with path.open('wb') as stream:
            stream.truncate(assets.MAX_JSON_BYTES + 1)
        with patch.object(assets.json, 'loads', side_effect=AssertionError('decoded oversized JSON')):
            with self.assertRaises(ValueError):
                converter._read(path)
        path.write_bytes(b'{"id": 1, "id": 2}')
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            converter._read(path)

    def test_texture_size_and_dimensions_checked_before_loading(self):
        path = self.root / 'image.png'
        with path.open('wb') as stream:
            stream.truncate(assets.MAX_TEXTURE_BYTES + 1)
        with patch.object(Image, 'open', side_effect=AssertionError('opened oversized texture')):
            with self.assertRaises(ValueError):
                assets._texture(path)
        Image.new('L', (8193, 1)).save(path)
        with patch.object(Image.Image, 'load', side_effect=AssertionError('decoded oversized texture')):
            with self.assertRaisesRegex(ValueError, 'dimensions'):
                assets._texture(path)

    def test_obj_and_glb_file_limits_and_obj_expansion(self):
        for ext in ('obj', 'glb'):
            path = self.root / ('large.' + ext)
            with path.open('wb') as stream:
                stream.truncate(mesh.MAX_MESH_BYTES + 1)
            with self.assertRaises(mesh.MeshDecodeError):
                mesh.load_mesh(path)
        obj = self.root / 'model.obj'
        body = b'v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'
        obj.write_bytes(b'#' + b'x' * mesh._MAX_OBJ_LINE + b'\n' + body)
        with self.assertRaisesRegex(mesh.MeshDecodeError, 'line'):
            mesh.load_mesh(obj)
        obj.write_bytes(body + b'v 1 2 3\n')
        with patch.object(mesh, '_MAX_CORNERS', 3), self.assertRaisesRegex(mesh.MeshDecodeError, 'attribute'):
            mesh.load_mesh(obj)

    def test_glb_rejects_shape_and_expansion_before_allocation(self):
        path = self.root / 'model.glb'
        make_glb(path, modify=lambda doc: doc['nodes'][0].update(scale=[1] * 1000))
        with patch.object(mesh.np, 'diag', side_effect=AssertionError('allocated scale matrix')):
            with self.assertRaisesRegex(mesh.MeshDecodeError, 'dimensions'):
                mesh.load_mesh(path)
        make_glb(path, mode=5)
        with patch.object(mesh, '_MAX_CORNERS', 5), patch.object(mesh, '_accessor', side_effect=AssertionError):
            with self.assertRaisesRegex(mesh.MeshDecodeError, 'geometry'):
                mesh.load_mesh(path)
        make_glb(path, modify=lambda doc: doc['meshes'][0]['primitives'].extend(doc['meshes'][0]['primitives']))
        with patch.object(mesh, '_MAX_CORNERS', 6), self.assertRaisesRegex(mesh.MeshDecodeError, 'geometry'):
            mesh.load_mesh(path)

    def test_inventory_limits_include_report_and_directories(self):
        self.out.mkdir()
        (self.out / converter.REPORT).write_bytes(b'{}')
        (self.out / 'nested').mkdir()
        (self.out / 'nested/file').write_bytes(b'12')
        for key, value in [('MAX_BUNDLE_ENTRIES', 2), ('MAX_BUNDLE_DEPTH', 1),
                           ('MAX_ASSET_BYTES', 3), ('MAX_FILE_BYTES', 1)]:
            with self.subTest(key=key), patch.object(converter, key, value), self.assertRaises(ValueError):
                converter.inventory(self.out)
