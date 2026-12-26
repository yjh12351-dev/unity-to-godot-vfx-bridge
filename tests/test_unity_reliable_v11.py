"""Synthetic CC0 tests for reliable offline Unity -> VFX-IR v1.1 -> Godot 4 conversion."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import zlib

from PIL import Image

from adapters.godot4.mesh_asset import MeshDecodeError, load_mesh
from adapters.unity_urp.unity_yaml import parse_prefab
from scripts.author_shuriken import _guid, _meta, _texture_meta
from vfx_ir_bridge.__main__ import main as cli_main
from vfx_ir_bridge.converter import convert, verify_bundle


def _png_bytes(size=(16, 16), mode='RGBA', color=(255, 160, 40, 255), radial_alpha=False) -> bytes:
    img = Image.new(mode, size, color)
    if radial_alpha and mode == 'RGBA':
        w, h = size
        cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
        for y in range(h):
            for x in range(w):
                d = math.hypot((x - cx) / max(cx, 1.0), (y - cy) / max(cy, 1.0))
                a = int(max(0.0, min(1.0, 1.0 - d)) * 255)
                img.putpixel((x, y), (color[0], color[1], color[2], a))
    buf = BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()


def _pack_fbx_prop(code: str, value) -> bytes:
    bcode = code.encode('ascii')
    if code == 'S':
        raw = value.encode('utf-8')
        return bcode + struct.pack('<I', len(raw)) + raw
    if code == 'I':
        return bcode + struct.pack('<i', int(value))
    if code == 'L':
        return bcode + struct.pack('<q', int(value))
    if code == 'D':
        return bcode + struct.pack('<d', float(value))
    if code in ('d', 'i'):
        arr_fmt = '<d' if code == 'd' else '<i'
        raw = b''.join(struct.pack(arr_fmt, v) for v in value)
        return bcode + struct.pack('<III', len(value), 0, len(raw)) + raw
    if code == 'd_zlib':
        raw = b''.join(struct.pack('<d', v) for v in value)
        comp = zlib.compress(raw)
        return b'd' + struct.pack('<III', len(value), 1, len(comp)) + comp
    raise ValueError(f'Unsupported test prop code {code}')


def _pack_fbx_node(name: str, props: list[tuple[str, object]], children: list[bytes], *, version: int = 7400, start_offset: int = 0) -> bytes:
    wide = version >= 7500
    hdr_fmt = '<QQQB' if wide else '<IIIB'
    hdr_size = 25 if wide else 13
    name_bytes = name.encode('utf-8')
    prop_blob = b''.join(_pack_fbx_prop(c, v) for c, v in props)
    child_start = start_offset + hdr_size + len(name_bytes) + len(prop_blob)
    child_blob = b''
    if children:
        # Rebuild children with accurate offsets if passed as callables.
        cur = child_start
        parts = []
        for item in children:
            chunk = item(cur) if callable(item) else item
            parts.append(chunk)
            cur += len(chunk)
        parts.append(b'\x00' * hdr_size)
        child_blob = b''.join(parts)
    end_offset = child_start + len(child_blob)
    header = struct.pack(hdr_fmt, end_offset, len(props), len(prop_blob), len(name_bytes))
    return header + name_bytes + prop_blob + child_blob


def _make_synthetic_binary_fbx(
    *,
    version: int = 7400,
    unit_scale_factor: float = 1.0,
    compress_vertices: bool = False,
    radius_units: float = 100.0,
) -> bytes:
    """Build a minimal valid CC0 binary FBX quad ring/plate mesh."""
    magic = b'Kaydara FBX Binary  \x00\x1a\x00' + struct.pack('<I', version)
    r = float(radius_units)
    verts = [-r, -r, 0.0, r, -r, 0.0, r, r, 0.0, -r, r, 0.0]
    pvi = [0, 1, 2, -4]  # one quad (0, 1, 2, 3), ~(-4) == 3
    uvs = [0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0]
    uv_idx = [0, 1, 2, 3]
    normals = [0.0, 0.0, 1.0] * 4

    def p_node(key: str, typ: str, val_code: str, val):
        return lambda off: _pack_fbx_node(
            'P',
            [('S', key), ('S', typ), ('S', ''), ('S', ''), (val_code, val)],
            [],
            version=version,
            start_offset=off,
        )

    global_settings = lambda off: _pack_fbx_node(
        'GlobalSettings',
        [],
        [
            lambda o: _pack_fbx_node(
                'Properties70',
                [],
                [
                    p_node('UnitScaleFactor', 'double', 'D', unit_scale_factor),
                    p_node('UpAxis', 'int', 'I', 1),
                    p_node('UpAxisSign', 'int', 'I', 1),
                ],
                version=version,
                start_offset=o,
            )
        ],
        version=version,
        start_offset=off,
    )

    uv_layer = lambda off: _pack_fbx_node(
        'LayerElementUV',
        [('I', 0)],
        [
            lambda o: _pack_fbx_node('MappingInformationType', [('S', 'ByPolygonVertex')], [], version=version, start_offset=o),
            lambda o: _pack_fbx_node('ReferenceInformationType', [('S', 'IndexToDirect')], [], version=version, start_offset=o),
            lambda o: _pack_fbx_node('UV', [('d', uvs)], [], version=version, start_offset=o),
            lambda o: _pack_fbx_node('UVIndex', [('i', uv_idx)], [], version=version, start_offset=o),
        ],
        version=version,
        start_offset=off,
    )

    norm_layer = lambda off: _pack_fbx_node(
        'LayerElementNormal',
        [('I', 0)],
        [
            lambda o: _pack_fbx_node('MappingInformationType', [('S', 'ByPolygonVertex')], [], version=version, start_offset=o),
            lambda o: _pack_fbx_node('ReferenceInformationType', [('S', 'Direct')], [], version=version, start_offset=o),
            lambda o: _pack_fbx_node('Normals', [('d', normals)], [], version=version, start_offset=o),
        ],
        version=version,
        start_offset=off,
    )

    geom_node = lambda off: _pack_fbx_node(
        'Geometry',
        [('L', 1001), ('S', 'QuadPlate\x00\x01Geometry'), ('S', 'Mesh')],
        [
            lambda o: _pack_fbx_node('Vertices', [('d_zlib' if compress_vertices else 'd', verts)], [], version=version, start_offset=o),
            lambda o: _pack_fbx_node('PolygonVertexIndex', [('i', pvi)], [], version=version, start_offset=o),
            uv_layer,
            norm_layer,
        ],
        version=version,
        start_offset=off,
    )

    model_node = lambda off: _pack_fbx_node(
        'Model',
        [('L', 2001), ('S', 'QuadPlate\x00\x01Model'), ('S', 'Mesh')],
        [
            lambda o: _pack_fbx_node(
                'Properties70',
                [],
                [
                    lambda o2: _pack_fbx_node(
                        'P',
                        [('S', 'Lcl Scaling'), ('S', 'Lcl Scaling'), ('S', ''), ('S', 'A'), ('D', 1.0), ('D', 1.0), ('D', 1.0)],
                        [],
                        version=version,
                        start_offset=o2,
                    )
                ],
                version=version,
                start_offset=o,
            )
        ],
        version=version,
        start_offset=off,
    )

    objects_node = lambda off: _pack_fbx_node('Objects', [], [geom_node, model_node], version=version, start_offset=off)
    conns_node = lambda off: _pack_fbx_node(
        'Connections',
        [],
        [
            lambda o: _pack_fbx_node('C', [('S', 'OO'), ('L', 1001), ('L', 2001)], [], version=version, start_offset=o),
            lambda o: _pack_fbx_node('C', [('S', 'OO'), ('L', 2001), ('L', 0)], [], version=version, start_offset=o),
        ],
        version=version,
        start_offset=off,
    )

    cur = len(magic)
    chunks = [magic]
    for builder in (global_settings, objects_node, conns_node):
        chunk = builder(cur)
        chunks.append(chunk)
        cur += len(chunk)
    chunks.append(b'\x00' * (25 if version >= 7500 else 13))
    return b''.join(chunks)


def _base_prefab(
    mat_guid: str,
    *,
    extra_ps: str = '',
    render_mode: int = 0,
    extra_renderer: str = '',
    extra_materials: list[str] | None = None,
    extra_docs: str = '',
) -> str:
    mats = [f'  - {{fileID: 2100000, guid: {mat_guid}, type: 2}}']
    for mg in extra_materials or []:
        mats.append(f'  - {{fileID: 2100000, guid: {mg}, type: 2}}')
    mat_block = '\n'.join(mats)
    return (
        '%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n'
        '--- !u!1 &10\nGameObject:\n  m_Name: Root\n  m_IsActive: 1\n'
        '--- !u!4 &11\nTransform:\n  m_GameObject: {fileID: 10}\n  m_LocalPosition: {x: 0, y: 0, z: 0}\n'
        '  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}\n  m_LocalScale: {x: 1, y: 1, z: 1}\n  m_Father: {fileID: 0}\n'
        '--- !u!198 &12\nParticleSystem:\n  m_GameObject: {fileID: 10}\n  randomSeed: 77\n  autoRandomSeed: 0\n'
        '  lengthInSec: 2.0\n  looping: 0\n  playOnAwake: 1\n'
        f'{extra_ps}'
        '  InitialModule:\n    enabled: 1\n    startLifetime: {scalar: 1.0}\n    startSpeed: {scalar: 2.0}\n'
        '    startSize: {scalar: 0.5}\n    startColor: {minMaxState: 0, maxColor: {r: 1, g: 1, b: 1, a: 1}}\n'
        '  EmissionModule:\n    enabled: 1\n    rateOverTime: {scalar: 0}\n'
        '    m_Bursts:\n    - {time: 0, countCurve: {scalar: 8}, cycleCount: 1, repeatInterval: 0.1, probability: 1}\n'
        '  ShapeModule:\n    enabled: 1\n    type: 0\n    radius: {value: 0.5}\n'
        '--- !u!199 &13\nParticleSystemRenderer:\n  m_GameObject: {fileID: 10}\n'
        f'  m_RenderMode: {render_mode}\n'
        f'{extra_renderer}'
        '  m_Materials:\n'
        f'{mat_block}\n'
        f'{extra_docs}'
    )


class UnityReliableV11Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='unity_rel_v11_')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.assets = self.root / 'UnityProj' / 'Assets'
        self.assets.mkdir(parents=True)

    def _write_asset(self, rel: str, data: str | bytes, importer: str = 'NativeFormatImporter') -> str:
        path = self.assets / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            path.write_bytes(data)
        else:
            path.write_text(data, encoding='utf-8', newline='\n')
        guid = _guid(rel)
        if rel.endswith('.png'):
            meta = _texture_meta(rel)
        else:
            meta = _meta(importer, rel)
        path.with_name(path.name + '.meta').write_text(meta, encoding='utf-8', newline='\n')
        return guid

    def test_custom_shader_static_blend_cull_zwrite_and_legacy_2x_tint(self):
        shader_code = '''Shader "Custom/AdditiveGlow" {
            Properties {
                _MainTex ("Main", 2D) = "white" {}
                _TintColor ("Tint", Color) = (0.5, 0.5, 0.5, 0.5)
            }
            SubShader {
                Tags { "Queue"="Transparent" "RenderType"="Transparent" }
                Blend SrcAlpha One
                Cull Back
                ZWrite Off
                Pass {
                    CGPROGRAM
                    fixed4 frag(v2f i) : SV_Target {
                        return 2.0 * i.color * _TintColor * tex2D(_MainTex, i.uv);
                    }
                    ENDCG
                }
            }
        }'''
        sh_guid = self._write_asset('Shaders/AddGlow.shader', shader_code, 'ShaderImporter')
        tex_guid = self._write_asset('Tex/spark.png', _png_bytes(radial_alpha=True))
        # Material intentionally omits _SrcBlend, _DstBlend, _Blend!
        mat_yaml = (
            '--- !u!21 &2100000\nMaterial:\n'
            f'  m_Shader: {{fileID: 4800000, guid: {sh_guid}, type: 3}}\n'
            '  m_SavedProperties:\n'
            '    m_TexEnvs:\n'
            f'    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_guid}, type: 3}}\n'
            '        m_Scale: {x: 1, y: 1}\n        m_Offset: {x: 0, y: 0}\n'
            '    m_Floats: []\n'
            '    m_Colors:\n    - _TintColor: {r: 1.0, g: 0.6, b: 0.2, a: 1.0}\n'
        )
        mat_guid = self._write_asset('Mats/AddGlow.mat', mat_yaml)
        self._write_asset('Prefabs/AddGlow.prefab', _base_prefab(mat_guid), 'PrefabImporter')

        out = self.root / 'out_add'
        report = convert(self.assets / 'Prefabs/AddGlow.prefab', self.assets, out, name='AddGlowTest')
        self.assertEqual(report['status'], 'ok_with_warnings')
        self.assertEqual(report['scene'], 'effect.tscn')
        self.assertEqual(verify_bundle(out)['status'], 'pass')

        ir = json.loads((out / 'ir.json').read_bytes())
        mat = ir['layers'][0]['appearance']['material']
        self.assertEqual(mat['blend'], 'add')
        self.assertEqual(mat['cull'], 'back')
        self.assertTrue(mat['src_alpha'])
        self.assertAlmostEqual(mat['parameters']['intensity'], 2.0)

        shader_files = list(out.glob('vfx_add_0_srgb_cullback.gdshader'))
        self.assertEqual(len(shader_files), 1)
        gdshader = shader_files[0].read_text(encoding='utf-8')
        self.assertIn('blend_add', gdshader)
        self.assertIn('cull_back', gdshader)
        self.assertIn('EMISSION = rgb;', gdshader)

    def test_multislot_custom_material_hdr_and_opaque_rgb_luma_alpha(self):
        sh_guid = self._write_asset('Shaders/MultiSlot.shader', 'Shader "Custom/Multi" { SubShader { Blend One One } }', 'ShaderImporter')
        # Opaque RGB texture (no alpha channel -> straight_white_alpha must activate!)
        main_guid = self._write_asset('Tex/rgb_flame.png', _png_bytes(mode='RGB', color=(220, 120, 30)))
        noise_guid = self._write_asset('Tex/noise.png', _png_bytes(mode='RGB', color=(140, 140, 140)))
        mask_guid = self._write_asset('Tex/mask.png', _png_bytes(radial_alpha=True))
        mat_yaml = (
            '--- !u!21 &2100000\nMaterial:\n'
            f'  m_Shader: {{fileID: 4800000, guid: {sh_guid}, type: 3}}\n'
            '  m_SavedProperties:\n'
            '    m_TexEnvs:\n'
            f'    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {main_guid}, type: 3}}\n'
            f'    - _Noise:\n        m_Texture: {{fileID: 2800000, guid: {noise_guid}, type: 3}}\n'
            f'    - _Mask:\n        m_Texture: {{fileID: 2800000, guid: {mask_guid}, type: 3}}\n'
            '    m_Floats:\n    - _Intensity: 2.5\n    - _Dissolve: 0.15\n'
            '    m_Colors:\n'
            '    - _BaseColor: {r: 1, g: 1, b: 1, a: 1}\n'
            '    - _EmissionColor: {r: 4.0, g: 1.5, b: 0.2, a: 1}\n'
            '    - _SpeedMainTexUVNoiseZW: {r: 0.2, g: -0.4, b: 0.1, a: 0.3}\n'
        )
        mat_guid = self._write_asset('Mats/Multi.mat', mat_yaml)
        self._write_asset('Prefabs/Multi.prefab', _base_prefab(mat_guid), 'PrefabImporter')

        out = self.root / 'out_multi'
        report = convert(self.assets / 'Prefabs/Multi.prefab', self.assets, out, name='MultiSlotTest')
        self.assertEqual(report['status'], 'ok_with_warnings')
        self.assertEqual(verify_bundle(out)['status'], 'pass')

        ir = json.loads((out / 'ir.json').read_bytes())
        app = ir['layers'][0]['appearance']
        mat = app['material']
        self.assertEqual(mat['pattern'], 'uberfxsg')
        self.assertEqual(mat['blend'], 'add')
        self.assertFalse(mat['src_alpha'])
        self.assertTrue(mat['straight_white_alpha'])
        self.assertIn('detail_noise', mat)
        self.assertIn('alpha_override', mat)
        # Linear HDR color > 1.0 preserved without clamping or double-gamma explosion.
        self.assertAlmostEqual(app['color_linear'][0], 4.0)
        self.assertAlmostEqual(app['color_linear'][1], 1.5)
        self.assertAlmostEqual(mat['parameters']['intensity'], 2.5)
        self.assertEqual(mat['parameters']['scroll_speed'], [0.2, -0.4])
        self.assertEqual(mat['parameters']['detail_scroll_speed'], [0.1, 0.3])

        tscn = (out / 'effect.tscn').read_text(encoding='utf-8')
        self.assertIn('shader_parameter/straight_white_alpha = 1\n', tscn)
        self.assertIn('shader_parameter/intensity = 2.5\n', tscn)
        self.assertEqual(report['shader_translation_hints']['layer_0']['shader_primitive'], 'uberfxsg')

    def test_grabpass_distortion_material_emits_vfx_refract_priority_minus2(self):
        shader_code = '''Shader "Custom/ShockDistort" {
            Properties {
                _MainTex ("Mask", 2D) = "white" {}
                _BumpMap ("Normal", 2D) = "bump" {}
                _BumpAmt ("Distortion", Range(0, 128)) = 24
            }
            SubShader {
                Tags { "Queue"="Transparent" }
                GrabPass { "_GrabTexture" }
                Pass {
                    CGPROGRAM
                    sampler2D _GrabTexture;
                    ENDCG
                }
            }
        }'''
        sh_guid = self._write_asset('Shaders/Distort.shader', shader_code, 'ShaderImporter')
        mask_guid = self._write_asset('Tex/ring_mask.png', _png_bytes(radial_alpha=True))
        bump_guid = self._write_asset('Tex/ripple_nrm.png', _png_bytes(mode='RGB', color=(128, 128, 255)))
        mat_yaml = (
            '--- !u!21 &2100000\nMaterial:\n'
            f'  m_Shader: {{fileID: 4800000, guid: {sh_guid}, type: 3}}\n'
            '  m_SavedProperties:\n'
            '    m_TexEnvs:\n'
            f'    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {mask_guid}, type: 3}}\n'
            f'    - _BumpMap:\n        m_Texture: {{fileID: 2800000, guid: {bump_guid}, type: 3}}\n'
            '    m_Floats:\n    - _BumpAmt: 28.0\n    m_Colors: []\n'
        )
        mat_guid = self._write_asset('Mats/Distort.mat', mat_yaml)
        self._write_asset('Prefabs/Distort.prefab', _base_prefab(mat_guid), 'PrefabImporter')

        out = self.root / 'out_refract'
        report = convert(self.assets / 'Prefabs/Distort.prefab', self.assets, out, name='DistortTest')
        self.assertEqual(report['status'], 'ok_with_warnings')
        self.assertEqual(verify_bundle(out)['status'], 'pass')

        ir = json.loads((out / 'ir.json').read_bytes())
        refrac = ir['layers'][0]['appearance']['material'].get('refraction')
        self.assertIsNotNone(refrac)
        self.assertEqual(refrac['mode'], 'flow')
        self.assertAlmostEqual(refrac['strength'], 28.0 / 400.0, places=4)

        self.assertTrue(list(out.glob('vfx_refract_*.gdshader')))
        tscn = (out / 'effect.tscn').read_text(encoding='utf-8')
        self.assertIn('render_priority = -2\n', tscn)
        self.assertEqual(report['shader_translation_hints']['layer_0']['shader_primitive'], 'refraction')

    def test_fresnel_shield_material_emits_fresnel_uniforms(self):
        shader_code = '''Shader "Custom/EnergyShield" {
            Properties {
                _MainTex ("Hex", 2D) = "white" {}
                _FresnelPower ("Fresnel Power", Range(0.5, 8)) = 3.5
                _RimIntensity ("Rim Intensity", Float) = 1.8
            }
            SubShader {
                Tags { "Queue"="Transparent" }
                Blend SrcAlpha One
                Cull Off
                ZWrite Off
                Pass {
                    CGPROGRAM
                    float f = pow(1.0 - saturate(dot(N, V)), _FresnelPower);
                    ENDCG
                }
            }
        }'''
        sh_guid = self._write_asset('Shaders/Shield.shader', shader_code, 'ShaderImporter')
        tex_guid = self._write_asset('Tex/hex.png', _png_bytes(radial_alpha=True))
        mat_yaml = (
            '--- !u!21 &2100000\nMaterial:\n'
            f'  m_Shader: {{fileID: 4800000, guid: {sh_guid}, type: 3}}\n'
            '  m_SavedProperties:\n'
            '    m_TexEnvs:\n'
            f'    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_guid}, type: 3}}\n'
            '    m_Floats:\n    - _FresnelPower: 3.5\n    - _RimIntensity: 1.8\n'
            '    m_Colors:\n    - _BaseColor: {r: 0.2, g: 0.8, b: 1.0, a: 1.0}\n'
        )
        mat_guid = self._write_asset('Mats/Shield.mat', mat_yaml)
        extra_renderer = '  m_Mesh: {fileID: 10207, guid: 0000000000000000e000000000000000, type: 0}\n'
        self._write_asset('Prefabs/Shield.prefab', _base_prefab(mat_guid, render_mode=4, extra_renderer=extra_renderer), 'PrefabImporter')

        out = self.root / 'out_fresnel'
        report = convert(self.assets / 'Prefabs/Shield.prefab', self.assets, out, name='ShieldTest')
        self.assertEqual(report['status'], 'ok_with_warnings')
        self.assertEqual(verify_bundle(out)['status'], 'pass')

        tscn = (out / 'effect.tscn').read_text(encoding='utf-8')
        self.assertIn('shader_parameter/fresnel_power = 3.5\n', tscn)
        self.assertIn('shader_parameter/fresnel_intensity = 1.8\n', tscn)
        self.assertEqual(report['shader_translation_hints']['layer_0']['shader_primitive'], 'fresnel')

    def test_trail_module_with_second_material_emits_ribbon_trail_layer(self):
        tex_main = self._write_asset('Tex/dot.png', _png_bytes(radial_alpha=True))
        tex_trail = self._write_asset('Tex/ribbon.png', _png_bytes(radial_alpha=True, color=(80, 200, 255, 255)))
        mat0 = (
            '--- !u!21 &2100000\nMaterial:\n'
            '  m_Shader: {fileID: 10753, guid: 0000000000000000f000000000000000, type: 0}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_main}, type: 3}}\n'
            '    m_Floats:\n    - _SrcBlend: 5\n    - _DstBlend: 1\n'
            '    m_Colors:\n    - _BaseColor: {r: 1, g: 0.9, b: 0.6, a: 1}\n'
        )
        mat1 = (
            '--- !u!21 &2100000\nMaterial:\n'
            '  m_Shader: {fileID: 10753, guid: 0000000000000000f000000000000000, type: 0}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_trail}, type: 3}}\n'
            '    m_Floats:\n    - _SrcBlend: 5\n    - _DstBlend: 1\n'
            '    m_Colors:\n    - _BaseColor: {r: 0.3, g: 0.8, b: 1.0, a: 0.9}\n'
        )
        m0_guid = self._write_asset('Mats/Main.mat', mat0)
        m1_guid = self._write_asset('Mats/Trail.mat', mat1)
        trail_yaml = (
            '  TrailModule:\n    enabled: 1\n    ratio: 1.0\n    lifetime: {scalar: 0.4}\n'
            '    minVertexDistance: 0.15\n    worldSpace: 1\n    dieWithParticles: 1\n'
            '    widthOverTrail: {scalar: 0.6}\n    inheritParticleColor: 1\n'
        )
        prefab_text = _base_prefab(m0_guid, extra_ps=trail_yaml, extra_materials=[m1_guid])
        self._write_asset('Prefabs/SlashTrail.prefab', prefab_text, 'PrefabImporter')

        out = self.root / 'out_trail'
        report = convert(self.assets / 'Prefabs/SlashTrail.prefab', self.assets, out, name='SlashTrailTest')
        self.assertEqual(report['status'], 'converted')
        self.assertEqual(set(report['nodes']), {'layer_0', 'layer_0_trail'})
        self.assertEqual(verify_bundle(out)['status'], 'pass')

        tscn = (out / 'effect.tscn').read_text(encoding='utf-8')
        self.assertIn('[node name="layer_0_trail" type="GPUParticles3D"', tscn)
        self.assertIn('trail_enabled = true\n', tscn)
        self.assertIn('type="RibbonTrailMesh"', tscn)
        self.assertEqual(report['shader_translation_hints']['layer_0_trail']['shader_primitive'], 'trail')

        # Also test RenderMode.None (5) trails-only emitter -> single ribbon layer.
        prefab_only = _base_prefab(m0_guid, extra_ps=trail_yaml, render_mode=5, extra_materials=[m1_guid])
        self._write_asset('Prefabs/TrailOnly.prefab', prefab_only, 'PrefabImporter')
        out_only = self.root / 'out_trail_only'
        rep_only = convert(self.assets / 'Prefabs/TrailOnly.prefab', self.assets, out_only, name='TrailOnlyTest')
        self.assertEqual(rep_only['status'], 'converted')
        self.assertEqual(set(rep_only['nodes']), {'layer_0'})
        self.assertIn('type="RibbonTrailMesh"', (out_only / 'effect.tscn').read_text(encoding='utf-8'))

    def test_pure_python_fbx_binary_ascii_and_meta_metre_normalization(self):
        # 1. Binary FBX 7400 (cm, 100 units radius -> 1.0 m) + .fbx.meta globalScale=1, useFileScale=1
        fbx_bytes = _make_synthetic_binary_fbx(version=7400, unit_scale_factor=1.0, compress_vertices=True, radius_units=100.0)
        fbx_path = self.assets / 'Meshes/RingPlate.fbx'
        fbx_path.parent.mkdir(parents=True, exist_ok=True)
        fbx_path.write_bytes(fbx_bytes)
        fbx_guid = _guid('Meshes/RingPlate.fbx')
        fbx_meta = (
            f'fileFormatVersion: 2\nguid: {fbx_guid}\nModelImporter:\n'
            '  meshes:\n    globalScale: 1\n    useFileScale: 1\n    fileScale: 0.01\n'
        )
        fbx_path.with_name('RingPlate.fbx.meta').write_text(fbx_meta, encoding='utf-8')

        mesh = load_mesh(fbx_path)
        xs = [v[0] for v in mesh['vertices']]
        self.assertAlmostEqual(min(xs), -1.0, places=5)
        self.assertAlmostEqual(max(xs), 1.0, places=5)
        self.assertEqual(len(mesh['indices']), 6)

        # 2. Binary FBX 7500 (64-bit offsets)
        fbx7500 = self.root / 'plate7500.fbx'
        fbx7500.write_bytes(_make_synthetic_binary_fbx(version=7500, unit_scale_factor=100.0, radius_units=0.5))
        m7500 = load_mesh(fbx7500)
        self.assertAlmostEqual(max(v[0] for v in m7500['vertices']), 0.5, places=5)

        # 3. ASCII FBX with Z-up (UpAxis=2 -> rotated into Y-up)
        ascii_fbx = self.root / 'zup.fbx'
        ascii_fbx.write_text(
            '; FBX 7.4.0 project file\n'
            'GlobalSettings: {\n'
            '  Properties70: {\n'
            '    P: "UnitScaleFactor", "double", "Number", "", 100\n'
            '    P: "UpAxis", "int", "Integer", "", 2\n'
            '    P: "UpAxisSign", "int", "Integer", "", 1\n'
            '  }\n'
            '}\n'
            'Objects: {\n'
            '  Geometry: 1, "Geometry::Tri", "Mesh" {\n'
            '    Vertices: *9 { a: 0,0,0, 1,0,0, 0,0,2 }\n'
            '    PolygonVertexIndex: *3 { a: 0,1,-3 }\n'
            '  }\n'
            '}\n',
            encoding='utf-8',
        )
        m_ascii = load_mesh(ascii_fbx)
        # Vertex (0, 0, 2) in Z-up becomes (0, 2, 0) in Godot Y-up!
        self.assertAlmostEqual(max(v[1] for v in m_ascii['vertices']), 2.0, places=5)

        # 4. End-to-end Unity prefab referencing RingPlate.fbx
        tex_guid = self._write_asset('Tex/plate.png', _png_bytes(radial_alpha=True))
        mat_yaml = (
            '--- !u!21 &2100000\nMaterial:\n'
            '  m_Shader: {fileID: 10753, guid: 0000000000000000f000000000000000, type: 0}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_guid}, type: 3}}\n'
            '    m_Floats:\n    - _SrcBlend: 5\n    - _DstBlend: 1\n    m_Colors: []\n'
        )
        mat_guid = self._write_asset('Mats/Plate.mat', mat_yaml)
        extra_renderer = f'  m_Mesh: {{fileID: 4300000, guid: {fbx_guid}, type: 3}}\n'
        self._write_asset('Prefabs/FbxMesh.prefab', _base_prefab(mat_guid, render_mode=4, extra_renderer=extra_renderer), 'PrefabImporter')

        out = self.root / 'out_fbx'
        report = convert(self.assets / 'Prefabs/FbxMesh.prefab', self.assets, out, name='FbxMeshTest')
        self.assertEqual(report['status'], 'converted')
        self.assertEqual(verify_bundle(out)['status'], 'pass')
        objs = list((out / 'assets').glob('*.obj'))
        self.assertEqual(len(objs), 1)
        staged = load_mesh(objs[0])
        self.assertAlmostEqual(max(v[0] for v in staged['vertices']), 1.0, places=5)

        # 5. Corrupt FBX gracefully falls back in default mode, blocks in strict mode
        bad_guid = self._write_asset('Meshes/Broken.fbx', b'NOT_AN_FBX_FILE', 'ModelImporter')
        self._write_asset('Prefabs/BadFbx.prefab', _base_prefab(mat_guid, render_mode=4, extra_renderer=f'  m_Mesh: {{fileID: 4300000, guid: {bad_guid}, type: 3}}\n'), 'PrefabImporter')
        out_bad_rel = self.root / 'out_bad_rel'
        rep_bad_rel = convert(self.assets / 'Prefabs/BadFbx.prefab', self.assets, out_bad_rel, name='BadFbxRel')
        self.assertEqual(rep_bad_rel['status'], 'ok_with_warnings')
        self.assertTrue((out_bad_rel / 'effect.tscn').is_file())
        out_bad_strict = self.root / 'out_bad_strict'
        rep_bad_strict = convert(self.assets / 'Prefabs/BadFbx.prefab', self.assets, out_bad_strict, name='BadFbxStrict', strict=True)
        self.assertEqual(rep_bad_strict['status'], 'blocked')

    def test_parent_variant_sim_speed_prewarm_and_strict_vs_default_cli(self):
        tex_guid = self._write_asset('Tex/base.png', _png_bytes(radial_alpha=True))
        parent_mat = (
            '--- !u!21 &2100000\nMaterial:\n'
            '  m_Shader: {fileID: 10753, guid: 0000000000000000f000000000000000, type: 0}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_guid}, type: 3}}\n'
            '    m_Floats:\n    - _SrcBlend: 5\n    - _DstBlend: 1\n'
            '    m_Colors:\n    - _BaseColor: {r: 0.2, g: 0.4, b: 1.0, a: 0.8}\n'
        )
        parent_guid = self._write_asset('Mats/Parent.mat', parent_mat)
        # Child variant overrides only _BaseColor; inherits shader, blend, and _MainTex!
        child_mat = (
            '--- !u!21 &2100000\nMaterial:\n'
            f'  m_Parent: {{fileID: 2100000, guid: {parent_guid}, type: 2}}\n'
            '  m_Shader: {fileID: 0}\n'
            '  m_SavedProperties:\n'
            '    m_TexEnvs: []\n    m_Floats: []\n'
            '    m_Colors:\n    - _BaseColor: {r: 1.0, g: 0.25, b: 0.1, a: 1.0}\n'
        )
        child_guid = self._write_asset('Mats/ChildVariant.mat', child_mat)
        prefab_text = _base_prefab(
            child_guid,
            extra_ps='  simulationSpeed: 1.75\n  prewarm: 1\n',
            extra_docs='--- !u!114 &999\nMonoBehaviour:\n  m_Enabled: 1\n',
        )
        prefab = self.assets / 'Prefabs/Variant.prefab'
        self._write_asset('Prefabs/Variant.prefab', prefab_text, 'PrefabImporter')

        # Default CLI mode -> exit 0, ok_with_warnings, runnable effect.tscn with speed_scale & preprocess
        out_rel = self.root / 'out_variant_rel'
        buf_out, buf_err = StringIO(), StringIO()
        with redirect_stdout(buf_out), redirect_stderr(buf_err):
            code = cli_main(['convert', str(prefab), '--unity-root', str(self.assets), '-o', str(out_rel)])
        self.assertEqual(code, 0, buf_err.getvalue())
        summary = json.loads(buf_out.getvalue())
        self.assertEqual(summary['status'], 'ok_with_warnings')
        self.assertGreaterEqual(summary['warnings'], 1)
        self.assertTrue((out_rel / 'effect.tscn').is_file())
        self.assertEqual(verify_bundle(out_rel)['status'], 'pass')

        tscn = (out_rel / 'effect.tscn').read_text(encoding='utf-8')
        self.assertIn('speed_scale = 1.75\n', tscn)
        self.assertIn('preprocess = 2\n', tscn)
        ir = json.loads((out_rel / 'ir.json').read_bytes())
        self.assertEqual(ir['layers'][0]['appearance']['material']['blend'], 'add')
        self.assertEqual(len(ir['resources']), 1)

        # Explicit --strict CLI mode -> exit 2, blocked, no effect.tscn
        out_strict = self.root / 'out_variant_strict'
        buf_out2, buf_err2 = StringIO(), StringIO()
        with redirect_stdout(buf_out2), redirect_stderr(buf_err2):
            code2 = cli_main(['convert', str(prefab), '--unity-root', str(self.assets), '--strict', '-o', str(out_strict)])
        self.assertEqual(code2, 2)
        summary2 = json.loads(buf_out2.getvalue())
        self.assertEqual(summary2['status'], 'blocked')
        self.assertFalse((out_strict / 'effect.tscn').exists())

    def test_none_render_mode_and_disabled_renderer_emit_invisible_without_quad(self):
        tex_guid = self._write_asset('Tex/vis.png', _png_bytes(radial_alpha=True))
        mat_yaml = (
            '--- !u!21 &2100000\nMaterial:\n'
            '  m_Shader: {fileID: 10753, guid: 0000000000000000f000000000000000, type: 0}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_guid}, type: 3}}\n'
            '    m_Floats:\n    - _SrcBlend: 5\n    - _DstBlend: 1\n    m_Colors: []\n'
        )
        mat_guid = self._write_asset('Mats/Vis.mat', mat_yaml)

        # Case A: m_RenderMode: 5 (None) parent with a visible child GPUParticles3D
        none_with_child = (
            '%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n'
            '--- !u!1 &10\nGameObject:\n  m_Name: Root\n  m_IsActive: 1\n'
            '--- !u!4 &11\nTransform:\n  m_GameObject: {fileID: 10}\n  m_LocalPosition: {x: 0, y: 0, z: 0}\n'
            '  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}\n  m_LocalScale: {x: 1, y: 1, z: 1}\n  m_Father: {fileID: 0}\n'
            '--- !u!198 &12\nParticleSystem:\n  m_GameObject: {fileID: 10}\n  randomSeed: 77\n  autoRandomSeed: 0\n'
            '  lengthInSec: 2.0\n  looping: 0\n  playOnAwake: 1\n'
            '  InitialModule:\n    enabled: 1\n    startLifetime: {scalar: 1.0}\n    startSpeed: {scalar: 1.0}\n'
            '    startSize: {scalar: 0.5}\n    startColor: {minMaxState: 0, maxColor: {r: 1, g: 1, b: 1, a: 1}}\n'
            '  EmissionModule:\n    enabled: 1\n    rateOverTime: {scalar: 0}\n'
            '    m_Bursts:\n    - {time: 0, countCurve: {scalar: 4}, cycleCount: 1, repeatInterval: 0.1, probability: 1}\n'
            '  ShapeModule:\n    enabled: 1\n    type: 0\n    radius: {value: 0.2}\n'
            '--- !u!199 &13\nParticleSystemRenderer:\n  m_GameObject: {fileID: 10}\n'
            '  m_Enabled: 1\n  m_RenderMode: 5\n  m_Materials: []\n'
            '--- !u!1 &20\nGameObject:\n  m_Name: ChildSpark\n  m_IsActive: 1\n'
            '--- !u!4 &21\nTransform:\n  m_GameObject: {fileID: 20}\n  m_LocalPosition: {x: 0, y: 0, z: 0}\n'
            '  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}\n  m_LocalScale: {x: 1, y: 1, z: 1}\n  m_Father: {fileID: 11}\n'
            '--- !u!198 &22\nParticleSystem:\n  m_GameObject: {fileID: 20}\n  randomSeed: 77\n  autoRandomSeed: 0\n'
            '  lengthInSec: 2.0\n  looping: 0\n  playOnAwake: 1\n'
            '  InitialModule:\n    enabled: 1\n    startLifetime: {scalar: 1.0}\n    startSpeed: {scalar: 1.0}\n'
            '    startSize: {scalar: 0.5}\n    startColor: {minMaxState: 0, maxColor: {r: 1, g: 1, b: 1, a: 1}}\n'
            '  EmissionModule:\n    enabled: 1\n    rateOverTime: {scalar: 0}\n'
            '    m_Bursts:\n    - {time: 0, countCurve: {scalar: 6}, cycleCount: 1, repeatInterval: 0.1, probability: 1}\n'
            '  ShapeModule:\n    enabled: 1\n    type: 0\n    radius: {value: 0.3}\n'
            '--- !u!199 &23\nParticleSystemRenderer:\n  m_GameObject: {fileID: 20}\n'
            '  m_Enabled: 1\n  m_RenderMode: 0\n  m_Materials:\n'
            f'  - {{fileID: 2100000, guid: {mat_guid}, type: 2}}\n'
        )
        self._write_asset('Prefabs/NoneMode.prefab', none_with_child, 'PrefabImporter')
        out_none = self.root / 'out_none_mode'
        rep_none = convert(self.assets / 'Prefabs/NoneMode.prefab', self.assets, out_none, name='NoneModeTest')
        self.assertEqual(rep_none['status'], 'ok_with_warnings')
        self.assertEqual(verify_bundle(out_none)['status'], 'pass')
        tscn_none = (out_none / 'effect.tscn').read_text(encoding='utf-8')
        self.assertNotIn('visible = false', tscn_none)
        self.assertNotIn('draw_passes = 0', tscn_none)
        self.assertEqual(rep_none['nodes']['layer_1'], 'layer_0/layer_1')
        self.assertEqual(rep_none['shader_translation_hints']['layer_0']['shader_primitive'], 'none')
        self.assertEqual(rep_none['shader_translation_hints']['layer_1']['shader_primitive'], 'unity')

        # Case B: Disabled renderer (m_Enabled: 0) and disabled ParticleSystem (m_Enabled: 0)
        disabled_prefab = _base_prefab(mat_guid, extra_ps='  m_Enabled: 0\n', extra_renderer='  m_Enabled: 0\n')
        self._write_asset('Prefabs/DisabledSys.prefab', disabled_prefab, 'PrefabImporter')
        out_dis = self.root / 'out_disabled'
        rep_dis = convert(self.assets / 'Prefabs/DisabledSys.prefab', self.assets, out_dis, name='DisabledSysTest')
        self.assertEqual(rep_dis['status'], 'ok_with_warnings')
        self.assertEqual(verify_bundle(out_dis)['status'], 'pass')
        tscn_dis = (out_dis / 'effect.tscn').read_text(encoding='utf-8')
        self.assertNotIn('visible = false', tscn_dis)
        self.assertNotIn('draw_passes = 0', tscn_dis)
        self.assertIn('emitting = false\n', tscn_dis)
        self.assertNotIn('QuadMesh', tscn_dis)
        self.assertNotIn('draw_pass_1', tscn_dis)

    def test_disabled_emission_module_zeros_rate_and_bursts_without_hiding_children(self):
        tex_guid = self._write_asset('Tex/cont.png', _png_bytes(radial_alpha=True))
        mat_yaml = (
            '--- !u!21 &2100000\nMaterial:\n'
            '  m_Shader: {fileID: 10753, guid: 0000000000000000f000000000000000, type: 0}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_guid}, type: 3}}\n'
            '    m_Floats:\n    - _SrcBlend: 5\n    - _DstBlend: 1\n    m_Colors: []\n'
        )
        mat_guid = self._write_asset('Mats/Cont.mat', mat_yaml)
        container_prefab = (
            '%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n'
            '--- !u!1 &10\nGameObject:\n  m_Name: Container\n  m_IsActive: 1\n'
            '--- !u!4 &11\nTransform:\n  m_GameObject: {fileID: 10}\n  m_LocalPosition: {x: 0, y: 0, z: 0}\n'
            '  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}\n  m_LocalScale: {x: 1, y: 1, z: 1}\n  m_Father: {fileID: 0}\n'
            '--- !u!198 &12\nParticleSystem:\n  m_GameObject: {fileID: 10}\n  randomSeed: 77\n  autoRandomSeed: 0\n'
            '  lengthInSec: 5.0\n  looping: 1\n  playOnAwake: 1\n'
            '  InitialModule:\n    enabled: 1\n    startLifetime: {scalar: 2.0}\n    startSpeed: {scalar: 5.0}\n'
            '    startSize: {scalar: 1.0}\n    startColor: {minMaxState: 0, maxColor: {r: 1, g: 1, b: 1, a: 1}}\n'
            '  EmissionModule:\n    enabled: 0\n    rateOverTime: {scalar: 10}\n'
            '    m_Bursts:\n    - {time: 0, countCurve: {scalar: 12}, cycleCount: 1, repeatInterval: 0.1, probability: 1}\n'
            '  ShapeModule:\n    enabled: 1\n    type: 4\n    radius: {value: 1.0}\n    angle: 25\n'
            '--- !u!199 &13\nParticleSystemRenderer:\n  m_GameObject: {fileID: 10}\n'
            '  m_Enabled: 1\n  m_RenderMode: 0\n  m_Materials: []\n'
        )
        self._write_asset('Prefabs/ContainerDisabledEm.prefab', container_prefab, 'PrefabImporter')
        out = self.root / 'out_disabled_em'
        rep = convert(self.assets / 'Prefabs/ContainerDisabledEm.prefab', self.assets, out, name='ContainerTest')
        self.assertEqual(rep['status'], 'ok_with_warnings')
        self.assertEqual(verify_bundle(out)['status'], 'pass')
        ir = json.loads((out / 'ir.json').read_bytes())
        em = ir['layers'][0]['emission']
        self.assertEqual(em['rate_per_s'], 0.0)
        self.assertEqual(em['bursts'], [])
        self.assertFalse(em['play_on_awake'])
        self.assertFalse(em['enabled'])
        tscn = (out / 'effect.tscn').read_text(encoding='utf-8')
        self.assertNotIn('visible = false', tscn)
        self.assertNotIn('draw_pass_1', tscn)
        self.assertIn('emitting = false\n', tscn)

    def test_cutoff_gated_by_alpha_clip_and_alpha_override_toggle(self):
        tex_blue = self._write_asset('Tex/blue_ring.png', _png_bytes(radial_alpha=True, color=(10, 200, 255, 255)))
        tex_mask = self._write_asset('Tex/extra_mask.png', _png_bytes(radial_alpha=True))

        # 1. URP material with _AlphaClip: 0 and dormant _Cutoff: 0.5 -> dissolve MUST remain 0.0 (stays unity!)
        mat_no_clip = (
            '--- !u!21 &2100000\nMaterial:\n'
            '  m_Shader: {fileID: 10753, guid: 0000000000000000f000000000000000, type: 0}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _BaseMap:\n        m_Texture: {{fileID: 2800000, guid: {tex_blue}, type: 3}}\n'
            '    m_Floats:\n    - _SrcBlend: 5\n    - _DstBlend: 1\n    - _AlphaClip: 0\n    - _Cutoff: 0.5\n'
            '    m_Colors: []\n'
        )
        m_noclip = self._write_asset('Mats/NoClip.mat', mat_no_clip)
        self._write_asset('Prefabs/NoClip.prefab', _base_prefab(m_noclip), 'PrefabImporter')
        out_noclip = self.root / 'out_noclip'
        rep_noclip = convert(self.assets / 'Prefabs/NoClip.prefab', self.assets, out_noclip, name='NoClipTest')
        self.assertEqual(rep_noclip['status'], 'converted')
        ir_noclip = json.loads((out_noclip / 'ir.json').read_bytes())
        mat0 = ir_noclip['layers'][0]['appearance']['material']
        self.assertEqual(mat0['pattern'], 'unity')
        self.assertEqual(mat0.get('dissolve', 0.0), 0.0)

        # 2. URP material with _AlphaClip: 1 and _Cutoff: 0.25 -> preserves dissolve = 0.25
        mat_clip = (
            '--- !u!21 &2100000\nMaterial:\n'
            '  m_Shader: {fileID: 10753, guid: 0000000000000000f000000000000000, type: 0}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _BaseMap:\n        m_Texture: {{fileID: 2800000, guid: {tex_blue}, type: 3}}\n'
            '    m_Floats:\n    - _SrcBlend: 5\n    - _DstBlend: 1\n    - _AlphaClip: 1\n    - _Cutoff: 0.25\n'
            '    m_Colors: []\n'
        )
        m_clip = self._write_asset('Mats/Clip.mat', mat_clip)
        self._write_asset('Prefabs/Clip.prefab', _base_prefab(m_clip), 'PrefabImporter')
        out_clip = self.root / 'out_clip'
        rep_clip = convert(self.assets / 'Prefabs/Clip.prefab', self.assets, out_clip, name='ClipTest')
        self.assertEqual(rep_clip['status'], 'ok_with_warnings')
        ir_clip = json.loads((out_clip / 'ir.json').read_bytes())
        self.assertAlmostEqual(ir_clip['layers'][0]['appearance']['material']['dissolve'], 0.25)

        # 3. _UseAlphaOverride: 0 disables alpha_override_enabled even when _AlphaOverride slot is bound
        sh_uber = self._write_asset('Shaders/UberMaskToggle.shader', 'Shader "Custom/Uber" { SubShader { Blend SrcAlpha One } }', 'ShaderImporter')
        mat_ao_off = (
            '--- !u!21 &2100000\nMaterial:\n'
            f'  m_Shader: {{fileID: 4800000, guid: {sh_uber}, type: 3}}\n'
            '  m_SavedProperties:\n'
            '    m_TexEnvs:\n'
            f'    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_blue}, type: 3}}\n'
            f'    - _DetailNoise:\n        m_Texture: {{fileID: 2800000, guid: {tex_mask}, type: 3}}\n'
            f'    - _AlphaOverride:\n        m_Texture: {{fileID: 2800000, guid: {tex_mask}, type: 3}}\n'
            '    m_Floats:\n    - _UseAlphaOverride: 0\n    - _UseDissolve: 0\n    - _Dissolve: 0.8\n'
            '    m_Colors: []\n'
        )
        m_ao = self._write_asset('Mats/AOOff.mat', mat_ao_off)
        self._write_asset('Prefabs/AOOff.prefab', _base_prefab(m_ao), 'PrefabImporter')
        out_ao = self.root / 'out_ao_off'
        convert(self.assets / 'Prefabs/AOOff.prefab', self.assets, out_ao, name='AOOffTest')
        ir_ao = json.loads((out_ao / 'ir.json').read_bytes())
        mat_ao = ir_ao['layers'][0]['appearance']['material']
        self.assertEqual(mat_ao['parameters']['alpha_override_enabled'], 0.0)
        self.assertEqual(mat_ao['parameters']['dissolve_amount'], 0.0)
        self.assertEqual(verify_bundle(out_ao)['status'], 'pass')

    def test_large_spritesheet_png_and_tiff_bmp_textures_convert_cleanly(self):
        # 4608 x 4608 solid-pattern PNG compresses to ~50 KB on disk while testing pixel area > 4096^2.
        big_buf = BytesIO()
        Image.new('RGBA', (4608, 4608), (255, 180, 60, 0)).save(big_buf, format='PNG')
        big_guid = self._write_asset('Tex/big_sheet.png', big_buf.getvalue())

        tif_buf = BytesIO()
        Image.new('RGBA', (16, 16), (80, 200, 255, 128)).save(tif_buf, format='TIFF')
        tif_guid = self._write_asset('Tex/noise_sheet.tif', tif_buf.getvalue(), 'TextureImporter')

        bmp_buf = BytesIO()
        Image.new('RGB', (16, 16), (200, 200, 200)).save(bmp_buf, format='BMP')
        bmp_guid = self._write_asset('Tex/mask_sheet.bmp', bmp_buf.getvalue(), 'TextureImporter')

        mat_yaml = (
            '--- !u!21 &2100000\nMaterial:\n'
            '  m_Shader: {fileID: 10753, guid: 0000000000000000f000000000000000, type: 0}\n'
            '  m_SavedProperties:\n'
            '    m_TexEnvs:\n'
            f'    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {big_guid}, type: 3}}\n'
            f'    - _Noise:\n        m_Texture: {{fileID: 2800000, guid: {tif_guid}, type: 3}}\n'
            f'    - _Mask:\n        m_Texture: {{fileID: 2800000, guid: {bmp_guid}, type: 3}}\n'
            '    m_Floats:\n    - _SrcBlend: 5\n    - _DstBlend: 1\n    m_Colors: []\n'
        )
        mat_guid = self._write_asset('Mats/BigSheet.mat', mat_yaml)
        self._write_asset('Prefabs/BigSheet.prefab', _base_prefab(mat_guid), 'PrefabImporter')

        out = self.root / 'out_big_sheet'
        rep = convert(self.assets / 'Prefabs/BigSheet.prefab', self.assets, out, name='BigSheetTest')
        self.assertIn(rep['status'], ('converted', 'ok_with_warnings'))
        self.assertEqual(len(rep['assets']), 3)
        self.assertFalse(any('corrupt image' in w['detail'] for w in rep['warnings']))
        self.assertEqual(verify_bundle(out)['status'], 'pass')

    def test_builtin_default_particle_synthesizes_radial_soft_disc(self):
        mat_yaml = (
            '--- !u!21 &2100000\nMaterial:\n'
            '  m_Shader: {fileID: 10753, guid: 0000000000000000f000000000000000, type: 0}\n'
            '  m_SavedProperties:\n'
            '    m_TexEnvs:\n'
            '    - _MainTex:\n        m_Texture: {fileID: 10300, guid: 0000000000000000f000000000000000, type: 0}\n'
            '    m_Floats:\n    - _SrcBlend: 5\n    - _DstBlend: 1\n    m_Colors: []\n'
        )
        mat_guid = self._write_asset('Mats/DefaultPart.mat', mat_yaml)
        self._write_asset('Prefabs/DefaultPart.prefab', _base_prefab(mat_guid), 'PrefabImporter')

        out = self.root / 'out_default_part'
        rep = convert(self.assets / 'Prefabs/DefaultPart.prefab', self.assets, out, name='DefaultPartTest')
        self.assertEqual(rep['status'], 'converted')
        self.assertEqual(len(rep['assets']), 1)
        png_path = out / rep['assets'][0]['uri']
        with Image.open(png_path) as img:
            self.assertEqual((img.mode, img.size), ('RGBA', (64, 64)))
            self.assertGreater(img.getpixel((32, 32))[3], 240)
            self.assertEqual(img.getpixel((0, 0))[3], 0)
        self.assertEqual(verify_bundle(out)['status'], 'pass')

    def test_fresnel_toggle_off_and_flat_billboard_guard(self):
        sh_guid = self._write_asset(
            'Shaders/UberToggle.shader',
            'Shader "Custom/UberToggle" { SubShader { Blend SrcAlpha One } }',
            'ShaderImporter',
        )
        tex_guid = self._write_asset('Tex/soft.png', _png_bytes(radial_alpha=True))

        # 1. Explicit _FRESNEL: 0 with _FresnelPower: 2.5 on a 3D mesh -> Fresnel MUST stay OFF
        mat_off = (
            '--- !u!21 &2100000\nMaterial:\n'
            f'  m_Shader: {{fileID: 4800000, guid: {sh_guid}, type: 3}}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_guid}, type: 3}}\n'
            '    m_Floats:\n    - _FRESNEL: 0\n    - _FresnelPower: 2.5\n    - _FresnelScale: 1\n    m_Colors: []\n'
        )
        m_off_guid = self._write_asset('Mats/FrOff.mat', mat_off)
        sphere_rend = '  m_Mesh: {fileID: 10207, guid: 0000000000000000e000000000000000, type: 0}\n'
        self._write_asset('Prefabs/FrOff.prefab', _base_prefab(m_off_guid, render_mode=4, extra_renderer=sphere_rend), 'PrefabImporter')
        out_off = self.root / 'out_fr_off'
        rep_off = convert(self.assets / 'Prefabs/FrOff.prefab', self.assets, out_off, name='FrOffTest')
        self.assertNotIn('fresnel_power', (out_off / 'effect.tscn').read_text(encoding='utf-8'))
        self.assertNotEqual(rep_off['shader_translation_hints']['layer_0']['shader_primitive'], 'fresnel')

        # 2. Flat billboard with _FresnelPower: 2.0 -> Fresnel skipped so flat quad doesn't vanish
        mat_bb = (
            '--- !u!21 &2100000\nMaterial:\n'
            f'  m_Shader: {{fileID: 4800000, guid: {sh_guid}, type: 3}}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_guid}, type: 3}}\n'
            '    m_Floats:\n    - _FresnelPower: 2.0\n    m_Colors: []\n'
        )
        m_bb_guid = self._write_asset('Mats/FrBB.mat', mat_bb)
        self._write_asset('Prefabs/FrBB.prefab', _base_prefab(m_bb_guid, render_mode=0), 'PrefabImporter')
        out_bb = self.root / 'out_fr_bb'
        rep_bb = convert(self.assets / 'Prefabs/FrBB.prefab', self.assets, out_bb, name='FrBBTest')
        self.assertNotIn('fresnel_power', (out_bb / 'effect.tscn').read_text(encoding='utf-8'))
        self.assertNotEqual(rep_bb['shader_translation_hints']['layer_0']['shader_primitive'], 'fresnel')

        # 3. 3D mesh with _UseFresnel: 1 and _FresnelPower: 3.0 -> Fresnel ON
        mat_on = (
            '--- !u!21 &2100000\nMaterial:\n'
            f'  m_Shader: {{fileID: 4800000, guid: {sh_guid}, type: 3}}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_guid}, type: 3}}\n'
            '    m_Floats:\n    - _UseFresnel: 1\n    - _FresnelPower: 3.0\n    m_Colors: []\n'
        )
        m_on_guid = self._write_asset('Mats/FrOn.mat', mat_on)
        self._write_asset('Prefabs/FrOn.prefab', _base_prefab(m_on_guid, render_mode=4, extra_renderer=sphere_rend), 'PrefabImporter')
        out_on = self.root / 'out_fr_on'
        rep_on = convert(self.assets / 'Prefabs/FrOn.prefab', self.assets, out_on, name='FrOnTest')
        self.assertIn('shader_parameter/fresnel_power = 3\n', (out_on / 'effect.tscn').read_text(encoding='utf-8'))
        self.assertEqual(rep_on['shader_translation_hints']['layer_0']['shader_primitive'], 'fresnel')

    def test_infinite_start_lifetime_sanitized_to_finite_ir(self):
        tex_guid = self._write_asset('Tex/aura.png', _png_bytes(radial_alpha=True))
        mat_yaml = (
            '--- !u!21 &2100000\nMaterial:\n'
            '  m_Shader: {fileID: 10753, guid: 0000000000000000f000000000000000, type: 0}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_guid}, type: 3}}\n'
            '    m_Floats:\n    - _SrcBlend: 5\n    - _DstBlend: 1\n    m_Colors: []\n'
        )
        mat_guid = self._write_asset('Mats/Aura.mat', mat_yaml)
        inf_prefab = _base_prefab(mat_guid).replace('startLifetime: {scalar: 1.0}', 'startLifetime: {scalar: .inf}')
        self._write_asset('Prefabs/InfAura.prefab', inf_prefab, 'PrefabImporter')

        out = self.root / 'out_inf'
        rep = convert(self.assets / 'Prefabs/InfAura.prefab', self.assets, out, name='InfAuraTest')
        self.assertEqual(rep['status'], 'converted')
        ir = json.loads((out / 'ir.json').read_bytes())
        life = ir['layers'][0]['emission']['lifetime_s']
        self.assertTrue(math.isfinite(life) and 1.0 <= life <= 60.0)
        self.assertTrue(math.isfinite(ir['window_s']))
        self.assertTrue(any('Infinite particle lifetime' in a['detail'] for a in rep['approximations']))
        self.assertEqual(verify_bundle(out)['status'], 'pass')

    def test_canonical_texture_slot_priority_maintex_beats_maintexture(self):
        primary_guid = self._write_asset('Tex/primary.png', _png_bytes(radial_alpha=True, color=(255, 50, 50, 255)))
        stale_guid = self._write_asset('Tex/stale.png', _png_bytes(radial_alpha=True, color=(50, 50, 255, 255)))
        # _MainTexture appears AFTER _MainTex in YAML; canonical priority must keep _MainTex!
        mat_yaml = (
            '--- !u!21 &2100000\nMaterial:\n'
            '  m_Shader: {fileID: 10753, guid: 0000000000000000f000000000000000, type: 0}\n'
            '  m_SavedProperties:\n'
            '    m_TexEnvs:\n'
            f'    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {primary_guid}, type: 3}}\n'
            f'    - _MainTexture:\n        m_Texture: {{fileID: 2800000, guid: {stale_guid}, type: 3}}\n'
            '    m_Floats:\n    - _SrcBlend: 5\n    - _DstBlend: 1\n    m_Colors: []\n'
        )
        mat_guid = self._write_asset('Mats/SlotPrio.mat', mat_yaml)
        self._write_asset('Prefabs/SlotPrio.prefab', _base_prefab(mat_guid), 'PrefabImporter')

        out = self.root / 'out_slot_prio'
        rep = convert(self.assets / 'Prefabs/SlotPrio.prefab', self.assets, out, name='SlotPrioTest')
        self.assertIn(rep['status'], ('converted', 'ok_with_warnings'))
        ir = json.loads((out / 'ir.json').read_bytes())
        tex_id = ir['layers'][0]['appearance']['material']['texture']
        res = next(r for r in ir['resources'] if r['id'] == tex_id)
        with Image.open(out / res['uri']) as img:
            r, g, b, _ = img.getpixel((8, 8))
            self.assertGreater(r, b)
        self.assertEqual(verify_bundle(out)['status'], 'pass')

    @unittest.skipUnless(os.environ.get('GODOT_BIN'), 'Set GODOT_BIN for headless Godot 4.7.2 smoke verification')
    def test_godot_headless_smoke_all_new_unity_primitives(self):
        """Convert 5 synthetic Unity prefabs (refraction, Fresnel, trail, FBX, additive custom shader) and load in Godot."""
        # Reuse the test helpers above inside one Godot project tree.
        project = self.root / 'GodotSmokeProj'
        project.mkdir()
        (project / 'project.godot').write_text(
            'config_version=5\n[application]\nconfig/name="UnityReliableV11Smoke"\n',
            encoding='utf-8',
        )

        # Build 5 prefabs & convert them into subdirs of project
        tex_alpha = self._write_asset('Smoke/tex_alpha.png', _png_bytes(radial_alpha=True))
        tex_rgb = self._write_asset('Smoke/tex_rgb.png', _png_bytes(mode='RGB', color=(255, 130, 40)))
        tex_bump = self._write_asset('Smoke/tex_bump.png', _png_bytes(mode='RGB', color=(128, 128, 255)))

        # 1. Additive custom shader + RGB luma alpha + simSpeed + prewarm
        sh_add = self._write_asset('Smoke/Add.shader', 'Shader "Custom/Add" { SubShader { Blend SrcAlpha One\n Cull Off\n ZWrite Off } }', 'ShaderImporter')
        m_add = self._write_asset('Smoke/Add.mat', (
            '--- !u!21 &2100000\nMaterial:\n'
            f'  m_Shader: {{fileID: 4800000, guid: {sh_add}, type: 3}}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_rgb}, type: 3}}\n'
            '    m_Floats:\n    - _Intensity: 2.0\n    m_Colors: []\n'
        ))
        self._write_asset('Smoke/Add.prefab', _base_prefab(m_add, extra_ps='  simulationSpeed: 1.5\n  prewarm: 1\n'), 'PrefabImporter')

        # 2. GrabPass Refraction
        sh_ref = self._write_asset('Smoke/Refract.shader', 'Shader "Custom/Ref" { SubShader { GrabPass {} Pass {} } }', 'ShaderImporter')
        m_ref = self._write_asset('Smoke/Refract.mat', (
            '--- !u!21 &2100000\nMaterial:\n'
            f'  m_Shader: {{fileID: 4800000, guid: {sh_ref}, type: 3}}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_alpha}, type: 3}}\n'
            f'    - _BumpMap:\n        m_Texture: {{fileID: 2800000, guid: {tex_bump}, type: 3}}\n'
            '    m_Floats:\n    - _BumpAmt: 24\n    m_Colors: []\n'
        ))
        self._write_asset('Smoke/Refract.prefab', _base_prefab(m_ref), 'PrefabImporter')

        # 3. Fresnel Shield Sphere
        sh_fr = self._write_asset('Smoke/Shield.shader', 'Shader "Custom/Sh" { SubShader { Blend SrcAlpha One } }', 'ShaderImporter')
        m_fr = self._write_asset('Smoke/Shield.mat', (
            '--- !u!21 &2100000\nMaterial:\n'
            f'  m_Shader: {{fileID: 4800000, guid: {sh_fr}, type: 3}}\n'
            '  m_SavedProperties:\n'
            f'    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {{fileID: 2800000, guid: {tex_alpha}, type: 3}}\n'
            '    m_Floats:\n    - _FresnelPower: 3.0\n    - _RimIntensity: 1.6\n    m_Colors: []\n'
        ))
        self._write_asset('Smoke/Shield.prefab', _base_prefab(m_fr, render_mode=4, extra_renderer='  m_Mesh: {fileID: 10207, guid: 0000000000000000e000000000000000, type: 0}\n'), 'PrefabImporter')

        # 4. TrailModule Companion Ribbon
        self._write_asset('Smoke/Trail.prefab', _base_prefab(
            m_add,
            extra_ps='  TrailModule:\n    enabled: 1\n    ratio: 1.0\n    lifetime: {scalar: 0.5}\n    minVertexDistance: 0.2\n    widthOverTrail: {scalar: 0.5}\n',
            extra_materials=[m_add],
        ), 'PrefabImporter')

        # 5. Binary FBX Mesh
        fbx_guid = self._write_asset('Smoke/Plate.fbx', _make_synthetic_binary_fbx(version=7400, unit_scale_factor=1.0, radius_units=100.0), 'ModelImporter')
        self._write_asset('Smoke/Fbx.prefab', _base_prefab(m_add, render_mode=4, extra_renderer=f'  m_Mesh: {{fileID: 4300000, guid: {fbx_guid}, type: 3}}\n'), 'PrefabImporter')

        # 6. None RenderMode (5) parent with a visible child GPUParticles3D
        none_child_prefab = _base_prefab(m_add, render_mode=5) + (
            '--- !u!1 &20\nGameObject:\n  m_Name: ChildSpark\n  m_IsActive: 1\n'
            '--- !u!4 &21\nTransform:\n  m_GameObject: {fileID: 20}\n  m_LocalPosition: {x: 0, y: 0, z: 0}\n'
            '  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}\n  m_LocalScale: {x: 1, y: 1, z: 1}\n  m_Father: {fileID: 11}\n'
            '--- !u!198 &22\nParticleSystem:\n  m_GameObject: {fileID: 20}\n  randomSeed: 77\n  autoRandomSeed: 0\n'
            '  lengthInSec: 2.0\n  looping: 0\n  playOnAwake: 1\n'
            '  InitialModule:\n    enabled: 1\n    startLifetime: {scalar: 1.0}\n    startSpeed: {scalar: 1.0}\n'
            '    startSize: {scalar: 0.5}\n    startColor: {minMaxState: 0, maxColor: {r: 1, g: 1, b: 1, a: 1}}\n'
            '  EmissionModule:\n    enabled: 1\n    rateOverTime: {scalar: 0}\n'
            '    m_Bursts:\n    - {time: 0, countCurve: {scalar: 6}, cycleCount: 1, repeatInterval: 0.1, probability: 1}\n'
            '  ShapeModule:\n    enabled: 1\n    type: 0\n    radius: {value: 0.3}\n'
            '--- !u!199 &23\nParticleSystemRenderer:\n  m_GameObject: {fileID: 20}\n'
            '  m_Enabled: 1\n  m_RenderMode: 0\n  m_Materials:\n'
            f'  - {{fileID: 2100000, guid: {m_add}, type: 2}}\n'
        )
        self._write_asset('Smoke/NoneMode.prefab', none_child_prefab, 'PrefabImporter')

        for case in ('Add', 'Refract', 'Shield', 'Trail', 'Fbx', 'NoneMode'):
            rep = convert(self.assets / f'Smoke/{case}.prefab', self.assets, project / case, name=f'Smoke{case}')
            self.assertIn(rep['status'], ('converted', 'ok_with_warnings'))
            self.assertTrue((project / case / 'effect.tscn').is_file())

        (project / 'smoke_check.gd').write_text('''extends SceneTree

func _init():
    var s_add = load("res://Add/effect.tscn").instantiate()
    root.add_child(s_add)
    var n_add = s_add.get_node("layer_0")
    assert(n_add is GPUParticles3D and is_equal_approx(n_add.speed_scale, 1.5) and is_equal_approx(n_add.preprocess, 2.0))
    assert(n_add.material_override is ShaderMaterial and is_equal_approx(n_add.material_override.get_shader_parameter("straight_white_alpha"), 1.0))

    var s_ref = load("res://Refract/effect.tscn").instantiate()
    root.add_child(s_ref)
    var n_ref = s_ref.get_node("layer_0")
    assert(n_ref is GPUParticles3D and n_ref.material_override.render_priority <= -2)
    assert(n_ref.material_override.shader.get_shader_uniform_list().size() >= 30)

    var s_sh = load("res://Shield/effect.tscn").instantiate()
    root.add_child(s_sh)
    var n_sh = s_sh.get_node("layer_0")
    assert(n_sh is GPUParticles3D and n_sh.draw_pass_1 is SphereMesh)
    assert(is_equal_approx(n_sh.material_override.get_shader_parameter("fresnel_power"), 3.0))

    var s_tr = load("res://Trail/effect.tscn").instantiate()
    root.add_child(s_tr)
    var n_tr = s_tr.get_node("layer_0_trail")
    assert(n_tr is GPUParticles3D and n_tr.trail_enabled and n_tr.draw_pass_1 is RibbonTrailMesh)

    var s_fbx = load("res://Fbx/effect.tscn").instantiate()
    root.add_child(s_fbx)
    var n_fbx = s_fbx.get_node("layer_0")
    assert(n_fbx is GPUParticles3D and n_fbx.draw_pass_1 is ArrayMesh)
    var aabb: AABB = n_fbx.draw_pass_1.get_aabb()
    assert(aabb.size.x > 1.5 and aabb.size.x < 2.5, "Expected ~2m width plate, got " + str(aabb.size))

    var s_none = load("res://NoneMode/effect.tscn").instantiate()
    root.add_child(s_none)
    var n_none = s_none.get_node("layer_0")
    assert(n_none is GPUParticles3D and n_none.visible and not n_none.emitting and n_none.draw_pass_1 == null and n_none.material_override == null)
    var n_child = s_none.get_node("layer_0/layer_1")
    assert(n_child is GPUParticles3D and n_child.visible and n_child.is_visible_in_tree() and n_child.emitting and n_child.draw_pass_1 is QuadMesh)

    print("UNITY_RELIABLE_V11_GODOT_SMOKE_OK")
    quit()
''', encoding='utf-8')

        godot_bin = os.environ['GODOT_BIN']
        for phase, flags in (('import', ['--editor', '--quit']), ('load', ['--script', 'smoke_check.gd', '--quit-after', '10'])):
            run = subprocess.run(
                [godot_bin, '--headless', '--path', str(project), *flags],
                capture_output=True,
                timeout=90,
            )
            out_txt = (run.stdout + b'\n' + run.stderr).decode('utf-8', errors='replace')
            self.assertEqual(run.returncode, 0, f'Godot {phase} failed:\n{out_txt}')
            self.assertNotIn('ERROR:', out_txt, f'Godot {phase} reported error:\n{out_txt}')
            self.assertNotIn('SHADER ERROR:', out_txt, f'Godot {phase} shader error:\n{out_txt}')
            self.assertNotIn('SCRIPT ERROR:', out_txt, f'Godot {phase} script error:\n{out_txt}')
        self.assertIn('UNITY_RELIABLE_V11_GODOT_SMOKE_OK', out_txt)


if __name__ == '__main__':
    unittest.main()
