"""Regression checks for portable and directly editable native particles."""
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from unittest.mock import Mock

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.godot4.native_emitter import _shape, emit_native
from tests.test_core import make_ir, make_layer


class NativeEmitterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bundle = self.root / 'nested'
        (self.bundle / 'assets').mkdir(parents=True)

    def asset(self, path, kind):
        return dict(id=kind, kind=kind, uri='assets/' + path.name, encoding='srgb',
                    sha256=sha256(path.read_bytes()).hexdigest())

    def test_capture_visibility_bound_checks_acceleration_apex(self):
        script = (ROOT / 'adapters/godot4/capture_godot_vfx.gd').read_text('utf8')
        self.assertIn('var apex: float = -velocity[axis] / gravity[axis]', script)
        self.assertIn('ages.append(apex)', script)
        self.assertIn('var size_scale: float = 1.0', script)
        self.assertIn('var half_width: float', script)
        self.assertIn('var half_height: float', script)
        self.assertIn('var pivot_z: float = abs(float(p.pivot[2]))', script)
        self.assertIn('size_scale = maxf(size_scale, abs(float(key.v)))', script)

    def fixture(self):
        texture = self.bundle / 'assets/grid.png'
        Image.new('RGBA', (32, 16), (255, 120, 10, 190)).save(texture)
        mesh = self.bundle / 'assets/triangle.obj'
        mesh.write_text('v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n', encoding='ascii')
        layers = []
        for i, blend in enumerate(('alpha', 'premultiplied', 'add', 'multiply')):
            layer = make_layer(id='L'+str(i), shape=dict(kind=('cone', 'sphere', 'circle', 'box')[i],
                               box_size_m=[1, 2, 1], angle_deg=25), emission=dict(count=4, speed_mps=1),
                               rotation_xyzw=[.5]*4, scale=[1, 2, 3])
            layer['appearance'].update(color_linear=[1, .5, .1], size=[[0, 1], [.2, 2], [1, 0]],
                                       opacity=[[0, 1], [1, .2]], color_keys=[[0, 1, 1, 1], [.5, 2, .2, .5], [1, 1, .5, 1]])
            layer['appearance']['material'].update(texture='texture', atlas=[2, 2], uv_scroll=[.1, .2],
                flipbook=dict(start=.25, cycles=2, frame=[[0, 0], [1, 1]]), blend=blend)
            layer.update(motion=dict(linear_mps=[.2, 1, 0], orbital_rad_s=[0, 0, 1], gravity_modifier=.1,
                                     force_mps2=[0, .2, 0], noise_strength=[0, .5, 0],
                                     curves={'radial': [[0, -1], [1, 1]]}))
            layers.append(layer)
        layers[0]['sub_emitters'] = [dict(event='birth', layer='L1', count=2)]
        layers[0]['renderer'].update(kind='stretched', length_scale=1, velocity_scale_s=.2)
        layers[1].update(parent='L0')
        layers[1]['emission'].update(capacity=8)
        layers[2]['emission'].update(delay_s=.1, start_s=.1, duration_s=1, rate_per_s=5, count=7,
                                     bursts=[dict(time_s=.5, count=2)])
        layers[3]['renderer'].update(kind='mesh', mesh='mesh')
        return make_ir(layers=list(reversed(layers)), resources=[self.asset(texture, 'texture'), self.asset(mesh, 'mesh')])

    def test_full_sphere_pairs_each_spawn_with_its_outward_normal(self):
        for thickness in (0, .5, 1):
            with self.subTest(thickness=thickness):
                scene, props, notes = Mock(), {}, []
                shape = dict(kind='sphere', radius_m=2, radius_thickness=thickness, arc_deg=360,
                             forward_z=-1, mode='random', rotation_deg=[10, 25, -45])
                _shape(scene, shape, props, notes.append)
                self.assertEqual((props['emission_shape'], props['spread'], props['emission_point_count']), (5, 0, 256))
                points, normals = [call.args[0] for call in scene.points.call_args_list]
                radii = np.linalg.norm(points, axis=1)
                self.assertEqual(points.shape, (256, 3))
                self.assertTrue(np.all((radii >= 2 * (1-thickness) - 1e-6) & (radii <= 2.000001)))
                np.testing.assert_allclose(points, normals * radii[:, None], atol=1e-6)
                self.assertIn('directed spawn points', notes[0])

    def test_hierarchy_and_resources(self):
        ir = self.fixture()
        report = emit_native(ir, self.bundle)
        self.assertEqual(report['nodes']['L1'], 'L0/L1')
        self.assertFalse(report['contracts'])
        text = (self.bundle / 'effect.tscn').read_text('utf8')
        self.assertNotIn('res://', text)
        for flag in ['fixed_fps = 60', 'use_fixed_seed = true', 'seed = 42', 'interpolate = false']:
            self.assertEqual(text.count(flag), 4)
        self.assertIn('sub_emitter = NodePath("L1")', text)
        self.assertIn('sub_emitter_mode = 4', text)
        self.assertIn('scale_over_velocity_curve = SubResource', text)
        self.assertIn('path="assets/mesh.obj"', text)
        self.assertIn('emission_schedule.gd', text)
        self.assertNotIn('project.godot', [p.name for p in self.bundle.iterdir()])
        before = {p: p.read_bytes() for p in self.bundle.rglob('*') if p.is_file()}
        self.assertEqual(report, emit_native(ir, self.bundle))
        self.assertEqual(before, {p: p.read_bytes() for p in self.bundle.rglob('*') if p.is_file()})

    def test_visibility_aabb_covers_transformed_and_moving_particles(self):
        layer = make_layer(id='Far', origin_m=[250, 0, 0], scale=[2, 3, 4],
                           shape={'kind': 'box', 'box_size_m': [8, 6, 4]},
                           emission={'speed_mps': 12, 'lifetime_s': 3})
        layer['motion'] = {'force_mps2': [0, 20, 0]}
        emit_native(make_ir(layers=[layer]), self.bundle)
        text = (self.bundle / 'effect.tscn').read_text('utf8')
        line = next(row for row in text.splitlines() if row.startswith('visibility_aabb = '))
        self.assertNotIn('AABB(-100, -100, -100, 200, 200, 200)', line)
        values = [float(value) for value in line.split('(', 1)[1].rstrip(')').split(', ')]
        self.assertLess(values[0], 0)
        self.assertGreater(values[0] + values[3], 0)
        self.assertGreater(values[3], 8)

        a = make_layer(id='A', emission=dict(rate_per_s=5, lifetime_s=2, duration_s=1, count=5, loop=True),
                       sub_emitters=[dict(layer='B', event='death', inherit_velocity=True)])
        b = make_layer(id='B')
        c = make_layer(id='C', emission=dict(count=3, span_s=.5))
        emit_native(make_ir(layers=[a, b, c]), self.bundle)
        text = (self.bundle / 'effect.tscn').read_text('utf8')
        self.assertIn('amount = 10', text)
        self.assertIn('explosiveness = 0.25', text)
        self.assertIn('sub_emitter = NodePath("../B")', text)
        self.assertIn('sub_emitter_mode = 2', text)
        self.assertIn('sub_emitter_keep_velocity = true', text)
        self.assertNotIn('script =', text)

    def test_delayed_burst_and_full_seed(self):
        layer = make_layer(emission=dict(start_s=.35, delay_s=.1, bursts=[dict(time_s=.25, count=1)]))
        emit_native(make_ir(seed=2147483647, layers=[layer]), self.bundle)
        text = (self.bundle / 'effect.tscn').read_text('utf8')
        self.assertIn('seed = 2147483647', text)
        self.assertIn('delay_seconds = 0.35', text)
        self.assertIn('emitting = false', text)
        self.assertNotIn('burst_times =', text)

    def test_unsupported_or_missing_inputs(self):
        a = make_layer(id='A', sub_emitters=[dict(layer='B', event='trigger')])
        b = make_layer(id='B')
        report = emit_native(make_ir(layers=[a, b]), self.bundle, strict=True)
        self.assertEqual(report['contracts'][0]['kind'], 'collider')
        self.assertFalse((self.bundle / 'effect.tscn').exists())
        rel = emit_native(make_ir(layers=[a, b]), self.bundle)
        self.assertFalse(rel['contracts'])
        self.assertTrue((self.bundle / 'effect.tscn').is_file())
        ir = self.fixture()
        (self.bundle / 'assets/grid.png').unlink()
        with self.assertRaises(ValueError):
            emit_native(ir, self.bundle)

    @unittest.skipUnless(os.environ.get('GODOT_BIN'), 'Set GODOT_BIN for headless Godot resource checks')
    def test_godot_instantiates_and_samples(self):
        ir = self.fixture()
        ir['layers'].append(make_layer(id='Delayed', emission=dict(start_s=.25)))
        emit_native(ir, self.bundle)
        (self.root / 'project.godot').write_text('config_version=5\n[application]\nconfig/name="Particles"\n', encoding='utf8')
        (self.root / 'check.gd').write_text('''extends SceneTree
func _init():
    var scene = load("res://nested/effect.tscn").instantiate()
    root.add_child(scene)
    for key in ["L0", "L0/L1", "L2", "L3"]:
        var n = scene.get_node(key)
        var p = n.process_material
        assert(n is GPUParticles3D and p is ParticleProcessMaterial)
        assert(n.use_fixed_seed and n.seed == 42 and n.fixed_fps == 60 and not n.interpolate)
        assert(n.quaternion.is_equal_approx(Quaternion(0.5,0.5,0.5,0.5)))
        assert(n.scale.is_equal_approx(Vector3(1,2,3)))
        assert(n.draw_pass_1 is ArrayMesh if key == "L3" else n.draw_pass_1 is QuadMesh)
        assert(n.material_override.get_shader_parameter("main_texture") is CompressedTexture2D)
        assert(n.material_override.shader.get_shader_uniform_list().size() > 10)
        assert(is_equal_approx(p.scale_curve.curve.sample(0.6), 1.0))
        assert(is_equal_approx(p.scale_curve.curve.get_point_right_tangent(1), -2.5))
        assert(is_equal_approx(p.anim_offset_curve.curve.sample(0.5), 0.5))
        assert(is_equal_approx(p.radial_velocity_curve.curve.sample(0.25), -0.5))
        assert(p.color_ramp.gradient.sample(0.25).is_equal_approx(Color(1.5,0.3,0.075,0.8)))
    var a = scene.get_node("L0")
    assert(a.get_node(a.sub_emitter) == scene.get_node("L0/L1"))
    assert(a.process_material.sub_emitter_mode == 4 and a.process_material.sub_emitter_amount_at_start == 2)
    assert(a.process_material.gravity.is_equal_approx(Vector3(-0.981,0.2,0)))
    assert(a.process_material.emission_point_texture.get_width() == 256)
    assert(a.process_material.scale_over_velocity_curve is CurveXYZTexture)
    var delayed = scene.get_node("Delayed")
    delayed.start_schedule()
    delayed._process(0.2)
    assert(not delayed.emitting)
    delayed._process(0.1)
    assert(delayed.emitting)
    var timed = scene.get_node("L2")
    assert(not timed.emitting and timed.burst_counts[0] == 2)
    timed.start_schedule()
    timed._process(0.61)
    assert(timed.burst == 1 and timed.issued == 2)
    print("NATIVE_RESOURCE_CHECK_OK")
    quit()
''', encoding='utf8')
        for name, flags in [('import', ['--editor', '--import']), ('load', ['--script', 'check.gd', '--quit-after', '5'])]:
            log = self.root.parent / (self.root.name + '-' + name + '.log')
            self.addCleanup(log.unlink, missing_ok=True)
            run = subprocess.run([os.environ['GODOT_BIN'], '--headless', '--path', self.root, '--log-file', log, *flags],
                                 capture_output=True, timeout=60)
            output = (run.stdout + run.stderr).decode('utf8', 'replace')
            self.assertEqual(run.returncode, 0, output)
            self.assertNotIn('ERROR:', output)
        self.assertIn('NATIVE_RESOURCE_CHECK_OK', output)
