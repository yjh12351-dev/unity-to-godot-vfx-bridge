"""Tests for VFX-IR v1.1 multi-source (UE5 Niagara) transforms, schema, emitter, and Godot smoke."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import jsonschema
import numpy as np

from adapters.godot4.native_emitter import _visibility_aabb, emit_native
from core.transforms import (
    BASIS_UE5,
    UE_CM_TO_M,
    quat_matrix,
    ue_angular_to_ir,
    ue_cm_to_ir_m,
    ue_dir_to_ir,
    ue_mesh_triangle_winding,
    ue_quat_to_ir,
    ue_uv_to_ir,
)
from core.validation import blocking_contracts, validate
from scripts.author_ue_niagara_cc0 import (
    UE_CASES,
    build_shock_refract_ir,
    build_spark_bounce_ir,
    build_ue_case,
)
from tests.test_core import make_ir, make_layer
from vfx_ir_bridge.converter import _emit, verify_bundle


ROOT = Path(__file__).resolve().parents[1]


def _skew(w):
    wx, wy, wz = w
    return np.array([[0.0, -wz, wy], [wz, 0.0, -wx], [-wy, wx, 0.0]], dtype=float)


class UE5TransformTests(unittest.TestCase):
    def test_basis_ue5_is_orthonormal_improper_reflection(self):
        np.testing.assert_allclose(BASIS_UE5.T @ BASIS_UE5, np.eye(3), atol=1e-12)
        self.assertAlmostEqual(float(np.linalg.det(BASIS_UE5)), -1.0, places=12)
        self.assertAlmostEqual(UE_CM_TO_M, 0.01, places=12)

        # UE +X forward -> IR -Z, UE +Y right -> IR +X, UE +Z up -> IR +Y
        np.testing.assert_allclose(ue_dir_to_ir([1.0, 0.0, 0.0]), [0.0, 0.0, -1.0])
        np.testing.assert_allclose(ue_dir_to_ir([0.0, 1.0, 0.0]), [1.0, 0.0, 0.0])
        np.testing.assert_allclose(ue_dir_to_ir([0.0, 0.0, 1.0]), [0.0, 1.0, 0.0])
        np.testing.assert_allclose(ue_cm_to_ir_m([100.0, 200.0, 300.0]), [2.0, 3.0, -1.0])

    def test_ue_quaternion_and_angular_reflection_consistency(self):
        for raw in ([0.2, -0.35, 0.5, 0.77], [0.0, 0.0, np.sin(np.pi / 4), np.cos(np.pi / 4)], [-0.6, 0.1, -0.2, 0.77]):
            q_ue = np.asarray(raw, dtype=float)
            q_ue /= np.linalg.norm(q_ue)
            q_ir = ue_quat_to_ir(q_ue)
            expected_rot = BASIS_UE5 @ quat_matrix(q_ue) @ BASIS_UE5.T
            np.testing.assert_allclose(quat_matrix(q_ir), expected_rot, atol=1e-12)
            np.testing.assert_allclose(quat_matrix(ue_quat_to_ir(-q_ue)), expected_rot, atol=1e-12)

        w_ue = np.array([1.2, -0.8, 2.5])
        w_ir = ue_angular_to_ir(w_ue)
        np.testing.assert_allclose(_skew(w_ir), BASIS_UE5 @ _skew(w_ue) @ BASIS_UE5.T, atol=1e-12)

        with self.assertRaises(ValueError):
            ue_quat_to_ir([0.0, 0.0, 0.0, 0.0])

    def test_ue_mesh_winding_and_uv_conversion(self):
        self.assertEqual(ue_mesh_triangle_winding([(0, 1, 2), (2, 3, 4)]), [(0, 2, 1), (2, 4, 3)])
        self.assertEqual(ue_mesh_triangle_winding([0, 1, 2, 3, 4, 5]), [0, 2, 1, 3, 5, 4])
        self.assertEqual(ue_mesh_triangle_winding([]), [])
        with self.assertRaises(ValueError):
            ue_mesh_triangle_winding([0, 1, 2, 3])
        with self.assertRaises(ValueError):
            ue_mesh_triangle_winding([(0, 1)])

        # Verify flipped winding preserves outward normal after det == -1 basis reflection.
        pts_ue = [np.array([0.0, 0.0, 0.0]), np.array([100.0, 0.0, 0.0]), np.array([0.0, 100.0, 0.0])]
        n_ue = np.cross(pts_ue[1] - pts_ue[0], pts_ue[2] - pts_ue[0])
        n_ue = n_ue / np.linalg.norm(n_ue)
        pts_ir = [ue_cm_to_ir_m(p) for p in pts_ue]
        a, b, c = ue_mesh_triangle_winding([(0, 1, 2)])[0]
        n_ir = np.cross(pts_ir[b] - pts_ir[a], pts_ir[c] - pts_ir[a])
        n_ir = n_ir / np.linalg.norm(n_ir)
        np.testing.assert_allclose(n_ir, ue_dir_to_ir(n_ue), atol=1e-12)

        self.assertEqual(ue_uv_to_ir(0.25, 0.2), (0.25, 0.8))
        with self.assertRaises(ValueError):
            ue_uv_to_ir(float("nan"), 0.5)


class SchemaAndValidationTests(unittest.TestCase):
    def _ue_source(self, layers=("layer_main",)):
        return {
            "profile": "ue5_niagara",
            "source_engine_version": "5.4.4",
            "prefab_sha256": sha256(b"ue-test").hexdigest(),
            "mapped_modules": {lid: ["NiagaraSpriteRenderer"] for lid in layers},
            "approximations": [],
        }

    def test_ue5_profile_refraction_collision_and_cues_validate(self):
        for mode in ("radial", "directional", "flow", "glitch", "glass"):
            layer = make_layer(
                collision={
                    "mode": "rigid",
                    "bounce": 0.5,
                    "friction": 0.2,
                    "use_scale": True,
                    "base_size_m": 0.04,
                    "spawn_clearance_m": 0.05,
                },
                appearance={
                    "color_linear": [1.0, 1.0, 1.0],
                    "opacity": [[0.0, 1.0], [1.0, 0.0]],
                    "size": [[0.0, 1.0], [1.0, 1.0]],
                    "size_m": [1.0, 1.0],
                    "material": {
                        "blend": "alpha",
                        "pattern": "refract",
                        "refraction": {
                            "mode": mode,
                            "strength": 0.08,
                            "chromatic_aberration": 0.4,
                            "rim_energy": 0.5,
                            "depth_reject": True,
                        },
                    },
                },
            )
            ir = make_ir(
                source=self._ue_source(),
                layers=[layer],
                companion_events=[
                    {
                        "id": "cue_chroma",
                        "kind": "camera_chromatic_impulse",
                        "time_s": 0.05,
                        "duration_s": 0.2,
                        "envelope": [[0.0, 0.0], [0.5, 1.0], [1.0, 0.0]],
                        "params": {"strength": 0.3, "tag": "hit", "enabled": True, "vec": [1.0, 0.5]},
                    }
                ],
            )
            self.assertEqual(validate(ir, require_complete=False, check_files=False), [])

    def test_refraction_collision_and_cue_bounds_reject_invalid_values(self):
        bad_refrac = make_ir(
            layers=[
                make_layer(
                    appearance={
                        "color_linear": [1.0, 1.0, 1.0],
                        "opacity": [[0.0, 1.0], [1.0, 0.0]],
                        "size": [[0.0, 1.0], [1.0, 1.0]],
                        "size_m": [1.0, 1.0],
                        "material": {
                            "blend": "alpha",
                            "pattern": "refract",
                            "refraction": {"mode": "radial", "strength": 0.75},
                        },
                    }
                )
            ]
        )
        with self.assertRaises(jsonschema.ValidationError):
            validate(bad_refrac, require_complete=False, check_files=False)

        bad_col = make_ir(
            layers=[
                make_layer(
                    collision={"mode": "rigid", "bounce": 0.5, "friction": 0.2, "spawn_clearance_m": 0.25}
                )
            ]
        )
        with self.assertRaises(jsonschema.ValidationError):
            validate(bad_col, require_complete=False, check_files=False)

        bad_cue_dup = make_ir(
            companion_events=[
                {"id": "dup", "kind": "shake", "time_s": 0.1, "duration_s": 0.1},
                {"id": "dup", "kind": "shake", "time_s": 0.2, "duration_s": 0.1},
            ]
        )
        with self.assertRaises(ValueError):
            validate(bad_cue_dup, require_complete=False, check_files=False)

        bad_cue_time = make_ir(
            window_s=1.0,
            companion_events=[{"id": "late", "kind": "shake", "time_s": 1.5, "duration_s": 0.1}],
        )
        with self.assertRaises(ValueError):
            validate(bad_cue_time, require_complete=False, check_files=False)

        bad_cue_env = make_ir(
            companion_events=[
                {"id": "bad_env", "kind": "shake", "time_s": 0.1, "duration_s": 0.2, "envelope": [[0.2, 1.0], [1.0, 0.0]]}
            ]
        )
        with self.assertRaises(ValueError):
            validate(bad_cue_env, require_complete=False, check_files=False)

    def test_preview_only_contract_does_not_block_complete_validation_or_converter(self):
        with tempfile.TemporaryDirectory(prefix="ue_contract_") as tmp:
            root = Path(tmp)
            ir = build_spark_bounce_ir(root)
            missing = validate(ir, root, require_complete=True)
            self.assertEqual(len(missing), 1)
            self.assertEqual(missing[0]["on_missing"], "preview_only")
            self.assertEqual(blocking_contracts(missing), [])

            # Converter emits scene and reports ue5_niagara_to_godot4 direction.
            report = _emit(ir, root)
            self.assertEqual(report["direction"], "ue5_niagara_to_godot4")
            self.assertIn(report["status"], ("converted", "ok_with_warnings"))
            self.assertEqual(len(report["warnings"]), 1)
            self.assertEqual(report["scene"], "effect.tscn")
            verified = verify_bundle(root)
            self.assertEqual(verified["status"], "pass")

            # Blocking contracts still block complete validation.
            blocked_ir = json.loads(json.dumps(ir))
            blocked_ir["runtime_contracts"][0]["on_missing"] = "block"
            with self.assertRaises(ValueError):
                validate(blocked_ir, root, require_complete=True)

    def test_parallax_decal_and_ribbon_validation_and_mutual_exclusion(self):
        valid_parallax = make_ir(
            source=self._ue_source(),
            layers=[
                make_layer(
                    appearance={
                        "color_linear": [2.0, 1.0, 0.3],
                        "opacity": [[0.0, 1.0], [1.0, 0.0]],
                        "size": [[0.0, 1.0], [1.0, 1.0]],
                        "size_m": [2.0, 2.0],
                        "material": {
                            "blend": "alpha",
                            "pattern": "crack",
                            "parallax_decal": {
                                "parallax_depth": 0.08,
                                "view_push_m": 0.018,
                                "soft_depth_range_m": 0.04,
                                "trench_glow_intensity": 2.5,
                                "cavity_darken": 0.65,
                                "channel_packed_rgb": True,
                            },
                        },
                    },
                    renderer={"kind": "billboard", "alignment": "horizontal", "pivot": [0, 0, 0], "priority": 0, "sort_bias_m": 0, "depth_write": False},
                )
            ],
        )
        self.assertEqual(validate(valid_parallax, require_complete=False, check_files=False), [])

        valid_ribbon = make_ir(
            source=self._ue_source(),
            layers=[
                make_layer(
                    renderer={
                        "kind": "ribbon",
                        "pivot": [0, 0, 0],
                        "priority": 0,
                        "sort_bias_m": 0,
                        "depth_write": False,
                        "trail": {"lifetime_s": 0.3, "sections": 8, "section_length_m": 0.2, "width_m": 0.25, "shape": "tube"},
                    }
                )
            ],
        )
        self.assertEqual(validate(valid_ribbon, require_complete=False, check_files=False), [])

        # Mutual exclusion: refraction + parallax_decal on the same material must be rejected.
        both = json.loads(json.dumps(valid_parallax))
        both["layers"][0]["appearance"]["material"]["refraction"] = {"mode": "radial", "strength": 0.05}
        with self.assertRaises(ValueError):
            validate(both, require_complete=False, check_files=False)

        # Out-of-range parallax_decal and trail parameters rejected.
        bad_depth = json.loads(json.dumps(valid_parallax))
        bad_depth["layers"][0]["appearance"]["material"]["parallax_decal"]["parallax_depth"] = 0.8
        with self.assertRaises(jsonschema.ValidationError):
            validate(bad_depth, require_complete=False, check_files=False)

        bad_sections = json.loads(json.dumps(valid_ribbon))
        bad_sections["layers"][0]["renderer"]["trail"]["sections"] = 1
        with self.assertRaises(jsonschema.ValidationError):
            validate(bad_sections, require_complete=False, check_files=False)

    def test_initial_euler_random_deg_schema_and_validation(self):
        valid_ir = make_ir(
            layers=[
                make_layer(
                    initial_euler_deg=[10.0, 20.0, 30.0],
                    initial_euler_random_deg=[20.0, 40.0, 360.0],
                )
            ]
        )
        self.assertEqual(validate(valid_ir, require_complete=False, check_files=False), [])

        zero_ir = make_ir(layers=[make_layer(initial_euler_random_deg=[0.0, 0.0, 0.0])])
        self.assertEqual(validate(zero_ir, require_complete=False, check_files=False), [])

        neg_ir = make_ir(layers=[make_layer(initial_euler_random_deg=[0.0, -5.0, 0.0])])
        with self.assertRaises(ValueError):
            validate(neg_ir, require_complete=False, check_files=False)

        bad_len_ir = make_ir(layers=[make_layer(initial_euler_random_deg=[10.0, 20.0])])
        with self.assertRaises(jsonschema.ValidationError):
            validate(bad_len_ir, require_complete=False, check_files=False)


class ShaderAndScriptHygieneTests(unittest.TestCase):
    def test_refract_shader_fixes_all_forward_plus_defects_and_has_no_dead_uniforms(self):
        text = (ROOT / "adapters/godot4/vfx_refract.gdshader").read_text("utf8")
        self.assertIn("hint_depth_texture", text)
        self.assertIn("depth_reject_enabled", text)
        self.assertIn("FRAGCOORD.z + 0.0002", text)
        self.assertIn("clamp(smoothstep(0.01, 0.45, mask), 0.0, 0.92)", text)
        self.assertNotIn("COLOR.a * 2.2", text)
        self.assertIn("vfx_flipbook_uv", text)
        self.assertIn(
            "float phase_u = cycles > 0.0001 ? (start_frame + cycles * particle_phase) : (start_frame + particle_phase);",
            text,
        )
        self.assertIn("float frame = floor(fract(phase_u) * frames);", text)
        self.assertIn("alpha_override_texture", text)

        # Every pow() call outside vfx_safe_pow must be absent.
        body_without_helper = re.sub(
            r"float vfx_safe_pow\([^)]*\)\s*\{[^}]*\}", "", text, flags=re.S
        )
        self.assertIsNone(re.search(r"\bpow\s*\(", body_without_helper))

        # Every declared uniform must be referenced in vertex() or fragment().
        uniforms = re.findall(r"^\s*uniform\s+\w+\s+([A-Za-z_][A-Za-z0-9_]*)", text, re.M)
        self.assertGreaterEqual(len(uniforms), 30)
        body = text.split("void vertex()", 1)[1]
        for name in uniforms:
            self.assertRegex(body, rf"\b{re.escape(name)}\b", f"Unused uniform: {name}")

    def test_cue_emitter_script_is_decoupled(self):
        text = (ROOT / "adapters/godot4/vfx_cue_emitter.gd").read_text("utf8")
        self.assertIn("signal vfx_cue_triggered(", text)
        self.assertIn("vfx_post_process_listeners", text)
        for forbidden in ("Camera3D", "CanvasLayer", "WorldEnvironment"):
            self.assertNotIn(forbidden, text)

    def test_parallax_ground_crack_shader_hygiene_and_zero_dead_uniforms(self):
        text = (ROOT / "adapters/godot4/vfx_ground_crack_parallax.gdshader").read_text("utf8")
        self.assertIn("hint_depth_texture", text)
        self.assertIn("view_push_m", text)
        self.assertIn("parallax_depth", text)
        self.assertIn("uniform vec2 parallax_uv_scale = vec2(1.0, 1.0);", text)
        self.assertIn(
            "vec2 uv_trench = base_uv - (v_ts.xy / max(abs(v_ts.z), 0.28)) * parallax_depth * parallax_uv_scale;",
            text,
        )
        self.assertIn("uv_trench", text)
        self.assertIn("raw_depth > 0.00001", text)
        self.assertIn("channel_packed_rgb", text)
        self.assertIn("trench_glow_intensity", text)
        self.assertIn("cavity_darken", text)

        body_without_helper = re.sub(
            r"float vfx_safe_pow\([^)]*\)\s*\{[^}]*\}", "", text, flags=re.S
        )
        self.assertIsNone(re.search(r"\bpow\s*\(", body_without_helper))

        uniforms = re.findall(r"^\s*uniform\s+\w+\s+([A-Za-z_][A-Za-z0-9_]*)", text, re.M)
        self.assertGreaterEqual(len(uniforms), 25)
        body = text.split("void vertex()", 1)[1]
        for name in uniforms:
            self.assertRegex(body, rf"\b{re.escape(name)}\b", f"Unused uniform: {name}")


class NativeEmitterV11Tests(unittest.TestCase):
    def test_dual_output_modes_single_bundle_and_shared_res_project(self):
        with tempfile.TemporaryDirectory(prefix="ue_emit_") as tmp:
            root = Path(tmp)
            single = root / "single"
            info_single = build_ue_case("ShockRefract_UE_CC0", single)
            tscn_single = info_single["scene_path"].read_text("utf8")
            self.assertIn('path="assets/', tscn_single)
            self.assertIn('path="vfx_refract_0_srgb.gdshader"', tscn_single)
            self.assertNotIn("res://", tscn_single)
            self.assertTrue((single / "vfx_refract_0_srgb.gdshader").is_file())

            shared = root / "shared_proj"
            info_shared = build_ue_case(
                "ShockRefract_UE_CC0",
                shared,
                scene_rel_path="effects/Basic/ShockRefract.tscn",
                resource_prefix="res://",
                shader_dir="shaders",
            )
            tscn_shared = info_shared["scene_path"].read_text("utf8")
            self.assertEqual(info_shared["scene_path"], shared / "effects/Basic/ShockRefract.tscn")
            self.assertIn('path="res://assets/', tscn_shared)
            self.assertIn('path="res://shaders/vfx_refract_0_srgb.gdshader"', tscn_shared)
            self.assertTrue((shared / "shaders/vfx_refract_0_srgb.gdshader").is_file())

            # Path traversal rejected.
            with self.assertRaises(ValueError):
                emit_native(info_single["ir"], shared, scene_rel_path="../escape.tscn")
            with self.assertRaises(ValueError):
                emit_native(info_single["ir"], shared, shader_dir="../shaders")
            with self.assertRaises(ValueError):
                emit_native(info_single["ir"], shared, resource_prefix="user://bad/")

    def test_refraction_render_priority_stays_below_additive_layers(self):
        with tempfile.TemporaryDirectory(prefix="ue_prio_") as tmp:
            bundle = Path(tmp)
            layers = [
                make_layer(
                    id="RefractA",
                    renderer={"kind": "billboard", "pivot": [0, 0, 0], "priority": 4, "sort_bias_m": 0, "depth_write": False},
                    appearance={
                        "color_linear": [1, 1, 1],
                        "opacity": [[0, 1], [1, 0]],
                        "size": [[0, 1], [1, 1]],
                        "size_m": [1, 1],
                        "material": {"blend": "alpha", "pattern": "r", "refraction": {"mode": "radial", "strength": 0.05}},
                    },
                ),
                make_layer(
                    id="RefractB",
                    renderer={"kind": "billboard", "pivot": [0, 0, 0], "priority": 4, "sort_bias_m": 0, "depth_write": False},
                    appearance={
                        "color_linear": [1, 1, 1],
                        "opacity": [[0, 1], [1, 0]],
                        "size": [[0, 1], [1, 1]],
                        "size_m": [1, 1],
                        "material": {"blend": "alpha", "pattern": "r", "refraction": {"mode": "glitch", "strength": 0.08}},
                    },
                ),
                make_layer(
                    id="GlowTop",
                    renderer={"kind": "billboard", "pivot": [0, 0, 0], "priority": 0, "sort_bias_m": 0, "depth_write": False},
                ),
            ]
            emit_native(make_ir(layers=layers), bundle)
            text = (bundle / "effect.tscn").read_text("utf8")
            priorities = [int(m) for m in re.findall(r"render_priority = (-?\d+)", text)]
            self.assertEqual(priorities[:2], [-3, -2])
            self.assertEqual(priorities[2], 0)

    def test_collision_parameters_offset_clearance_aabb_and_cue_node(self):
        with tempfile.TemporaryDirectory(prefix="ue_col_") as tmp:
            bundle = Path(tmp)
            info = build_ue_case("SparkBounce_UE_CC0", bundle)
            text = info["scene_path"].read_text("utf8")
            self.assertIn("collision_mode = 1", text)
            self.assertIn("collision_bounce = 0.55", text)
            self.assertIn("collision_friction = 0.25", text)
            self.assertIn("collision_use_scale = true", text)
            self.assertIn("collision_base_size = 0.05", text)
            # Clearance added to emission_shape_offset.y only; GPUParticles3D.position stays at origin_m.
            self.assertIn("emission_shape_offset = Vector3(0, 0.06, 0)", text)
            self.assertIn("position = Vector3(0, 0.8, 0)", text)
            # CompanionCueEmitter is a separate Node child with zero camera/env coupling.
            self.assertIn('[node name="CompanionCueEmitter" type="Node" parent="."]', text)
            self.assertIn("vfx_cue_emitter.gd", text)
            for forbidden in ("Camera3D", "CanvasLayer", "WorldEnvironment"):
                self.assertNotIn(forbidden, text)

            # hide_on_contact maps to collision_mode = 2.
            hide_layer = make_layer(
                id="HideDrop",
                collision={"mode": "hide_on_contact", "bounce": 0.0, "friction": 0.1},
            )
            emit_native(make_ir(layers=[hide_layer]), bundle / "hide_case")
            self.assertIn("collision_mode = 2", (bundle / "hide_case/effect.tscn").read_text("utf8"))

            # Visibility AABB expands with gravity_modifier and bounce when collision is enabled.
            base = make_layer(
                emission={"start_s": 0, "span_s": 0, "count": 4, "lifetime_s": 1.5, "speed_mps": 1.0},
                motion={"gravity_modifier": 1.0},
            )
            with_col = json.loads(json.dumps(base))
            with_col["collision"] = {"mode": "rigid", "bounce": 0.6, "friction": 0.2, "spawn_clearance_m": 0.08}
            aabb_base = [float(x) for x in _visibility_aabb(base).split("(", 1)[1].rstrip(")").split(", ")]
            aabb_col = [float(x) for x in _visibility_aabb(with_col).split("(", 1)[1].rstrip(")").split(", ")]
            self.assertGreater(aabb_col[4], aabb_base[4] + 10.0)

    def test_parallax_decal_priority_and_ribbon_trail_dual_modes(self):
        with tempfile.TemporaryDirectory(prefix="ue_p1_") as tmp:
            root = Path(tmp)
            single = root / "single"
            info_single = build_ue_case("FullSpectrum_UE_CC0", single)
            text_single = info_single["scene_path"].read_text("utf8")
            self.assertIn('path="vfx_ground_crack_parallax_0_srgb.gdshader"', text_single)
            self.assertIn("shader_parameter/parallax_depth = 0.08", text_single)
            self.assertIn("shader_parameter/parallax_uv_scale = Vector2(1, 1)", text_single)
            self.assertIn("shader_parameter/view_push_m = 0.018", text_single)
            self.assertIn("trail_enabled = true", text_single)
            self.assertIn("trail_lifetime = 0.35", text_single)
            self.assertIn('[sub_resource type="RibbonTrailMesh"', text_single)
            self.assertIn('[sub_resource type="TubeTrailMesh"', text_single)

            # Verify render priority order: GroundCrack (<= -3) < RefractRing (-2) < GlowCore (1).
            priorities = [int(m) for m in re.findall(r"render_priority = (-?\d+)", text_single)]
            self.assertLessEqual(priorities[0], -3)
            self.assertEqual(priorities[1], -2)
            self.assertLess(priorities[0], priorities[1])
            self.assertGreater(priorities[-1], priorities[1])

            shared = root / "shared"
            info_shared = build_ue_case(
                "FullSpectrum_UE_CC0",
                shared,
                scene_rel_path="effects/P1/FullSpectrum.tscn",
                resource_prefix="res://",
                shader_dir="shaders",
            )
            text_shared = info_shared["scene_path"].read_text("utf8")
            self.assertIn('path="res://shaders/vfx_ground_crack_parallax_0_srgb.gdshader"', text_shared)
            self.assertIn('path="res://shaders/vfx_refract_0_srgb.gdshader"', text_shared)
            self.assertTrue((shared / "shaders/vfx_ground_crack_parallax_0_srgb.gdshader").is_file())

    def test_initial_euler_random_deg_mesh_and_local_emission(self):
        with tempfile.TemporaryDirectory(prefix="ue_rot3d_") as tmp:
            root = Path(tmp)
            mesh_renderer = {
                "kind": "mesh",
                "builtin_mesh": "cube",
                "pivot": [0, 0, 0],
                "priority": 0,
                "sort_bias_m": 0,
                "depth_write": False,
            }
            # Omitted and explicit zero stay bit-identical to initial_euler_deg.
            omitted_ir = make_ir(
                layers=[make_layer(initial_euler_deg=[15.0, -30.0, 45.0], renderer=mesh_renderer)]
            )
            zero_ir = make_ir(
                layers=[
                    make_layer(
                        initial_euler_deg=[15.0, -30.0, 45.0],
                        initial_euler_random_deg=[0.0, 0.0, 0.0],
                        renderer=mesh_renderer,
                    )
                ]
            )
            emit_native(omitted_ir, root / "omitted")
            emit_native(zero_ir, root / "zero")
            omitted_text = (root / "omitted/effect.tscn").read_text("utf8")
            zero_text = (root / "zero/effect.tscn").read_text("utf8")
            self.assertEqual(omitted_text, zero_text)
            self.assertIn("use_rotation_3d = true", omitted_text)
            self.assertIn("rotation_3d_min = Vector3(15, -30, 45)", omitted_text)
            self.assertIn("rotation_3d_max = Vector3(15, -30, 45)", omitted_text)

            # Non-zero random range emits symmetric initial +/- rand * 0.5 bounds.
            rand_ir = make_ir(
                layers=[
                    make_layer(
                        initial_euler_deg=[10.0, 20.0, 30.0],
                        initial_euler_random_deg=[20.0, 40.0, 360.0],
                        renderer=mesh_renderer,
                    )
                ]
            )
            emit_native(rand_ir, root / "rand")
            rand_text = (root / "rand/effect.tscn").read_text("utf8")
            self.assertIn("use_rotation_3d = true", rand_text)
            self.assertIn("rotation_3d_min = Vector3(0, 0, -150)", rand_text)
            self.assertIn("rotation_3d_max = Vector3(20, 40, 210)", rand_text)

    def test_parallax_uv_scale_aspect_ratio_compensation(self):
        with tempfile.TemporaryDirectory(prefix="ue_parallax_uv_") as tmp:
            root = Path(tmp)

            def _make_parallax_ir(size_m):
                return make_ir(
                    layers=[
                        make_layer(
                            appearance={
                                "color_linear": [2.0, 1.0, 0.3],
                                "opacity": [[0.0, 1.0], [1.0, 0.0]],
                                "size": [[0.0, 1.0], [1.0, 1.0]],
                                "size_m": size_m,
                                "material": {
                                    "blend": "alpha",
                                    "pattern": "crack",
                                    "parallax_decal": {"parallax_depth": 0.08},
                                },
                            },
                            renderer={
                                "kind": "billboard",
                                "alignment": "horizontal",
                                "pivot": [0, 0, 0],
                                "priority": 0,
                                "sort_bias_m": 0,
                                "depth_write": False,
                            },
                        )
                    ]
                )

            emit_native(_make_parallax_ir([1.0, 1.0]), root / "square")
            square_text = (root / "square/effect.tscn").read_text("utf8")
            self.assertIn("shader_parameter/parallax_uv_scale = Vector2(1, 1)", square_text)

            emit_native(_make_parallax_ir([1.98, 6.5]), root / "elongated")
            elongated_text = (root / "elongated/effect.tscn").read_text("utf8")
            match = re.search(
                r"shader_parameter/parallax_uv_scale = Vector2\(([^,]+),\s*([^)]+)\)",
                elongated_text,
            )
            self.assertIsNotNone(match)
            self.assertAlmostEqual(float(match.group(1)), 1.0, places=6)
            self.assertAlmostEqual(float(match.group(2)), 1.98 / 6.5, places=6)

    @unittest.skipUnless(os.environ.get("GODOT_BIN"), "Set GODOT_BIN for headless Godot v1.1 smoke checks")
    def test_godot_headless_loads_ue_cc0_cases_in_both_modes(self):
        with tempfile.TemporaryDirectory(prefix="ue_godot_smoke_") as tmp:
            root = Path(tmp)
            # Single-bundle mode projects under subdirs of a Godot project.
            for name in UE_CASES:
                build_ue_case(name, root / "bundles" / name)
            # Shared res:// project mode in root.
            for name in UE_CASES:
                build_ue_case(
                    name,
                    root,
                    scene_rel_path=f"effects/UE_CC0/{name}.tscn",
                    resource_prefix="res://",
                    shader_dir="shaders",
                )
            (root / "project.godot").write_text(
                'config_version=5\n[application]\nconfig/name="UEBridgeSmoke"\n',
                encoding="utf8",
            )
            (root / "smoke_ue_v11.gd").write_text(
                '''extends SceneTree

class CueListener extends Node:
    var received: Array = []
    func on_vfx_cue(cue_id: String, cue_kind: String, pos: Vector3, strength: float, params: Dictionary) -> void:
        received.append([cue_id, cue_kind, pos, strength, params])

func _check_shock(scene_path: String) -> void:
    var packed = load(scene_path)
    assert(packed is PackedScene, "Failed to load " + scene_path)
    var inst = packed.instantiate()
    root.add_child(inst)
    var arc = inst.get_node("BladeArc")
    var ring = inst.get_node("RefractRing")
    var core = inst.get_node("GlowCore")
    assert(arc is GPUParticles3D and arc.draw_pass_1 is ArrayMesh)
    assert(ring is GPUParticles3D and ring.material_override is ShaderMaterial)
    assert(ring.material_override.render_priority <= -2)
    assert(core.material_override.render_priority > ring.material_override.render_priority)
    assert(ring.material_override.shader.get_shader_uniform_list().size() >= 30)
    inst.queue_free()

func _check_bounce(scene_path: String) -> void:
    var packed = load(scene_path)
    assert(packed is PackedScene, "Failed to load " + scene_path)
    var inst = packed.instantiate()
    root.add_child(inst)
    var sparks = inst.get_node("BounceSparks")
    var pm = sparks.process_material
    assert(sparks is GPUParticles3D and pm is ParticleProcessMaterial)
    assert(pm.collision_mode == ParticleProcessMaterial.COLLISION_RIGID)
    assert(is_equal_approx(pm.collision_bounce, 0.55))
    assert(is_equal_approx(pm.collision_friction, 0.25))
    assert(is_equal_approx(sparks.position.y, 0.8))
    assert(is_equal_approx(pm.emission_shape_offset.y, 0.06))
    var cue_node = inst.get_node("CompanionCueEmitter")
    assert(cue_node != null and cue_node.is_inside_tree())
    # Silent with zero listeners:
    cue_node.start_cues()
    cue_node._process(0.18)
    await process_frame
    # Active with signal + group listener:
    var listener := CueListener.new()
    listener.add_to_group("vfx_post_process_listeners")
    root.add_child(listener)
    var sig_hits: Array = []
    cue_node.vfx_cue_triggered.connect(func(cid, ckind, pos, strength, params):
        sig_hits.append([cid, ckind, strength])
    )
    cue_node.start_cues()
    cue_node._process(0.1875)
    assert(sig_hits.size() >= 1 and sig_hits[0][0] == "impact_chroma_pulse")
    await process_frame
    assert(listener.received.size() >= 1 and listener.received[0][1] == "camera_chromatic_impulse")
    assert(listener.received[0][3] > 0.9)
    listener.queue_free()
    inst.queue_free()

func _check_full_spectrum(scene_path: String) -> void:
    var packed = load(scene_path)
    assert(packed is PackedScene, "Failed to load " + scene_path)
    var inst = packed.instantiate()
    root.add_child(inst)
    var crack = inst.get_node("GroundCrack")
    var ring = inst.get_node("RefractRing")
    var ribbon = inst.get_node("ArcRibbon")
    var tube = inst.get_node("TubeSparkTrail")
    var sparks = inst.get_node("BounceSparks")
    var core = inst.get_node("GlowCore")
    var cue_node = inst.get_node("CompanionCueEmitter")
    assert(crack is GPUParticles3D and crack.material_override is ShaderMaterial)
    assert(crack.material_override.render_priority <= -3)
    assert(ring.material_override.render_priority <= -2)
    assert(crack.material_override.render_priority < ring.material_override.render_priority)
    assert(core.material_override.render_priority > ring.material_override.render_priority)
    assert(crack.material_override.shader.get_shader_uniform_list().size() >= 25)
    assert(ribbon is GPUParticles3D and ribbon.trail_enabled and is_equal_approx(ribbon.trail_lifetime, 0.35))
    assert(ribbon.draw_pass_1 is RibbonTrailMesh and ribbon.draw_pass_1.sections == 10 and ribbon.draw_pass_1.material != null)
    assert(tube is GPUParticles3D and tube.trail_enabled and tube.draw_pass_1 is TubeTrailMesh and tube.draw_pass_1.sections == 6)
    assert(sparks.process_material.collision_mode == ParticleProcessMaterial.COLLISION_RIGID)
    assert(cue_node != null and cue_node.is_inside_tree())
    var listener := CueListener.new()
    listener.add_to_group("vfx_post_process_listeners")
    root.add_child(listener)
    cue_node.start_cues()
    cue_node._process(0.1875)
    await process_frame
    assert(listener.received.size() >= 1)
    listener.queue_free()
    inst.queue_free()

func _initialize() -> void:
    await process_frame
    _check_shock("res://bundles/ShockRefract_UE_CC0/effect.tscn")
    _check_shock("res://effects/UE_CC0/ShockRefract_UE_CC0.tscn")
    await _check_bounce("res://bundles/SparkBounce_UE_CC0/effect.tscn")
    await _check_bounce("res://effects/UE_CC0/SparkBounce_UE_CC0.tscn")
    await _check_full_spectrum("res://bundles/FullSpectrum_UE_CC0/effect.tscn")
    await _check_full_spectrum("res://effects/UE_CC0/FullSpectrum_UE_CC0.tscn")
    print("UE_V11_GODOT_SMOKE_OK")
    quit()
''',
                encoding="utf8",
            )
            godot_bin = os.environ["GODOT_BIN"]
            for phase, flags in (
                ("import", ["--editor", "--import"]),
                ("load", ["--script", "smoke_ue_v11.gd", "--quit-after", "15"]),
            ):
                log = root.parent / f"{root.name}-{phase}.log"
                self.addCleanup(log.unlink, missing_ok=True)
                run = subprocess.run(
                    [godot_bin, "--headless", "--path", str(root), "--log-file", str(log), *flags],
                    capture_output=True,
                    timeout=90,
                )
                output = (run.stdout + run.stderr).decode("utf8", "replace")
                self.assertEqual(run.returncode, 0, f"{phase} failed:\n{output}")
                self.assertNotIn("ERROR:", output, f"{phase} reported errors:\n{output}")
                self.assertNotIn("SCRIPT ERROR:", output, f"{phase} reported script errors:\n{output}")
            self.assertIn("UE_V11_GODOT_SMOKE_OK", output)


if __name__ == "__main__":
    unittest.main()
