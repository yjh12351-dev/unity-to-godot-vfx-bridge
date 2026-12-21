"""Public unit tests for the portable VFX bridge core."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.adapter_base import (  # noqa: E402
    Evidence,
    ReviewIndex,
    SAMPLES,
    active_samples,
    assert_sample_window,
    fingerprint,
    resolve_contracts,
    run_case,
    save_json,
)
from core.validation import validate  # noqa: E402
from core.transforms import (  # noqa: E402
    REFLECT_Z,
    aim,
    atlas_uv,
    birth,
    change_basis,
    curve,
    euler_zxy,
    linear_to_srgb,
    normalize_blend,
    phase,
    phase_integral,
    pivot_center,
    quat_matrix,
    quaternion_in_basis,
    random_unit,
    resample,
    sample_shape,
    srgb_to_linear,
    stretch,
    unit,
)


PASS = {"L1": "pass", "L2": "pass", "L3": "pass"}
ALL_PASS = dict(PASS, L4="pass", L5="pass")


def make_layer(**overrides):
    layer = {
        "id": "layer_main",
        "origin_m": [0.0, 0.0, 0.0],
        "rotation_xyzw": [0.0, 0.0, 0.0, 1.0],
        "scale": [1.0, 1.0, 1.0],
        "initial_euler_deg": [0.0, 0.0, 0.0],
        "shape": {
            "kind": "point",
            "radius_m": 1.0,
            "mode": "random",
            "cycles_per_s": 0.0,
            "spread": 0.0,
            "align_to_direction": False,
            "arc_deg": 360.0,
            "angle_deg": 0.0,
        },
        "emission": {
            "start_s": 0.0,
            "span_s": 0.0,
            "count": 1,
            "lifetime_s": 1.0,
            "speed_mps": 0.0,
        },
        "appearance": {
            "color_linear": [1.0, 1.0, 1.0],
            "opacity": [[0.0, 1.0], [1.0, 1.0]],
            "size": [[0.0, 1.0], [1.0, 1.0]],
            "size_m": [1.0, 1.0],
            "material": {"blend": "alpha", "pattern": "default"},
        },
        "renderer": {
            "kind": "billboard",
            "pivot": [0.0, 0.0, 0.0],
            "priority": 0,
            "sort_bias_m": 0.0,
            "depth_write": False,
        },
        "sub_emitters": [],
    }
    for key, value in overrides.items():
        if key in ("shape", "emission"):
            layer[key] = {**layer[key], **value}
        else:
            layer[key] = value
    return layer


def make_ir(**overrides):
    ir = {
        "version": 1,
        "id": "effect_demo",
        "space": "RH_Y_UP_METRES_LINEAR",
        "seed": 42,
        "window_s": 5.0,
        "camera": {
            "position_m": [0.0, 0.0, 5.0],
            "target_m": [0.0, 0.0, 0.0],
            "up": [0.0, 1.0, 0.0],
            "ortho_height_m": 10.0,
            "pixels": 256,
        },
        "resources": [],
        "runtime_contracts": [],
        "layers": [
            make_layer(
                emission={"span_s": 0.25, "count": 3, "lifetime_s": 0.5}
            )
        ],
    }
    ir.update(overrides)
    return ir


class TransformTests(unittest.TestCase):
    def test_reflection_matrix_and_quaternion_are_consistent(self):
        source = np.array([0.2, -0.3, 0.4, 0.8])
        source /= np.linalg.norm(source)
        reflected = quaternion_in_basis(source)
        reflection = np.diag([1., 1., -1.])
        np.testing.assert_array_equal(REFLECT_Z, reflection)
        np.testing.assert_array_equal(change_basis([2, -3, 4]), [2, -3, -4])
        np.testing.assert_allclose(reflected, source * [-1, -1, 1, 1])
        rotation = quat_matrix(source)
        expected = reflection @ rotation @ reflection
        np.testing.assert_allclose(change_basis(rotation), expected)
        np.testing.assert_allclose(quat_matrix(reflected), expected)
        np.testing.assert_allclose(change_basis(expected), rotation)
        np.testing.assert_allclose(quat_matrix(quaternion_in_basis(-reflected)), rotation)
        with self.assertRaises(ValueError):
            quaternion_in_basis([0.0, 0.0, 0.0, 0.0])
        with self.assertRaises(ValueError):
            change_basis(np.eye(3), np.diag([1.0, 1.0, 2.0]))

    def test_edge_negative_initial_speed_reverses_velocity(self):
        layer = make_layer(
            shape={
                "kind": "edge",
                "mode": "burst_spread",
                "arc_deg": 180.0,
                "radius_m": 2.0,
            },
            emission={"count": 3, "span_s": 1.0, "speed_mps": -4.0},
        )
        for speed in (-4, 0, 4):
            layer["emission"]["speed_mps"] = speed
            for i, x in enumerate((-2, 0, 2)):
                with self.subTest(speed=speed, index=i):
                    timestamp, position, velocity, rotation = birth(layer, i, 17)
                    self.assertEqual(timestamp, i / 2)
                    np.testing.assert_allclose(position, [x, 0, 0])
                    np.testing.assert_allclose(velocity, [0, speed, 0])
                    np.testing.assert_allclose(rotation, np.eye(3))

    def test_loop_and_ping_pong_reverse_and_cross_boundaries(self):
        cases = [
            ("loop", -.25, 1, .25, (.99, 0, .01)),
            ("loop", .25, -1, .25, (.01, 0, .99)),
            ("ping_pong", .25, 1, .75, (.99, 1, .99)),
            ("ping_pong", .25, 1, 1.75, (.01, 0, .01)),
            ("ping_pong", -.25, -1, .75, (.99, 1, .99)),
        ]
        for mode, offset, rate, turn, expected in cases:
            shape = dict(mode=mode, phase=offset, cycles_per_s=rate, spread=0)
            with self.subTest(mode=mode, offset=offset, rate=rate, turn=turn):
                values = [phase(shape, turn + dt, 0, 1, .2) for dt in (-.01, 0, .01)]
                np.testing.assert_allclose(values, expected, atol=1e-12)
        for mode, expected in (("loop", .75), ("ping_pong", .25)):
            shape = dict(mode=mode, phase=-.25, cycles_per_s=1, spread=0)
            self.assertEqual(phase(shape, 0, 0, 1, .2), expected)

    def test_integrate_before_wrapping_and_quantizing(self):
        keys = [(0, 0), (.5, 2), (1, 2)]
        for t, area in [(0, 0), (.25, .125), (.5, .5), (.75, 1), (1, 1.5), (1.25, 2)]:
            with self.subTest(t=t):
                self.assertAlmostEqual(phase_integral(keys, t), area)
        with self.assertRaises(ValueError):
            phase_integral(keys, -.01)
        # At 1.5 s the integrated time is 2 s. The signed phase is -0.65.
        for mode, raw, quantized in (("loop", .35, .25), ("ping_pong", .65, .5)):
            shape = dict(mode=mode, phase=.15, cycles_per_s=-.4, speed_curve=keys, spread=0)
            self.assertAlmostEqual(phase(shape, 1.5, 0, 1, .2, duration=2), raw)
            shape["spread"] = .25
            self.assertAlmostEqual(phase(shape, 1.5, 0, 1, .9, duration=2), quantized)

    def test_burst_open_endpoints_and_closed_seam(self):
        circle = {
            "kind": "circle", "mode": "burst_spread", "cycles_per_s": 0.0,
            "spread": 0.0, "arc_deg": 360.0,
        }
        self.assertEqual([phase(circle, 0.0, i, 4, 0.2) for i in range(4)], [0.0, .25, .5, .75])
        self.assertEqual(phase(circle, 0, 0, 1, .2), 0)
        for shape in (dict(circle, kind="edge"), dict(circle, arc_deg=180)):
            self.assertEqual([phase(shape, 0, i, 3, .2) for i in range(3)], [0, .5, 1])
            self.assertEqual(phase(shape, 0, 0, 1, .2), .5)
            self.assertEqual(phase(dict(shape, spread=.25), 0, 2, 4, .2), .5)
        for args in [(0, 4, 4, .2), (-1, 0, 1, .2), (0, 0, 1, 1), (0, 0, 1, .2, 0)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                phase(circle, *args)

    def test_zero_speed_alignment_preserves_three_axis_initial_rotation(self):
        layer = make_layer(
            shape={
                "kind": "circle", "mode": "burst_spread", "arc_deg": 360.0,
                "radius_m": 1.0, "align_to_direction": True,
            },
            emission={"count": 4, "speed_mps": 0.0},
            initial_euler_deg=[30, 90, 90],
        )
        c = np.sqrt(3) / 2
        spin = np.array([[.5, 0, c], [c, 0, -.5], [0, 1, 0]])
        vertical = np.array([[0, 1, 0], [0, 0, 1], [1, 0, 0]])
        np.testing.assert_allclose(euler_zxy([30, 90, 90]), spin, atol=1e-12)
        for dx in (0, -1e-16, 1e-16):
            np.testing.assert_allclose(aim([dx, 1, 0]), vertical, atol=1e-12)
        with self.assertRaises(ValueError):
            aim([0, 0, 0])
        for aligned in (True, False):
            layer["shape"]["align_to_direction"] = aligned
            for speed in (0, -2, 2):
                layer["emission"]["speed_mps"] = speed
                with self.subTest(aligned=aligned, speed=speed):
                    _, _, velocity, rotation = birth(layer, 1, 9)
                    np.testing.assert_allclose(velocity, [0, speed, 0], atol=1e-12)
                    expected = vertical @ spin if aligned else spin
                    np.testing.assert_allclose(rotation, expected, atol=1e-12)

    def test_nonuniform_scale_and_pivot_use_full_basis(self):
        layer = make_layer(
            shape={
                "kind": "circle", "mode": "burst_spread", "arc_deg": 90.0,
                "radius_m": 1.0,
            },
            origin_m=[1.0, 2.0, 3.0],
            scale=[2.0, 3.0, 4.0],
            emission={"count": 2, "speed_mps": 1.0},
        )
        _, position, velocity, _ = birth(layer, 1, 5)
        np.testing.assert_allclose(position, [1.0, 5.0, 3.0])
        np.testing.assert_allclose(velocity, [0, 3, 0], atol=1e-12)
        parent = np.diag([2., 3., 4., 1.])
        parent[:3, 3] = [10, 20, 30]
        layer["rotation_xyzw"] = [0, 0, np.sin(np.pi / 8), np.cos(np.pi / 8)]
        _, anchor, velocity, basis = birth(layer, 1, 5, parent)
        c = np.sqrt(.5)
        expected = np.array([[4*c, -6*c, 0], [6*c, 9*c, 0], [0, 0, 16]])
        np.testing.assert_allclose(basis, expected, atol=1e-12)
        np.testing.assert_allclose(velocity, expected[:, 1], atol=1e-12)
        np.testing.assert_allclose(anchor, [12 - 6*c, 26 + 9*c, 42])
        for offset in (-.5, 0, .5):
            np.testing.assert_allclose(
                pivot_center(anchor, basis, [0, offset, 0]), anchor + offset * expected[:, 1]
            )

    def test_shape_sampling_and_direction_validation(self):
        position, direction = sample_shape(
            {"kind": "cone", "radius_m": 2.0, "arc_deg": 0.0, "angle_deg": 30.0},
            0.0,
        )
        np.testing.assert_allclose(position, [2.0, 0.0, 0.0])
        np.testing.assert_allclose(direction, [0.5, 0.0, np.cos(np.radians(30.0))])
        for radial, depth in ((0.0, 0.0), (0.5, .5), (1.0, 1.0)):
            position, direction = sample_shape(
                {"kind": "hemisphere", "radius_m": 2.0, "radius_thickness": 1.0,
                 "arc_deg": 360.0}, .25, radial, depth)
            self.assertGreaterEqual(position[2], -1e-12)
            np.testing.assert_allclose(np.linalg.norm(direction), 1.0)
            np.testing.assert_allclose(np.linalg.norm(position), 2.0 * (depth ** (1/3)), atol=1e-12)
        position, direction = sample_shape(
            {"kind": "box", "radius_m": 0.0, "box_size_m": [2.0, 4.0, 6.0],
             "arc_deg": 360.0}, .0, .25, .75)
        np.testing.assert_allclose(position, [-1.0, -1.0, 1.5])
        np.testing.assert_allclose(direction, [0.0, 0.0, 1.0])
        with self.assertRaises(ValueError):
            unit([0.0, 0.0, 0.0])
        with self.assertRaises(ValueError):
            sample_shape(make_layer(shape={"kind": "mesh"})["shape"], .5)
        self.assertEqual(resample([(0, 0), (.5, 1), (1, 0)], 5), [0, .5, 1, .5, 0])
        for keys in [[(.1, 0), (1, 1)], [(0, 0), (0, 1), (1, 1)], [(0, 0), (1, np.nan)]]:
            with self.subTest(keys=keys), self.assertRaises(ValueError):
                curve(keys, .5)
        with self.assertRaises(ValueError):
            resample([(0.0, 0.0), (1.0, 1.0)], 1)

    def test_atlas_clamps_to_texel_centers_and_rejects_invalid_layouts(self):
        lower = atlas_uv([0.0, 0.0], 3, (2, 2), (100, 80))
        upper = atlas_uv([1.0, 1.0], 3, (2, 2), (100, 80))
        np.testing.assert_allclose(lower, [.505, .50625])
        np.testing.assert_allclose(upper, [.995, .99375])
        with self.assertRaises(ValueError):
            atlas_uv([.5, .5], 4, (2, 2), (100, 80))
        np.testing.assert_allclose(atlas_uv([.5, .5], 0, (2, 2), (100, 80)), [.25, .25])
        np.testing.assert_allclose(atlas_uv([-1, 2], 1, (2, 2), (100, 80)), [.505, .49375])
        with self.assertRaises(ValueError):
            atlas_uv([.5, .5], -1, (2, 2), (100, 80))
        with self.assertRaises(ValueError):
            atlas_uv([.5, .5], 0, (2, 2), (1, 80))

    def test_stretch_projects_velocity_and_handles_parallel_velocity(self):
        basis = stretch([2.0, 3.0], [3.0, 4.0, 5.0], [0.0, 0.0, 1.0], 2.0, .1)
        expected_height = 6.0 + np.linalg.norm([3.0, 4.0, 5.0]) * .1
        np.testing.assert_allclose(basis[:, 0], [1.6, -1.2, 0.0])
        np.testing.assert_allclose(basis[:, 1], [.6 * expected_height, .8 * expected_height, 0.0])
        np.testing.assert_allclose(basis[:, 2], [0.0, 0.0, 1.0])
        np.testing.assert_allclose(
            pivot_center([0, 0, 0], basis, [0, .5, 0]), [.3*expected_height, .4*expected_height, 0]
        )
        for speed in (0, 2, -2):
            parallel = stretch([2, 3], [0, 0, speed], [0, 0, 2], 2, .5)
            np.testing.assert_allclose(parallel, np.diag([2, 6 + abs(speed)*.5, 1]))
        with self.assertRaises(ValueError):
            stretch([1, 1], [0, 0, 1], [0, 0, 0], 1, 0)

    def test_color_conversion_blending_and_deterministic_random_values(self):
        for value in [0.0, .02, .5, 1.0]:
            self.assertAlmostEqual(linear_to_srgb(srgb_to_linear(value)), value, places=12)
        self.assertEqual(normalize_blend("src_alpha", "one"), "add")
        self.assertEqual(normalize_blend("src_alpha", "one_minus_src_alpha"), "alpha")
        self.assertEqual(normalize_blend("one", "one_minus_src_alpha"), "premultiplied")
        self.assertEqual(normalize_blend("dst_color", "zero"), "multiply")
        self.assertEqual(normalize_blend("one", "one"), "add")
        with self.assertRaises(KeyError):
            normalize_blend("zero", "one")
        self.assertEqual(random_unit(7, "layer_main", 2), random_unit(7, "layer_main", 2))
        values = [random_unit(7, "layer_main", 2, i) for i in range(2)]
        self.assertTrue(all(0 <= v < 1 for v in values))
        self.assertNotEqual(*values)
        self.assertNotEqual(values[0], random_unit(8, "layer_main", 2))
        self.assertEqual(phase(dict(mode="random", spread=.5), 0, 0, 1, .37), .37)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="bridge_test_")
        self.addCleanup(directory.cleanup)
        self.case_root = Path(directory.name)

    def test_schema_declares_the_public_ir_shape(self):
        schema = json.loads((ROOT / "core" / "ir_schema.json").read_text(encoding="utf8"))
        self.assertEqual(schema["$id"], "urn:vfx-ir:1")
        self.assertEqual(schema["properties"]["version"]["const"], 1)
        self.assertEqual(schema["properties"]["space"]["const"], "RH_Y_UP_METRES_LINEAR")
        self.assertEqual(schema["$defs"]["contract"]["properties"]["kind"]["enum"], [
            "driver", "target_mesh", "collider", "force_field",
            "external_resource", "orientation_probe", "unsupported_module",
        ])

    def test_contract_resolution_reports_four_missing_runtime_kinds(self):
        kinds = ["driver", "target_mesh", "collider", "force_field"]
        ir = make_ir(runtime_contracts=[{
            "id": f"contract_{kind}", "layer": "layer_main", "kind": kind,
            "status": "missing", "on_missing": "block", "detail": f"Needs {kind}",
        } for kind in kinds])
        missing = resolve_contracts(ir)
        self.assertEqual([item["kind"] for item in missing], kinds)
        self.assertEqual(len(missing), 4)

        bindings = {kind: {"kind": kind, "verified": True} for kind in kinds}
        for item in ir["runtime_contracts"]:
            item.update(binding=item["kind"], status="bound")
        self.assertEqual(resolve_contracts(ir), missing)
        self.assertEqual(resolve_contracts(ir, bindings), [])
        review = ReviewIndex(self.case_root / "contracts.json")
        for i, kind in enumerate(kinds):
            for bad in ({"kind": "external_resource", "verified": True},
                        {"kind": kind, "verified": 1}, {"kind": kind}):
                with self.subTest(kind=kind, binding=bad):
                    partial = {**bindings, kind: bad}
                    self.assertEqual(resolve_contracts(ir, partial), [missing[i]])
            item = ir["runtime_contracts"][i]
            item["status"] = "unverified"
            self.assertEqual(resolve_contracts(ir, bindings), [missing[i]])
            item["status"] = "bound"
            args = dict(playable=True, approximate=True, evidence_hash="report", bindings={**bindings, kind: {}})
            preview = review.record(ir, ALL_PASS, **args)
            result = review.record(ir, ALL_PASS, reviewer="Reviewer", decision=True,
                                   expected_version=preview['version'], **args)
            self.assertEqual(result["missing"], [missing[i]])
            self.assertFalse(result["visual_accepted"])
            self.assertFalse(result["native_verified"])
        restored = review.record(ir, PASS, playable=True, approximate=False,
                                 evidence_hash="report", bindings=bindings)
        self.assertTrue(restored["native_verified"])
        self.assertFalse(restored["visual_accepted"])
        self.assertEqual(restored["reviews"], [])

    def test_active_samples_follow_emission_intervals(self):
        ir = make_ir(layers=[make_layer(emission={
            'start_s': 10.0, 'span_s': 0.0, 'lifetime_s': .5,
            'bursts': [{'time_s': 10.0, 'count': 1}],
        })])
        self.assertEqual(active_samples(ir), set())
        ir['layers'][0]['emission'].update(start_s=0.0, bursts=[{'time_s': 0.0, 'count': 1}])
        self.assertEqual(active_samples(ir), {100, 300})

    def test_active_samples_include_continuous_rate_with_bursts(self):
        ir = make_ir(layers=[make_layer(emission={
            'start_s': 0.0, 'span_s': 2.0, 'rate_per_s': 3.0, 'lifetime_s': .1,
            'bursts': [{'time_s': 2.5, 'count': 1}],
        })])
        self.assertEqual(active_samples(ir, times=(1500, 2500)), {1500, 2500})

    def test_active_samples_follow_delayed_death_sub_emitters(self):
        parent = make_layer(id='parent', emission={'start_s': 0.0, 'span_s': 0.0, 'lifetime_s': 2.0},
                            sub_emitters=[{'layer': 'child', 'event': 'death'}])
        child = make_layer(id='child', emission={'start_s': 0.0, 'span_s': 0.0, 'lifetime_s': 5.0})
        ir = make_ir(layers=[parent, child])
        self.assertEqual(active_samples(ir, times=(1000, 6000)), {1000, 6000})

    def test_active_samples_cover_sub_emitter_births_across_parent_span(self):
        parent = make_layer(id='parent', emission={'start_s': 0.0, 'span_s': 2.0, 'lifetime_s': .5},
                            sub_emitters=[{'layer': 'child', 'event': 'birth'}])
        child = make_layer(id='child', emission={'start_s': 0.0, 'span_s': 0.0, 'lifetime_s': 1.0})
        ir = make_ir(layers=[parent, child])
        self.assertEqual(active_samples(ir, times=(1000, 2600)), {1000, 2600})

    def test_window_accepts_complete_nonlooping_case_and_rejects_outside_samples(self):
        ir = make_ir(window_s=5.0)
        assert_sample_window(ir, times=(0, 1000, 5000))
        with self.assertRaises(ValueError):
            assert_sample_window(ir, times=(0, 5001))
        with self.assertRaises(ValueError):
            assert_sample_window(make_ir(window_s=5.0, layers=[make_layer(emission={"loop": True})]))
        with self.assertRaises(ValueError):
            assert_sample_window(ir, times=(-1, 5000))
        ir["layers"].append(make_layer(id="tail", emission={"start_s": 2, "span_s": 2}))
        assert_sample_window(ir)
        with self.assertRaises(ValueError):
            assert_sample_window(ir, times=(0, 4999))
        ir["layers"][1]["emission"]["lifetime_s"] = 1.001
        with self.assertRaises(ValueError):
            assert_sample_window(ir)

    def test_window_rejects_burst_and_nested_death_after_window(self):
        burst = make_ir(window_s=2.0, layers=[make_layer(emission={
            'start_s': 0.0, 'span_s': 0.0, 'lifetime_s': .5,
            'bursts': [{'time_s': 10.0, 'count': 1}],
        })])
        with self.assertRaisesRegex(ValueError, 'window'):
            validate(burst, require_complete=False, check_files=False)
        parent = make_layer(id='parent', emission={'lifetime_s': 2.0},
                            sub_emitters=[{'layer': 'child', 'event': 'death'}])
        child = make_layer(id='child', emission={'lifetime_s': 2.0})
        nested = make_ir(window_s=3.0, layers=[parent, child])
        with self.assertRaisesRegex(ValueError, 'window'):
            validate(nested, require_complete=False, check_files=False)

    def test_invalid_native_window_does_not_replace_prior_review(self):
        review = ReviewIndex(self.case_root / "nested" / "review.json")
        args = dict(playable=True, approximate=False, evidence_hash="report")
        prior = review.record(make_ir(), PASS, **args)
        self.assertTrue(prior["native_verified"])
        with self.assertRaises(ValueError):
            review.record(make_ir(window_s=4.999), PASS, **args)
        self.assertEqual(review.read(), {"effect_demo": prior})
        self.assertFalse(review.path.with_suffix(".lock").exists())

    def test_save_json_creates_parent_and_rejects_nonfinite_data(self):
        path = self.case_root / "nested" / "record.json"
        save_json(path, {"value": 3, "label": "public"})
        self.assertEqual(json.loads(path.read_text(encoding="utf8"))["value"], 3)
        with self.assertRaises(ValueError):
            save_json(path, {"value": float("nan")})
        self.assertFalse(list(path.parent.glob("tmp*")))

    def test_run_case_success_and_nonzero_exit_write_logs(self):
        success_log = self.case_root / "success.log"
        run_case(
            [sys.executable, "-B", "-c", "print('completed')"],
            timeout_s=2.0, cwd=self.case_root, log=success_log,
        )
        self.assertIn("completed", success_log.read_text(encoding="utf8"))

        failure_log = self.case_root / "failure.log"
        with self.assertRaises(subprocess.CalledProcessError) as failure:
            run_case(
                [sys.executable, "-B", "-c", "import sys; print('failed', file=sys.stderr); sys.exit(3)"],
                timeout_s=2.0, cwd=self.case_root, log=failure_log,
            )
        self.assertEqual(failure.exception.returncode, 3)
        self.assertIn("failed", failure_log.read_text(encoding="utf8"))

    def test_run_case_uses_a_real_child_process_timeout(self):
        log = self.case_root / "timeout.log"
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            run_case(
                [sys.executable, "-B", "-S", "-c",
                 "import time; print('started', flush=True); time.sleep(15); print('finished')"],
                timeout_s=1, cwd=self.case_root, log=log,
            )
        self.assertLess(time.monotonic() - started, 10)
        # System termination messages may use a different encoding from Python.
        self.assertIn(b"started", log.read_bytes())
        self.assertNotIn(b"finished", log.read_bytes())
        next_log = self.case_root / "next.log"
        run_case([sys.executable, "-B", "-c", "print('ready')"],
                 timeout_s=2, cwd=self.case_root, log=next_log)
        self.assertEqual(next_log.read_bytes().strip(), b"ready")

    def test_review_acceptance_requires_evidence_and_invalidates_old_version(self):
        path = self.case_root / "review.json"
        review = ReviewIndex(path)
        ir = make_ir()
        args = dict(playable=True, approximate=False, evidence_hash="evidence-a")
        preview = review.record(ir, ALL_PASS, **args)
        with self.assertRaises(ValueError):
            review.record(ir, ALL_PASS, reviewer="Reviewer One", decision=True, **args)
        accepted = review.record(ir, ALL_PASS, reviewer="Reviewer One", decision=True,
                                 expected_version=preview['version'], **args)
        self.assertTrue(accepted["visual_accepted"])
        self.assertTrue(accepted["native_verified"])
        self.assertFalse(accepted["eligible_for_release_review"])
        self.assertEqual(len(accepted["reviews"]), 1)

        changed = review.record(ir, ALL_PASS, playable=True, approximate=False, evidence_hash="evidence-b")
        self.assertNotEqual(changed["version"], accepted["version"])
        self.assertEqual(changed["reviews"], [])
        self.assertFalse(changed["visual_accepted"])
        self.assertTrue(changed["native_verified"])
        self.assertEqual(changed["evidence"], "evidence-b")
        self.assertEqual(review.read()[ir["id"]], changed)

    def test_review_requires_explicit_decisions_and_playback(self):
        review = ReviewIndex(self.case_root / "review.json")
        ir = make_ir()
        with self.assertRaises(ValueError):
            review.record(ir, {}, playable=False, approximate=True)
        with self.assertRaises(ValueError):
            review.record(ir, {}, playable=True, approximate=False, decision=True)
        with self.assertRaises(ValueError):
            review.record(ir, {}, playable=True, approximate=False, reviewer="Reviewer One", decision=1)
        with self.assertRaises(ValueError):
            review.record(ir, {}, playable=True, approximate=False, reviewer=" ", decision=False)
        self.assertEqual(review.read(), {})

    def test_same_version_keeps_latest_decision_and_ir_changes_reset_it(self):
        review = ReviewIndex(self.case_root / "review.json")
        args = dict(playable=True, approximate=True, evidence_hash="report")
        ir = make_ir()
        gates = dict(ALL_PASS, L2="blocked", L3="blocked")
        preview = review.record(ir, gates, **args)
        self.assertTrue(preview["playable"] and preview["approximate"])
        self.assertFalse(preview["visual_accepted"])
        decision = dict(args, expected_version=preview['version'])
        accepted = review.record(ir, gates, reviewer="First", decision=True, **decision)
        self.assertTrue(accepted["visual_accepted"])
        self.assertEqual(review.record(ir, gates, **args), accepted)
        rejected = review.record(ir, gates, reviewer="Second", decision=False, **decision)
        self.assertFalse(rejected["visual_accepted"])
        self.assertEqual([r["accepted"] for r in rejected["reviews"]], [True, False])
        self.assertTrue(all(r["version"] == accepted["version"] for r in rejected["reviews"]))
        review.record(ir, gates, reviewer="Third", decision=True, **decision)
        changed = review.record(make_ir(seed=43), gates, **args)
        self.assertNotEqual(accepted["version"], changed["version"])
        self.assertEqual(changed["reviews"], [])
        self.assertFalse(changed["visual_accepted"])

    def test_native_requires_playback_evidence_and_each_gate(self):
        review = ReviewIndex(self.case_root / "review.json")
        ir = make_ir()
        for gate in PASS:
            for state in ("fail", "blocked", None):
                gates = dict(PASS)
                if state is None:
                    del gates[gate]
                else:
                    gates[gate] = state
                with self.subTest(gate=gate, state=state):
                    result = review.record(ir, gates, playable=True, approximate=False, evidence_hash="report")
                    self.assertFalse(result["native_verified"])
                    self.assertFalse(result["visual_accepted"])
                    self.assertFalse(result["eligible_for_release_review"])
        for playable, evidence in ((False, "report"), (True, None), (True, "")):
            with self.subTest(playable=playable, evidence=evidence):
                result = review.record(ir, PASS, playable=playable, approximate=False,
                                       evidence_hash=evidence)
                self.assertFalse(result["native_verified"])
                self.assertFalse(result["visual_accepted"])

    def test_fingerprint_is_stable_and_sensitive_to_structured_changes(self):
        value = {"b": [2, 1], "a": {"x": True}}
        self.assertEqual(fingerprint(value), fingerprint({"a": {"x": True}, "b": [2, 1]}))
        self.assertNotEqual(fingerprint(value), fingerprint({"a": {"x": True}, "b": [2, 2]}))
        with self.assertRaises(ValueError):
            fingerprint({"number": float("inf")})

    def test_evidence_defaults_are_false(self):
        self.assertEqual(Evidence(), Evidence(False, False, False, False))
        self.assertEqual(SAMPLES, (100, 300, 600, 1000, 1600, 2800, 5000))


if __name__ == "__main__":
    unittest.main()
