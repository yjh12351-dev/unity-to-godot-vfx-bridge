"""Offline tests. All Unity YAML fixtures are synthetic. No editor or rendered evidence."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.unity_urp import parser_emitter as unity
from core.adapter_base import SAMPLES
from core.particles import compile_particles
from core.transforms import srgb_to_linear
from core.validation import validate
from scripts.author_examples import make


PREFAB = '''%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &1
GameObject:
  m_Name: Emitter
  m_IsActive: 1
--- !u!4 &2
Transform:
  m_GameObject: {fileID: 1}
  m_LocalPosition: {x: 1, y: 2, z: 3}
  m_LocalRotation: {x: 0.6, y: 0, z: 0, w: 0.8}
  m_LocalScale: {x: 1, y: 2, z: 1}
--- !u!198 &3
ParticleSystem:
  m_GameObject: {fileID: 1}
  lengthInSec: 2
  looping: 0
  randomSeed: 9
  autoRandomSeed: 0
  startDelay: {scalar: 0.1}
  InitialModule:
    startLifetime: {scalar: 1.25}
    startSpeed: {scalar: -2}
    startSize: {scalar: 3}
    size3D: 1
    startSizeY: {scalar: 4}
    startRotation: {scalar: 1.5707963267948966}
    startColor: {maxColor: {r: 1, g: 1, b: 1, a: 0.75}}
    gravityModifier: {scalar: 0.5}
  ShapeModule:
    enabled: 1
    type: 12
    radius: {value: 2, mode: 2, spread: 0.25, speed: {scalar: -0.5}}
  EmissionModule:
    enabled: 1
    rateOverTime: {scalar: 0}
    m_Bursts:
    - time: 0.2
      countCurve: {scalar: 12}
      cycleCount: 1
  SizeModule:
    enabled: 1
    curve:
      minMaxState: 1
      scalar: 2
      maxCurve:
        m_Curve:
        - {time: 0, value: 0}
        - {time: 0.5, value: 1}
        - {time: 1, value: 0.1}
  UVModule: {enabled: 1, tilesX: 2, tilesY: 3}
  CollisionModule: {enabled: 1}
  NoiseModule: {enabled: 1}
  ExternalForcesModule: {enabled: 1}
--- !u!199 &4
ParticleSystemRenderer:
  m_GameObject: {fileID: 1}
  m_RenderMode: 1
  m_LengthScale: 2
  m_VelocityScale: 0.2
  m_Pivot: {x: 0, y: 0.25, z: 1}
  m_SortingOrder: 3
  m_SortingFudge: 0.4
  m_Materials:
  - {fileID: 2100000, guid: GUID, type: 2}
'''
MAT = '''--- !u!21 &2100000
Material:
  m_SavedProperties:
    m_Floats:
    - _SrcBlend: 5
    - _DstBlend: 1
    - _ZWrite: 1
    m_Colors:
    - _BaseColor: {r: 1, g: 0.5, b: 0, a: 0.5}
    m_TexEnvs:
    - _BaseMap:
        m_Texture: {fileID: 2800000}
'''


class UnityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / 'unity'
        self.out = self.root / 'output'

    def fixture(self):
        prefab = self.root / 'Emitter.prefab'
        guid = '0' * 31 + '8'
        prefab.write_text(PREFAB.replace('GUID', guid), encoding='utf8')
        mat = self.root / 'Glow.mat'
        mat.write_text(MAT, encoding='utf8')
        mat.with_suffix('.mat.meta').write_text('guid: ' + guid, encoding='utf8')
        return prefab, mat

    def test_round_trip_both_profiles_and_prefab_references(self):
        for key in ('FlameCone_CC0', 'MagicRing_CC0'):
            with self.subTest(key=key):
                ir = make(key)
                project = unity.emit(ir, self.project)
                assets = project / 'Assets/Bridge'
                prefab = assets / 'Effect.prefab'
                for source in (project, project / 'recipe.json', prefab):
                    self.assertEqual(unity.parse(source), ir)
                self.assertEqual(json.loads((assets / 'particles.json').read_bytes()), compile_particles(ir))
                deps = json.loads((project / 'Packages/manifest.json').read_bytes())['dependencies']
                self.assertEqual(deps['com.unity.render-pipelines.universal'], '14.0.11')
                self.assertIn('m_ActiveColorSpace: 1', (project / 'ProjectSettings/ProjectSettings.asset').read_text())
                refs = re.findall(r'guid: ([0-9a-f]{32})', prefab.read_text())
                self.assertEqual(len(set(refs)), 3)
                for filename in ('NativePlayback.cs', 'Light.shader', 'particles.json'):
                    meta = (assets / (filename + '.meta')).read_text()
                    self.assertIn(re.search(r'guid: (\w+)', meta)[1], refs)
                self.assertFalse(any(project.rglob('*.png')))

    def test_static_render_contract(self):
        player = (unity.HERE / 'NativePlayback.cs').read_text('utf8')
        shader = (unity.HERE / 'Light.shader').read_text('utf8')
        editor = (unity.HERE / 'NativeCapture.cs').read_text('utf8')
        self.assertNotIn('Texture2D', player)
        for key in ('_Tint', '_Age', '_Phase', '_Seconds', '_Pattern'):
            self.assertIn(key, shader)
            self.assertIn(key, player)
        for operation in ('DrawMesh(', 'MaterialPropertyBlock', 'bounds.Encapsulate', 'elapsed >= p.life'):
            self.assertIn(operation, player)
        self.assertIn('ShaderErrors', editor)
        self.assertIn('player.Executions != 1', editor)
        self.assertIn(', '.join(map(str, SAMPLES)), editor)
        probe = (unity.HERE / 'NativeLayerProbe.cs').read_text('utf8')
        for operation in ('Simulate(', 'Views("ALL")', 'Views("L"', 'GetCurrentSize3D', 'Mathf.Sin(narrow)'):
            self.assertIn(operation, probe)

    def test_reject_changed_births_and_prefab(self):
        ir = make('MagicRing_CC0')
        unity.emit(ir, self.project)
        path = self.project / 'Assets/Bridge/particles.json'
        data = json.loads(path.read_bytes())
        data['particles'][0]['life'] *= 2
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'diverged'):
            unity.parse(self.project)
        unity.emit(ir, self.project)
        path.with_name('Effect.prefab').write_text('invalid')
        with self.assertRaisesRegex(ValueError, 'prefab'):
            unity.parse(self.project)

    def test_shuriken_material_motion_and_losses(self):
        prefab, mat = self.fixture()
        self.assertEqual(unity.parse_material(mat)['textures'], ['_BaseMap'])
        ir = unity.parse(prefab)
        self.assertEqual(unity.parse(self.root), ir)
        self.assertTrue(validate(ir, require_complete=False))
        layer = ir['layers'][0]
        self.assertEqual(layer['origin_m'], [1,2,-3])
        self.assertEqual(layer['rotation_xyzw'], [-.6,0,0,.8])
        self.assertAlmostEqual(layer['initial_euler_deg'][2], 90)
        shape, emission = layer['shape'], layer['emission']
        self.assertEqual((shape['kind'], shape['mode'], shape['cycles_per_s']), ('edge', 'ping_pong', -.5))
        self.assertEqual((emission['count'], emission['speed_mps'], emission['span_s']), (12, -2, 0))
        self.assertAlmostEqual(emission['start_s'], .3)
        self.assertAlmostEqual(emission['acceleration_mps2'][1], -4.905)
        app = layer['appearance']
        self.assertEqual(app['material']['blend'], 'add')
        self.assertEqual(app['material']['atlas'], [2,3])
        self.assertEqual(app['size'], [[0,0],[.5,2],[1,.2]])
        self.assertEqual(app['size_m'], [3,4])
        self.assertEqual(app['opacity'][0][1], .375)
        self.assertAlmostEqual(app['color_linear'][1], srgb_to_linear(.5))
        render = layer['renderer']
        self.assertEqual(render['pivot'], [0,.25,-1])
        self.assertEqual(render['velocity_scale_s'], .2)
        self.assertTrue(render['depth_write'])
        self.assertEqual({c['kind'] for c in ir['runtime_contracts']},
                         {'external_resource','collider','force_field'})
        self.assertIn('NoiseModule', ir['source']['mapped_modules']['layer_0'])
        self.assertEqual(layer['motion']['gravity_modifier'], .5)
        self.assertIn('flipbook', app['material'])
        with self.assertRaisesRegex(ValueError, 'Unresolved runtime contracts'):
            unity.emit(unity.parse(prefab, strict=True), self.project)
        self.assertFalse(self.project.exists())

    def test_shape_codes_and_continuous_emission(self):
        prefab, _ = self.fixture()
        source = prefab.read_text().replace('rateOverTime: {scalar: 0}', 'rateOverTime: {scalar: 6}')
        for code, kind in ((0, 'sphere'), (1, 'sphere'), (2, 'hemisphere'), (3, 'hemisphere'),
                           (4, 'cone'), (5, 'box'), (6, 'mesh'), (7, 'cone'), (8, 'cone'),
                           (9, 'cone'), (10, 'circle'), (11, 'circle'), (12, 'edge'),
                           (13, 'mesh'), (14, 'mesh'), (15, 'box'), (16, 'box'), (17, 'point'),
                           (18, 'point'), (19, 'point'), (20, 'point'), (99, 'point')):
            with self.subTest(code=code):
                prefab.write_text(source.replace('type: 12', f'type: {code}'))
                ir = unity.parse(prefab)
                layer = ir['layers'][0]
                self.assertEqual(layer['shape']['kind'], kind)
                self.assertEqual(layer['emission']['count'], 24)
                if code in (7, 8, 9, 15, 16, 17, 18, 19, 20, 99):
                    self.assertTrue(any('Unsupported shape' in x['detail'] or 'sampling' in x['detail']
                                        for x in ir['runtime_contracts']))
                if code in (6, 13, 14):
                    self.assertIn('target_mesh', {x['kind'] for x in ir['runtime_contracts']})

    def test_missing_mesh_and_material_are_explicit(self):
        prefab, mat = self.fixture()
        mat.unlink()
        prefab.write_text(prefab.read_text().replace('type: 12', 'type: 6').replace('m_RenderMode: 1', 'm_RenderMode: 4'))
        ir = unity.parse(prefab)
        self.assertEqual(ir['layers'][0]['shape']['kind'], 'mesh')
        self.assertIn('target_mesh', {c['kind'] for c in ir['runtime_contracts']})
        self.assertTrue(any('Unresolved' in c['detail'] for c in ir['runtime_contracts']))

    def test_workspace_override_and_portable_fallback(self):
        custom = self.root / 'private space'
        with patch.dict(os.environ, UNITY_WORK_ROOT=str(custom)):
            self.assertEqual(unity._workspace().parent, custom.resolve())
        with patch.dict(os.environ, UNITY_WORK_ROOT=''), patch.object(tempfile, 'gettempdir', return_value=str(self.root)):
            self.assertEqual(unity._workspace().parent, self.root.resolve())

    def test_static_urp_macro_and_entry_points(self):
        shader = (unity.HERE / 'Light.shader').read_text('utf8')
        include = f'#include "Packages/{unity.PACKAGE}/ShaderLibrary/Core.hlsl"'
        self.assertTrue(shader.index(include) < shader.index('CBUFFER_START(UnityPerMaterial)')
                        < shader.index('CBUFFER_END') < shader.index('TransformObjectToHClip('))
        self.assertIn('"RenderPipeline"="UniversalPipeline"', shader)
        for stage, target in [('vertex', 'SV_POSITION'), ('fragment', 'SV_Target')]:
            entry = re.search(r'#pragma\s+' + stage + r'\s+(\w+)', shader)[1]
            self.assertRegex(shader, r'\b' + entry + r'\s*\(')
            self.assertIn(target, shader)
        self.assertRegex(shader, r'Cull\s+Off\s+ZWrite\s+Off\s+Blend\s+One\s+One')

    def test_no_editor_does_not_create_output(self):
        with patch.dict(os.environ, UNITY_EDITOR=''), patch.object(unity, 'run_case') as runner:
            with self.assertRaisesRegex(FileNotFoundError, 'UNITY_EDITOR'):
                unity.capture(self.project, self.out, 1)
            runner.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_watchdog_is_per_case_and_keeps_output_private(self):
        unity.emit(make('FlameCone_CC0'), self.project)
        # No process is started. Inject a timeout before the launcher could open any logs.
        with patch.dict(os.environ, UNITY_EDITOR=sys.executable), patch.object(unity, '_workspace', return_value=self.root / 'work'), \
                patch.object(unity, 'run_case', side_effect=TimeoutError) as runner:
            with self.assertRaises(TimeoutError):
                unity.capture(self.project, self.out, .25)
            runner.assert_called_once()
            args, kwargs = runner.call_args
            self.assertNotIn('-nographics', args[0])
            self.assertIn('Bridge.NativeCapture.Run', args[0])
            self.assertEqual(kwargs['timeout_s'], .25)
            self.assertEqual(Path(kwargs['env']['TEMP']).resolve(), (self.root / 'work').resolve())
        self.assertFalse(self.out.exists())
        self.assertTrue((self.project / 'recipe.json').is_file())


if __name__ == '__main__':
    unittest.main()
