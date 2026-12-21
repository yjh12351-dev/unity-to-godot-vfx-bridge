"""Offline Force Text and timing checks for the four CC0 Shuriken projects. No GPU claims."""
from pathlib import Path
import re
import sys
import tempfile
import unittest

from PIL import Image
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.unity_urp import parser_emitter as unity
from adapters.unity_urp.unity_yaml import parse_prefab
from core.transforms import curve
from core.validation import validate
from scripts.author_shuriken import build, NATIVE_CASES


class UniqueKeys(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise ValueError('Duplicate key in authored YAML')
        return result


def documents(path):
    text = path.read_text('utf8')
    text = re.sub(r'^%.*\n|^--- !u!\d+ &-?\d+', lambda m: '' if m[0].startswith('%') else '---', text, flags=re.M)
    return list(yaml.load_all(text, Loader=UniqueKeys))


class ShurikenExamples(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_portable_projects_and_stable_bytes(self):
        for name in NATIVE_CASES:
            with self.subTest(name=name):
                project = self.root / name
                prefab = build(name, project)
                self.assertEqual(prefab, project / unity.ASSETS / 'Effect.prefab')
                self.assertEqual(unity._manifest(project)['dependencies'][unity.PACKAGE], unity.URP)
                assets = prefab.parent
                for filename in (*unity.SCRIPTS, 'NativePlayback.cs', 'Light.shader'):
                    path = assets / 'Editor' / filename if filename in unity.SCRIPTS else assets / filename
                    self.assertEqual(path.read_text('utf8'), (unity.HERE / filename).read_text('utf8'))
                for path in assets.rglob('*'):
                    if path.is_file() and path.suffix != '.meta':
                        self.assertTrue(path.with_name(path.name + '.meta').is_file())
                    if path.suffix in ('.meta', '.mat', '.prefab'):
                        documents(path)
                snapshot = {p.relative_to(project): p.read_bytes() for p in project.rglob('*') if p.is_file()}
                other = self.root / 'repeat' / name
                build(name, other)
                self.assertEqual(snapshot, {p.relative_to(other): p.read_bytes() for p in other.rglob('*') if p.is_file()})

    def test_shuriken_modules_and_materials(self):
        for name in NATIVE_CASES:
            with self.subTest(name=name):
                prefab = build(name, self.root / name)
                docs = documents(prefab)
                systems = [d['ParticleSystem'] for d in docs if 'ParticleSystem' in d]
                self.assertEqual(len(systems), 2)
                self.assertEqual(sum('ParticleSystemRenderer' in d for d in docs), 2)
                for system in systems:
                    self.assertGreater(system['ShapeModule']['radius']['value'], 0)
                    self.assertEqual(system['EmissionModule']['m_BurstCount'], 1)
                    self.assertEqual(system['ColorModule']['gradient']['minMaxState'], 1)
                    self.assertEqual(system['looping'], 0)
                    self.assertEqual(system['simulationSpeed'], 1)
                    uv = system['UVModule']
                    if uv['enabled']:
                        self.assertEqual((uv['tilesX'], uv['tilesY'], uv['uvChannelMask']), (4, 1, 1))
                        self.assertEqual(uv['frameOverTime']['minMaxState'], 1)
                for mat in prefab.parent.glob('*.mat'):
                    props = documents(mat)[0]['Material']['m_SavedProperties']
                    floats = {k: v for row in props['m_Floats'] for k, v in row.items()}
                    expected_dst = 10 if mat.stem == 'SmokeMaterial' else 1
                    self.assertEqual((floats['_SrcBlend'], floats['_DstBlend'], floats['_ZWrite']), (5, expected_dst, 0))
                if (prefab.parent / 'spark_flipbook.png').is_file():
                    with Image.open(prefab.parent / 'spark_flipbook.png') as image:
                        self.assertEqual(image.mode, 'RGBA')
                        self.assertEqual(image.size, (128, 32))
                        frames = [image.getchannel('A').crop((x, 0, x+32, 32)) for x in range(0, 128, 32)]
                        self.assertEqual(len({frame.tobytes() for frame in frames}), 4)
                        for frame in frames:
                            self.assertEqual(frame.getextrema(), (0, 255))

    def test_staged_validation_and_sample_windows(self):
        for name in NATIVE_CASES:
            with self.subTest(name=name):
                prefab = build(name, self.root / name)
                bundle = self.root / 'staged' / name
                ir = parse_prefab(prefab, prefab.parents[1], asset_dir=bundle)
                self.assertFalse(validate(ir, root=bundle))
                self.assertEqual(ir['camera'], unity.SHURIKEN_CAMERA)
                self.assertEqual(ir['seed'], 5237)
                first, second = ir['layers']
                main, extra = first['emission'], second['emission']
                self.assertLessEqual(main['count'] + extra['capacity'], 128)
                self.assertTrue(main['play_on_awake'])
                self.assertFalse(second['sub_emitters'])
                if name == 'SmokeBurst_CC0':
                    self.assertFalse(first['sub_emitters'])
                    self.assertNotIn('parent', second)
                    self.assertTrue(extra['play_on_awake'])
                    self.assertEqual(first['appearance']['material']['blend'], 'alpha')
                    self.assertEqual((main['count'], extra['count']), (16, 16))
                    self.assertEqual((main['lifetime_s'], extra['lifetime_s']), (2.28, .95))
                    starts = [0, 0]
                elif name == 'SparkFlipbook_CC0':
                    event, = first['sub_emitters']
                    self.assertEqual((event['layer'], event['event'], event['count']), (second['id'], 'death', 1))
                    self.assertEqual(second['parent'], first['id'])
                    self.assertFalse(extra['play_on_awake'])
                    self.assertLessEqual(main['count'] * event['count'], extra['capacity'])
                    self.assertEqual((main['lifetime_s'], extra['lifetime_s']), (1.28, .9))
                    self.assertEqual(main['count'] * event['count'], 32)
                    self.assertLess(main['lifetime_s'], 1.6)
                    self.assertLess(1.6 - main['lifetime_s'], extra['lifetime_s'])
                    starts = [0, main['lifetime_s']]
                elif name == 'PlasmaRing_CC0':
                    self.assertFalse(first['sub_emitters'])
                    self.assertNotIn('parent', second)
                    self.assertTrue(extra['play_on_awake'])
                    self.assertEqual(first['shape']['kind'], 'circle')
                    self.assertEqual(second['shape']['mode'], 'burst_spread')
                    self.assertEqual(second['renderer']['kind'], 'stretched')
                    starts = [0, 0]
                elif name == 'ArcaneDissolve_CC0':
                    self.assertFalse(first['sub_emitters'])
                    self.assertNotIn('parent', second)
                    self.assertTrue(extra['play_on_awake'])
                    mat0 = first['appearance']['material']
                    self.assertEqual(mat0['pattern'], 'uberfxsg')
                    self.assertTrue({'texture', 'detail_noise', 'alpha_override', 'flow'} <= set(mat0))
                    self.assertEqual(mat0['parameters']['custom_data_dissolve'], 0.0)
                    self.assertEqual(mat0['parameters']['distortion_enabled'], 1.0)
                    starts = [0, 0]
                else:
                    self.fail(f'Unexpected native case: {name}')
                visible = set()
                for start, layer in zip(starts, ir['layers']):
                    emission, app = layer['emission'], layer['appearance']
                    self.assertEqual(emission['start_s'], 0)
                    self.assertEqual(emission['rate_per_s'], 0)
                    self.assertLess(start + emission['lifetime_s'], 2.8)
                    self.assertEqual(app['opacity'][-1], [1, 0])
                    self.assertNotEqual(app['color_keys'][0][1:], app['color_keys'][-1][1:])
                    mat = app['material']
                    if name in ('SmokeBurst_CC0', 'SparkFlipbook_CC0') and mat['blend'] == 'add':
                        self.assertTrue(mat['src_alpha'])
                        self.assertEqual(mat['atlas'], [4, 1])
                        self.assertEqual(mat['flipbook']['frame'], [[0, 0], [1, 1]])
                    samples = set()
                    for t in (.1, .3, .6, 1, 1.6):
                        age = (t - start) / emission['lifetime_s']
                        if 0 <= age < 1 and curve(app['opacity'], age) > .1 and curve(app['size'], age) > .1:
                            samples.add(t)
                    self.assertTrue(samples)
                    visible.update(samples)
                self.assertEqual(visible, {.1, .3, .6, 1, 1.6})


if __name__ == '__main__':
    unittest.main()
