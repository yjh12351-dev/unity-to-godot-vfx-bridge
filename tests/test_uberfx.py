"""Regression checks for the Bridge UberFXSG material contract and end-to-end conversion."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from vfx_ir_bridge.converter import convert, verify_bundle
from vfx_ir_bridge.uberfx import (
    authoritative_opacity,
    has_active_distortion,
    map_uberfx_properties,
    normalize_uberfx_material,
)
from scripts.author_shuriken import (
    UBERFX_SHADERGRAPH_CC0,
    _arcane_orb_png,
    _guid,
    _meta,
    _noise_tile_png,
    _particle_system,
    _radial_mask_png,
    _renderer,
    _swirl_flow_png,
    _texture_meta,
    _transform,
    _uberfx_material,
    _game_object,
)


def _write_minimal_uberfx_project(root: Path, *, shader_name: str = 'UberFXSG.shadergraph',
                                  with_panning: bool = True, custom_data: bool = True) -> Path:
    assets = root / 'Assets' / 'Bridge'
    assets.mkdir(parents=True, exist_ok=True)
    shader_guid = _guid(shader_name)
    (assets / shader_name).write_text(UBERFX_SHADERGRAPH_CC0, encoding='utf-8', newline='\n')
    (assets / f'{shader_name}.meta').write_text(_meta('ScriptedImporter', shader_name), encoding='utf-8', newline='\n')
    for fname, data in (
        ('arcane_orb.png', _arcane_orb_png()),
        ('noise_tile.png', _noise_tile_png()),
        ('radial_mask.png', _radial_mask_png()),
        ('swirl_flow.png', _swirl_flow_png()),
    ):
        (assets / fname).write_bytes(data)
        (assets / f'{fname}.meta').write_text(_texture_meta(fname), encoding='utf-8', newline='\n')
    mat = _uberfx_material(
        'TestUberMat', 'arcane_orb.png',
        detail_noise='noise_tile.png',
        alpha_override='radial_mask.png' if with_panning else None,
        flow='swirl_flow.png' if with_panning else None,
        additive=True,
        floats={'p_DisolveSoftness': 0.1, 'p_DistortionIntensity': 0.05 if with_panning else 0.0},
        colors={'p_MainTexturePanning': (0.1, -0.2, 0, 0), 'p_Disolve_Fade_Range': (0.1, 0.9, 0, 0)} if with_panning else None,
    ).replace(_guid('UberFXSG.shadergraph'), shader_guid)
    (assets / 'TestUberMat.mat').write_text(mat, encoding='utf-8', newline='\n')
    (assets / 'TestUberMat.mat.meta').write_text(_meta('NativeFormatImporter', 'TestUberMat.mat'), encoding='utf-8', newline='\n')
    kind = 'arcane_core' if custom_data else 'rune_motes'
    prefab_text = (
        '%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n'
        + _game_object(1000, 'Effect', [4000])
        + _transform(4000, 1000, 0, 4100)
        + _game_object(1100, 'UberLayer', [4100, 198000, 199000])
        + _transform(4100, 1100, 4000)
        + _particle_system(198000, 1100, kind=kind, custom_data_override=1 if custom_data else None)
        + _renderer(199000, 1100, 'TestUberMat.mat', order=0)
    )
    prefab = assets / 'Effect.prefab'
    prefab.write_text(prefab_text, encoding='utf-8', newline='\n')
    (assets / 'Effect.prefab.meta').write_text(_meta('PrefabImporter', 'Effect.prefab'), encoding='utf-8', newline='\n')
    return prefab


class UberFXTests(unittest.TestCase):
    def test_unity_aliases_map_to_stable_uniform_names(self):
        mapped = map_uberfx_properties({
            "p_MainTexturePanning": [0.25, -0.5],
            "p_DetailNoisePanning": {"x": 0.75, "y": 0.125},
            "p_Disolve_Fade_Range": [0.1, 0.9],
            "p_StraightWhiteAlpha": 1,
        })
        self.assertEqual(mapped["scroll_speed"], (0.25, -0.5))
        self.assertEqual(mapped["detail_scroll_speed"], (0.75, 0.125))
        self.assertEqual(mapped["dissolve_fade_range"], (0.1, 0.9))
        self.assertEqual(mapped["straight_white_alpha"], 1.0)

    def test_explicit_fixture_flags_survive_normalization(self):
        material = normalize_uberfx_material({
            "blend": "add",
            "pattern": "uberfxsg",
            "alpha_override": "asset_alpha",
            "parameters": {"alpha_override_enabled": 0.0},
        })
        self.assertEqual(material["parameters"]["alpha_override_enabled"], 0.0)
        self.assertIsInstance(material["parameters"]["scroll_speed"], list)

    def test_distortion_requires_strength_and_flow(self):
        material = normalize_uberfx_material({
            "blend": "add",
            "pattern": "uberfxsg",
            "flow": "asset_flow",
            "parameters": {"distortion_strength": 0.2},
        })
        self.assertTrue(has_active_distortion(material))
        material["flow"] = None
        self.assertFalse(has_active_distortion(material))

    def test_opacity_curve_is_authoritative(self):
        curve = [[0.0, 1.0], [1.0, 0.0]]
        self.assertEqual(authoritative_opacity({"appearance": {"opacity": curve}}), curve)
        with self.assertRaises(ValueError):
            authoritative_opacity({"appearance": {}})

    def test_end_to_end_uberfxsg_convert_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            prefab = _write_minimal_uberfx_project(base / 'unity', with_panning=True, custom_data=False)
            out = base / 'godot_out'
            report = convert(prefab, base / 'unity' / 'Assets', out, name='SynthUber')
            self.assertEqual(report['status'], 'converted')
            self.assertEqual(report['runtime_contracts'], [])
            self.assertTrue((out / 'vfx_uberfxsg_add_0_srgb.gdshader').is_file())
            tscn = (out / 'effect.tscn').read_text(encoding='utf-8')
            self.assertIn('shader_parameter/distortion_strength = 0.05\n', tscn)
            self.assertIn('shader_parameter/src_alpha = 1\n', tscn)
            self.assertNotIn('shader_parameter/src_alpha = true', tscn)
            self.assertEqual(len(json.loads((out / 'ir.json').read_bytes())['resources']), 4)
            self.assertEqual(verify_bundle(out)['status'], 'pass')

    def test_custom_data_and_missing_flow_are_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            custom = _write_minimal_uberfx_project(base / 'custom', with_panning=True, custom_data=True)
            report = convert(custom, base / 'custom' / 'Assets', base / 'custom_out', name='CustomData', strict=True)
            self.assertEqual(report['status'], 'blocked')
            self.assertTrue(any('custom-data writer' in row['detail'] for row in report['runtime_contracts']))

            # Default reliable mode maps CustomDataModule dissolve cleanly and emits runnable scene.
            rel_out = base / 'custom_reliable'
            rel_report = convert(custom, base / 'custom' / 'Assets', rel_out, name='CustomDataRel')
            self.assertIn(rel_report['status'], ('converted', 'ok_with_warnings'))
            self.assertTrue((rel_out / 'effect.tscn').is_file())
            self.assertIn('shader_parameter/custom_data_dissolve = 1\n', (rel_out / 'effect.tscn').read_text(encoding='utf-8'))
            self.assertEqual(verify_bundle(rel_out)['status'], 'pass')

            missing = _write_minimal_uberfx_project(base / 'missing', with_panning=False, custom_data=False)
            material = missing.parent / 'TestUberMat.mat'
            material.write_text(material.read_text(encoding='utf8').replace(
                'p_DistortionIntensity: 0.0', 'p_DistortionIntensity: 0.2'), encoding='utf8', newline='\n')
            report = convert(missing, missing.parents[1], base / 'missing_out', name='MissingFlow', strict=True)
            self.assertEqual(report['status'], 'blocked')
            self.assertTrue(any('flow texture' in row['detail'] for row in report['runtime_contracts']))

    def test_uberfx_texture_encoding_is_specialized_per_sampler(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            prefab = _write_minimal_uberfx_project(base / 'unity', with_panning=True, custom_data=False)
            detail_meta = base / 'unity' / 'Assets' / 'Bridge' / 'noise_tile.png.meta'
            detail_meta.write_text(detail_meta.read_text(encoding='utf8').replace('sRGBTexture: 1', 'sRGBTexture: 0'),
                                   encoding='utf8', newline='\n')
            out = base / 'godot_out'
            report = convert(prefab, base / 'unity' / 'Assets', out, name='LinearDetail')
            self.assertEqual(report['status'], 'converted')
            shader_path = out / 'vfx_uberfxsg_add_0_srgb_linear_srgb_srgb.gdshader'
            self.assertTrue(shader_path.is_file())
            shader = shader_path.read_text(encoding='utf8')
            self.assertIn('uniform sampler2D main_texture : source_color,', shader)
            self.assertNotIn('uniform sampler2D detail_noise : source_color,', shader)
            self.assertIn('uniform sampler2D flow_texture : source_color,', shader)

    def test_uberfxsg_minimal_material_without_optional_panning(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            prefab = _write_minimal_uberfx_project(base / 'unity', with_panning=False, custom_data=False)
            out = base / 'godot_out'
            report = convert(prefab, base / 'unity' / 'Assets', out, name='MinUber')
            self.assertEqual(report['status'], 'converted')
            self.assertEqual(report['runtime_contracts'], [])
            self.assertEqual(verify_bundle(out)['status'], 'pass')

    def test_unknown_shadergraph_and_custom_data_remain_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            prefab = _write_minimal_uberfx_project(base / 'unity', shader_name='UnknownCustom.shadergraph',
                                                   with_panning=True, custom_data=True)
            out = base / 'godot_out'
            report = convert(prefab, base / 'unity' / 'Assets', out, name='BlockedGraph', strict=True)
            self.assertEqual(report['status'], 'blocked')
            details = {item['detail'] for item in report['runtime_contracts']}
            self.assertIn('ShaderGraph requires graph translation', details)
            self.assertIn('CustomDataModule requires a translated material input', details)

            # Default reliable mode auto-selects uberfxsg for multi-slot ShaderGraph and emits effect.tscn.
            rel = base / 'godot_reliable'
            rel_report = convert(prefab, base / 'unity' / 'Assets', rel, name='ReliableGraph')
            self.assertEqual(rel_report['status'], 'ok_with_warnings')
            self.assertTrue((rel / 'effect.tscn').is_file())
            self.assertEqual(verify_bundle(rel)['status'], 'pass')


if __name__ == "__main__":
    unittest.main()
