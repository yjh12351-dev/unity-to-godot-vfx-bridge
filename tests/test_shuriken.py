"""Offline synthetic Force Text fixtures. No editor or rendering claims."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.unity_urp.unity_yaml import parse_material, parse_prefab
from adapters.unity_urp.shuriken_curves import bounds, curve
from core.validation import validate


PREFAB = '''%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &1
GameObject:
  m_Name: PrivateObject
  m_IsActive: 1
--- !u!4 &2
Transform:
  m_GameObject: {fileID: 1}
  m_LocalPosition: {x: 1, y: 0, z: 2}
  m_Father: {fileID: 0}
--- !u!198 &3
ParticleSystem:
  m_GameObject: {fileID: 1}
  randomSeed: 71
  autoRandomSeed: 0
  moveWithTransform: 0
  lengthInSec: 3
  startDelay: {scalar: 0.125}
  InitialModule:
    enabled: 1
    startSpeed: {minMaxState: 3, minScalar: -2, scalar: 3}
    startLifetime: {minMaxState: 3, minScalar: 1, scalar: 2}
    startSize: {minMaxState: 3, minScalar: 0.1, scalar: 0.3}
    gravityModifier: {scalar: 0.25}
    startColor: {minMaxState: 0, maxColor: {rgba: 4294967295}}
  EmissionModule:
    enabled: 1
    rateOverTime: {scalar: 0}
    m_Bursts:
    - {time: 0.25, countCurve: {scalar: 4}, cycleCount: 2, repeatInterval: 0.5, probability: 1}
  ShapeModule:
    enabled: 1
    type: 5
    m_Position: {x: 1, y: 2, z: 3}
    m_Rotation: {x: 10, y: 20, z: 30}
    m_Scale: {x: 3, y: 4, z: 5}
  VelocityModule:
    enabled: 1
    inWorldSpace: 1
    x: {scalar: 3}
    z:
      minMaxState: 1
      scalar: 4
      maxCurve:
        m_Curve:
        - {time: 0, value: 0, outSlope: 0}
        - {time: 1, value: 1, inSlope: 0}
    orbitalX: {scalar: 2}
    orbitalOffsetZ: {scalar: 5}
    radial: {scalar: 2}
  ClampVelocityModule:
    enabled: 1
    magnitude: {scalar: 5}
    dampen: 0.4
    drag: {scalar: 0.75}
  ForceModule: {enabled: 1, z: {scalar: 5}, inWorldSpace: 0}
  RotationModule: {enabled: 1, separateAxes: 1, x: {scalar: 1}, y: {scalar: 2}, curve: {scalar: 3}}
  NoiseModule: {enabled: 1, strength: {scalar: 2}, frequency: 0.25, scrollSpeed: {scalar: -1}}
  ColorModule:
    enabled: 1
    gradient:
      minMaxState: 1
      maxGradient:
        m_NumColorKeys: 2
        m_NumAlphaKeys: 2
        key0: {r: 1, g: 0, b: 0, a: 1}
        key1: {r: 0, g: 1, b: 0, a: 0}
        ctime0: 0
        ctime1: 65535
        atime0: 0
        atime1: 32768
  UVModule:
    enabled: 1
    numTilesX: 4
    numTilesY: 2
    cycles: 2
    startFrame: {scalar: 0.25}
    frameOverTime: {minMaxState: 1, scalar: 1, maxCurve: {m_Curve: [{time: 0, value: 0}, {time: 1, value: 1}]}}
--- !u!199 &4
ParticleSystemRenderer:
  m_GameObject: {fileID: 1}
  m_RenderMode: 2
  m_Materials:
  - {fileID: 2100000, guid: 00000000000000000000000000000001, type: 2}
'''

MATERIAL = '''--- !u!21 &2100000
Material:
  m_Shader: {fileID: 10753, guid: 0000000000000000f000000000000000, type: 0}
  m_SavedProperties:
    m_Floats:
    - _SrcBlend: 5
    - _DstBlend: 1
    - _ScrollX: 0.25
    - _Dissolve: 0.2
    m_Colors:
    - _BaseColor: {r: 1, g: 1, b: 1, a: 0.5}
    m_TexEnvs:
    - _BaseMap:
        m_Texture: {fileID: 2800000, guid: 00000000000000000000000000000002, type: 3}
        m_Scale: {x: 2, y: 3}
        m_Offset: {x: 0.5, y: 0.125}
'''

CHILD = '''--- !u!1 &5
GameObject: {m_IsActive: 1}
--- !u!4 &6
Transform:
  m_GameObject: {fileID: 5}
  m_LocalPosition: {x: 0, y: 1, z: 1}
  m_LocalScale: {x: 2, y: 2, z: 2}
  m_LocalRotation: {x: 0, y: 0, z: 1, w: 0}
  m_Father: {fileID: 2}
--- !u!1 &7
GameObject: {m_IsActive: 1}
--- !u!4 &8
Transform:
  m_GameObject: {fileID: 7}
  m_LocalPosition: {x: 1, y: 0, z: 1}
  m_Father: {fileID: 6}
--- !u!198 &9
ParticleSystem:
  m_GameObject: {fileID: 7}
  playOnAwake: 0
  EmissionModule: {enabled: 1, m_Bursts: [{time: 0, countCurve: {scalar: 6}}]}
--- !u!199 &10
ParticleSystemRenderer:
  m_GameObject: {fileID: 7}
  m_RenderMode: 4
  m_Mesh: {fileID: 10202, guid: 0000000000000000e000000000000000, type: 0}
  m_Materials:
  - {fileID: 2100000, guid: 00000000000000000000000000000001, type: 2}
'''


class ShurikenTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'Assets'
        self.out = self.root.parent / 'Bundle'
        self.prefab = self.root / 'Nested' / 'PrivateObject.prefab'
        self.prefab.parent.mkdir(parents=True)
        self.prefab.write_text(PREFAB, encoding='utf8')
        self.mat = self.root / 'PrivateMaterial.mat'
        self.mat.write_text(MATERIAL, encoding='utf8')
        self.mat.with_suffix('.mat.meta').write_text('guid: ' + '0'*31 + '1')
        self.texture = self.image('tga')

    def image(self, ext):
        path = self.root / ('PrivateTexture.'+ext)
        image = Image.new('RGB', (4, 2), (12, 13, 14))
        image.putpixel((0, 0), (200, 100, 50))
        image.save(path)
        path.with_suffix(path.suffix+'.meta').write_text('guid: ' + '0'*31 + '2\nTextureImporter:\n  sRGBTexture: 0\n')
        return path

    def test_motion_color_sheet_and_timing(self):
        ir = parse_prefab(self.prefab, self.root)
        self.assertFalse(ir['runtime_contracts'])
        self.assertFalse(self.out.exists())
        self.assertEqual(ir['source']['prefab_sha256'], sha256(self.prefab.read_bytes()).hexdigest())
        self.assertIn('ClampVelocityModule', ir['source']['mapped_modules']['layer_0'])
        self.assertNotIn('Private', json.dumps(ir))
        self.assertNotIn(str(self.root), json.dumps(ir))
        layer = ir['layers'][0]
        m = layer['motion']
        self.assertEqual(m['linear_mps'], [3, 0, 0])
        self.assertEqual(m['orbital_rad_s'], [-2, 0, 0])
        self.assertEqual(m['orbital_offset_m'], [0, 0, -5])
        self.assertEqual(m['velocity_space'], 'world')
        self.assertEqual(m['force_mps2'], [0, 0, -5])
        self.assertEqual(m['angular_rad_s'], [-1, -2, 3])
        self.assertEqual(m['limit_mps'], 5)
        self.assertEqual(m['noise_strength'], [2, 2, 2])
        self.assertEqual(dict(m['curves']['linear_z'])[0.25], -0.625)
        self.assertEqual(layer['renderer']['alignment'], 'horizontal')
        self.assertEqual(layer['shape']['rotation_deg'], [-10, -20, 30])
        self.assertEqual(layer['shape']['offset_m'], [1, 2, -3])
        self.assertEqual(layer['shape']['box_size_m'], [3, 4, 5])
        e = layer['emission']
        self.assertEqual(e['acceleration_mps2'], [0, -9.81*0.25, 0])
        self.assertEqual(e['simulation_space'], 'world')
        self.assertEqual(e['speed_min_mps'], -2)
        self.assertEqual(e['lifetime_min_s'], 1)
        self.assertEqual((e['start_s'], e['span_s'], e['count']), (.375, .5, 8))
        self.assertEqual(e['bursts'], [dict(time_s=.25, count=4), dict(time_s=.75, count=4)])
        a = layer['appearance']
        self.assertEqual(a['size_min_m'], [.1, .1])
        self.assertEqual(a['color_keys'], [[0, 1, 0, 0], [1, 0, 1, 0]])
        self.assertEqual(a['opacity'], [[0, .5], [32768/65535, 0], [1, 0]])
        mat = a['material']
        self.assertEqual(mat['atlas'], [4, 2])
        self.assertEqual(mat['flipbook'], dict(cycles=2, start=.25, frame=[[0, 0], [1, 1]]))
        self.assertEqual(mat['uv_scale'], [2, 3])
        self.assertEqual(mat['uv_offset'], [.5, .125])
        self.assertTrue(mat['src_alpha'])
        self.assertEqual(parse_material(self.mat)['textures'], ['_BaseMap'])

    def test_randomized_curve_modes_match_unity_and_block_lossy_consumers(self):
        losses = []
        value = {
            'minMaxState': 2,
            'maxCurve': {'m_Curve': [{'time': 0, 'value': 1}, {'time': 1, 'value': 3}]},
        }
        decoded = curve(value, lambda detail, kind=None: losses.append((detail, kind)), 'Speed')
        self.assertEqual(decoded, [[0, 1.0], [1, 3.0]])
        self.assertTrue(any('randomized curves' in detail and kind == 'unsupported_module'
                            for detail, kind in losses))
        losses.clear()
        self.assertEqual(bounds({'minMaxState': 3, 'minScalar': .25, 'scalar': .75}, 1,
                                lambda detail, kind=None: losses.append((detail, kind)), 'Lifetime'),
                         (.25, .75))
        self.assertFalse(losses)


    def test_image_staging_and_reuse(self):
        for ext in ('tga', 'png', 'jpg'):
            with self.subTest(ext=ext):
                self.texture.with_suffix(self.texture.suffix+'.meta').unlink()
                self.texture = self.image(ext)
                ir = parse_prefab(self.prefab)
                self.assertEqual(ir, parse_prefab(self.prefab, asset_dir=self.out))
                self.assertEqual(ir, parse_prefab(self.prefab, asset_dir=self.out))
                validate(ir, root=self.out)
                resource, = ir['resources']
                self.assertEqual(resource['encoding'], 'linear')
                path = self.out / resource['uri']
                digest = sha256(path.read_bytes()).hexdigest()
                self.assertEqual(resource['id'], 'asset_'+digest)
                self.assertEqual(resource['uri'], f'assets/{digest}.' + ('jpg' if ext == 'jpg' else 'png'))
                if ext == 'tga':
                    with Image.open(path) as image:
                        self.assertEqual(image.getpixel((0, 0)), (200, 100, 50, 255))
                else:
                    self.assertEqual(path.read_bytes(), self.texture.read_bytes())
                path.write_bytes(b'conflict')
                with self.assertRaisesRegex(ValueError, 'conflicting'):
                    parse_prefab(self.prefab, asset_dir=self.out)
                path.unlink()

    def test_nested_transform_and_sub_emitters(self):
        for key in ('subEmitters', 'm_Emitters', 'subEmitters:\n      m_Emitters'):
            event = '  SubModule:\n    enabled: 1\n    '+key+':\n      - {subEmitter: {fileID: 9}, type: 2, emitProbability: 0.5}\n'
            self.prefab.write_text(PREFAB.replace('--- !u!199', event+'--- !u!199')+CHILD)
            ir = parse_prefab(self.prefab)
            self.assertFalse(ir['runtime_contracts'])
            self.assertEqual(len(ir['resources']), 1)
            first, child = ir['layers']
            self.assertEqual(child['parent'], first['id'])
            self.assertEqual(child['origin_m'], [-2, 1, -3])
            self.assertEqual(child['scale'], [2, 2, 2])
            self.assertEqual(child['renderer']['builtin_mesh'], 'cube')
            self.assertEqual(first['sub_emitters'], [dict(layer='layer_1', event='death', count=6, probability=.5)])

    def test_invalid_material_and_shear_block(self):
        self.mat.write_bytes(b'\xff\xfe')
        child = CHILD.replace('x: 2, y: 2, z: 2', 'x: 2, y: 3, z: 2').replace(
            '  m_LocalPosition: {x: 1, y: 0, z: 1}',
            '  m_LocalPosition: {x: 1, y: 0, z: 1}\n  m_LocalRotation: {x: 0, y: 0, z: 0.6, w: 0.8}')
        self.prefab.write_text(PREFAB+child)
        ir = parse_prefab(self.prefab)
        self.assertEqual({row['kind'] for row in ir['runtime_contracts']},
                         {'external_resource', 'orientation_probe', 'driver'})
        self.assertTrue(any('external start' in row['detail'] for row in ir['runtime_contracts']))

    def test_shader_graph_and_extra_material_inputs(self):
        shader = self.root / 'Private.shadergraph'
        shader.write_text('{}')
        shader.with_suffix('.shadergraph.meta').write_text('guid: '+'a'*32)
        self.mat.write_text(MATERIAL.replace('0000000000000000f000000000000000', 'a'*32)
                            + '    - _MaskMap:\n        m_Texture: {fileID: 2800000}\n')
        ir = parse_prefab(self.prefab)
        self.assertTrue(any('ShaderGraph' in gap['detail'] for gap in ir['runtime_contracts']))
        self.assertTrue(any('Additional' in gap['detail'] for gap in ir['runtime_contracts']))
        self.assertEqual(len(ir['resources']), 1)

    def test_invalid_external_mesh_does_not_stage(self):
        path = self.root / 'Private.obj'
        path.write_text('invalid mesh')
        path.with_suffix('.obj.meta').write_text('guid: '+'a'*32)
        renderer = '  m_RenderMode: 4\n  m_Mesh: {fileID: 4300000, guid: '+ 'a'*32 +', type: 3}'
        self.prefab.write_text(PREFAB.replace('  m_RenderMode: 2', renderer))
        ir = parse_prefab(self.prefab, asset_dir=self.out)
        self.assertEqual({row['kind'] for row in ir['runtime_contracts']}, {'target_mesh'})
        self.assertEqual([row['kind'] for row in ir['resources']], ['texture'])
        self.assertFalse(list(self.out.rglob('*.obj')))

    def test_unsafe_paths_and_ambiguous_guid(self):
        with self.assertRaises(ValueError):
            parse_prefab(self.prefab, self.out)
        self.image('png')
        with self.assertRaisesRegex(ValueError, 'Ambiguous asset GUID') as caught:
            parse_prefab(self.prefab)
        self.assertIn('PrivateTexture.png.meta, PrivateTexture.tga.meta', str(caught.exception))
        self.assertNotIn(str(self.root), str(caught.exception))

    def test_unrelated_conflicted_metadata_does_not_change_prefab(self):
        expected = parse_prefab(self.prefab)
        folder = self.root / 'Unused'
        folder.mkdir()
        (folder / 'Conflict.asset.meta').write_text(
            '<<<<<<< left\nguid: ' + 'a'*32 + '\n=======\nguid: ' + 'b'*32 + '\n>>>>>>> right\n')
        for key in ('One', 'Two'):
            (folder / (key + '.asset.meta')).write_text('guid: ' + 'd'*32)
        self.assertEqual(parse_prefab(self.prefab), expected)

    def test_referenced_conflict_includes_only_relative_metadata_paths(self):
        guid = '0'*31 + '2'
        meta = self.root / 'Nested' / 'Bad.tga.meta'
        for other in ('b'*32, guid):
            with self.subTest(other=other):
                meta.write_text('guid: ' + other + '\nguid: ' + guid + '\n')
                with self.assertRaisesRegex(ValueError, 'Ambiguous asset GUID') as caught:
                    parse_prefab(self.prefab)
                self.assertEqual(str(caught.exception),
                                 f'Ambiguous asset GUID {guid} in Nested/Bad.tga.meta, PrivateTexture.tga.meta')
        meta.unlink()
        mat = self.mat.with_suffix('.mat.meta')
        mat.write_text(mat.read_text() + '\nguid: ' + 'a'*32)
        with self.assertRaisesRegex(ValueError, 'Ambiguous asset GUID .* in PrivateMaterial.mat.meta'):
            parse_prefab(self.prefab)

    def test_symlink(self):
        alias = self.root / 'alias.prefab'
        try:
            alias.symlink_to(self.prefab)
        except OSError:
            self.skipTest('Symlink creation unavailable')
        with self.assertRaisesRegex(ValueError, 'Symlink'):
            parse_prefab(alias)
        alias.unlink()
        self.out.mkdir()
        (self.out / 'assets').symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'Symlink|Unresolved asset'):
            parse_prefab(self.prefab, asset_dir=self.out)
        self.assertFalse(list(self.root.glob('*.png')))

    def test_unresolved_inputs_block(self):
        self.texture.write_bytes(b'invalid')
        self.prefab.write_text(PREFAB.replace('  NoiseModule:', '  TrailModule: {enabled: 1}\n  NoiseModule:')+
                               '--- !u!114 &99\nMonoBehaviour: {m_Enabled: 1}\n')
        ir = parse_prefab(self.prefab, asset_dir=self.out, strict=True)
        self.assertFalse(ir['resources'])
        self.assertEqual({c['kind'] for c in ir['runtime_contracts']}, {'external_resource', 'driver', 'unsupported_module'})
        self.prefab.write_text('--- !u!2083052967 &1\nVisualEffect: {m_Enabled: 1}\n')
        with self.assertRaisesRegex(ValueError, 'VFX Graph'):
            parse_prefab(self.prefab)


if __name__ == '__main__':
    unittest.main()
