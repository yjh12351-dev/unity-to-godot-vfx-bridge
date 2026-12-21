"""Author deterministic CC0 Shuriken source projects.

The four effects are authored from numeric primitives and PNG bytes generated here.
No screenshots, downloaded assets, or commercial materials are inputs.
"""
from __future__ import annotations

from hashlib import sha256
import json
from math import atan2, cos, exp, pi, sin, sqrt
from pathlib import Path
import struct
import sys
import zlib

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.unity_urp import parser_emitter as unity

SAMPLES = Path(__file__).resolve().parents[1] / "examples" / "cc0-demo-vfx"
NATIVE_CASES = ("SmokeBurst_CC0", "SparkFlipbook_CC0", "PlasmaRing_CC0", "ArcaneDissolve_CC0")
SEED = 5237
EDITOR = unity.EDITOR
URP = unity.URP


def _guid(name: str) -> str:
    return sha256(("cc0-shuriken/" + name).encode("ascii")).hexdigest()[:32]


def _png(width: int, height: int, pixels: list[tuple[int, int, int, int]]) -> bytes:
    if len(pixels) != width * height:
        raise ValueError("pixel count does not match image size")
    rows = []
    for y in range(height):
        row = bytearray([0])
        row.extend(bytes(channel for pixel in pixels[y * width:(y + 1) * width] for channel in pixel))
        rows.append(bytes(row))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data +
                struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))

    raw = b"".join(rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _smoke_png() -> bytes:
    width = height = 64
    pixels = []
    for y in range(height):
        for x in range(width):
            nx = (x + .5) / width * 2 - 1
            ny = (y + .5) / height * 2 - 1
            radius = sqrt(nx * nx + ny * ny)
            edge = 1 - radius + .075 * sin(nx * 10 + ny * 4) * cos(ny * 9 - nx * 2)
            wisps = .76 + .24 * sin(nx * 8 + ny * 3) * cos(ny * 7 - nx * 2)
            alpha = min(1, max(0, edge * 1.4)) ** 2 * wisps * max(0, 1 - radius ** 4)
            value = int(round(255 * alpha))
            pixels.append((255, 255, 255, value))
    return _png(width, height, pixels)


def _spark_png() -> bytes:
    columns, rows, cell = 4, 1, 32
    pixels = []
    for y in range(cell):
        for x in range(columns * cell):
            frame, local_x = divmod(x, cell)
            u = (local_x + .5) / cell * 2 - 1
            v = (y + .5) / cell * 2 - 1
            angle = (frame - 1.5) * .17
            along = u * cos(angle) + v * sin(angle)
            across = -u * sin(angle) + v * cos(angle)
            length = .82 - frame * .08
            core = exp(-((across / (.09 + frame * .012)) ** 2)) * max(0.0, 1 - abs(along) / length)
            needle = exp(-((along / .065) ** 2)) * max(0, 1 - abs(across) / (.26 + frame * .08)) * .54
            halo = exp(-((across / .32) ** 2 + (along / .48) ** 2)) * .3
            alpha = min(1, core + needle + halo) * min(1, (1 - max(abs(u), abs(v))) * 6)
            pixels.append((255, 255, 255, int(round(alpha * 255))))
    return _png(columns * cell, rows * cell, pixels)


def _pulse_ring_png() -> bytes:
    """Analytic concentric energy shockwave ring with crisp inner corona."""
    width = height = 64
    pixels = []
    for y in range(height):
        for x in range(width):
            nx = (x + .5) / width * 2 - 1
            ny = (y + .5) / height * 2 - 1
            r = sqrt(nx * nx + ny * ny)
            theta = atan2(ny, nx)
            ripple = 1.0 + 0.14 * sin(theta * 8.0) * cos(r * 9.0)
            outer_ring = exp(-((r - 0.68) / 0.11) ** 2) * ripple
            inner_ring = exp(-((r - 0.38) / 0.08) ** 2) * 0.72
            core = exp(-((r / 0.22) ** 2)) * 0.55
            edge_fade = max(0.0, min(1.0, (0.98 - r) * 5.0))
            alpha = min(1.0, (outer_ring + inner_ring + core) * edge_fade)
            pixels.append((255, 255, 255, int(round(alpha * 255))))
    return _png(width, height, pixels)


def _streak_bolt_png() -> bytes:
    """Analytic tapered directional energy streak for velocity-stretched rays."""
    width = height = 64
    pixels = []
    for y in range(height):
        for x in range(width):
            u = (x + .5) / width * 2 - 1
            v = (y + .5) / height * 2 - 1
            core = exp(-((u / 0.16) ** 2)) * max(0.0, 1.0 - abs(v) / 0.92)
            glow = exp(-((u / 0.42) ** 2 + (v / 0.72) ** 2)) * 0.48
            tip = exp(-((u / 0.24) ** 2 + ((v - 0.35) / 0.28) ** 2)) * 0.6
            alpha = min(1.0, (core + glow + tip) * max(0.0, min(1.0, (1.0 - max(abs(u), abs(v))) * 5.0)))
            pixels.append((255, 255, 255, int(round(alpha * 255))))
    return _png(width, height, pixels)


def _arcane_orb_png() -> bytes:
    """Analytic 6-petal arcane rune star and concentric halo."""
    width = height = 64
    pixels = []
    for y in range(height):
        for x in range(width):
            nx = (x + .5) / width * 2 - 1
            ny = (y + .5) / height * 2 - 1
            r = sqrt(nx * nx + ny * ny)
            theta = atan2(ny, nx)
            star = exp(-((r - (0.48 + 0.16 * cos(6.0 * theta))) / 0.11) ** 2)
            ring = exp(-((r - 0.74) / 0.065) ** 2) * (0.72 + 0.28 * cos(12.0 * theta))
            core = exp(-((r / 0.28) ** 2)) * 0.92
            edge_fade = max(0.0, min(1.0, (0.98 - r) * 5.0))
            alpha = min(1.0, (star * 0.85 + ring * 0.78 + core) * edge_fade)
            pixels.append((255, 255, 255, int(round(alpha * 255))))
    return _png(width, height, pixels)


def _noise_tile_png() -> bytes:
    """Seamless periodic tileable noise field stretched to full [0, 1] range for dynamic dissolve."""
    width = height = 64
    raw = []
    tau = 2.0 * pi
    for y in range(height):
        v = (y + .5) / height
        for x in range(width):
            u = (x + .5) / width
            n1 = 0.5 + 0.5 * sin(tau * (2 * u + v)) * cos(tau * (u - 2 * v))
            n2 = 0.5 + 0.5 * sin(tau * (3 * u - 3 * v + 0.17)) * cos(tau * (4 * u + 2 * v))
            n3 = 0.5 + 0.5 * sin(tau * (5 * u + 4 * v + 0.41)) * cos(tau * (3 * u - 5 * v))
            raw.append(0.50 * n1 + 0.32 * n2 + 0.18 * n3)
    lo, hi = min(raw), max(raw)
    span = max(hi - lo, 1e-6)
    pixels = []
    for val in raw:
        c = int(round(min(1.0, max(0.0, (val - lo) / span)) * 255))
        pixels.append((c, c, c, 255))
    return _png(width, height, pixels)


def _radial_mask_png() -> bytes:
    """Smooth circular vignette mask for AlphaOverride framing."""
    width = height = 64
    pixels = []
    for y in range(height):
        for x in range(width):
            nx = (x + .5) / width * 2 - 1
            ny = (y + .5) / height * 2 - 1
            r = sqrt(nx * nx + ny * ny)
            t = max(0.0, min(1.0, (0.94 - r) / 0.52))
            mask = t * t * (3.0 - 2.0 * t)
            c = int(round(mask * 255))
            pixels.append((255, 255, 255, c))
    return _png(width, height, pixels)


def _swirl_flow_png() -> bytes:
    """Seamless periodic RG curl flow map for UV distortion."""
    width = height = 64
    pixels = []
    tau = 2.0 * pi
    for y in range(height):
        v = (y + .5) / height
        for x in range(width):
            u = (x + .5) / width
            fx = 0.5 + 0.42 * sin(tau * (2 * v + u)) * cos(tau * u)
            fy = 0.5 + 0.42 * cos(tau * (2 * u - v)) * sin(tau * v)
            pixels.append((int(round(fx * 255)), int(round(fy * 255)), 128, 255))
    return _png(width, height, pixels)


UBERFX_SHADERGRAPH_CC0 = json.dumps({
    "m_SGVersion": 3,
    "m_Type": "UnityEditor.ShaderGraph.GraphData",
    "m_ObjectId": "cc000000000000000000000000000001",
    "m_Properties": [
        "p_MainTexturePanning",
        "p_DetailNoisePanning",
        "p_Disolve_Fade_Range",
        "p_DisolveAmount",
        "p_DisolveSoftness",
        "p_DistortionIntensity",
        "p_BillboardRadialFeather",
    ],
    "m_License": "CC0-1.0",
}, indent=2) + "\n"


def _meta(importer: str, name: str) -> str:
    return ("fileFormatVersion: 2\n"
            f"guid: {_guid(name)}\n"
            f"{importer}:\n"
            "  externalObjects: {}\n"
            + ("  mainObjectFileID: 2100000\n" if importer == "NativeFormatImporter" else "")
            + "  userData:\n"
            "  assetBundleName:\n"
            "  assetBundleVariant:\n")


def _texture_meta(name: str) -> str:
    return f'''fileFormatVersion: 2
guid: {_guid(name)}
TextureImporter:
  serializedVersion: 12
  internalIDToNameTable: []
  externalObjects: {{}}
  mipmaps:
    mipMapMode: 0
    enableMipMap: 0
    sRGBTexture: 1
    linearTexture: 0
    fadeOut: 0
    borderMipMap: 0
    preserveCoverage: 0
    alphaTestReferenceValue: 0.5
    mipMapFade: 1
  bumpmap:
    convertToNormalMap: 0
  isReadable: 0
  streamingMipmaps: 0
  streamingMipmapsPriority: 0
  vTOnly: 0
  ignoreMasterTextureLimit: 0
  grayScaleToAlpha: 0
  generateCubemap: 6
  cubemapConvolution: 0
  seamlessCubemap: 0
  textureFormat: 1
  maxTextureSize: 2048
  textureSettings:
    serializedVersion: 2
    filterMode: 1
    aniso: 1
    mipBias: 0
    wrapU: 1
    wrapV: 1
    wrapW: 1
  nPOTScale: 0
  lightmap: 0
  compressionQuality: 50
  spriteMode: 0
  spriteExtrude: 1
  spriteMeshType: 1
  alignment: 0
  spritePivot: {{x: 0.5, y: 0.5}}
  spritePixelsToUnits: 100
  alphaUsage: 1
  alphaIsTransparency: 1
  textureType: 0
  textureShape: 1
  singleChannelComponent: 0
  flipGreenChannel: 0
  textureCompression: 0
  platformSettings:
  - serializedVersion: 3
    buildTarget: DefaultTexturePlatform
    maxTextureSize: 2048
    resizeAlgorithm: 0
    textureFormat: -1
    textureCompression: 0
    compressionQuality: 50
    crunchedCompression: 0
    allowsAlphaSplitting: 0
    overridden: 0
  userData:
  assetBundleName:
  assetBundleVariant:
'''


PARTICLE_SHADER = '''Shader "Bridge/CC0/ParticleUnlit" {
 Properties {
  [MainTexture] _BaseMap("Particle Texture", 2D) = "white" {}
  [MainColor] _BaseColor("Particle Color", Color) = (1,1,1,1)
  _SrcBlend("Source Blend", Float) = 5
  _DstBlend("Destination Blend", Float) = 10
  _ZWrite("Z Write", Float) = 0
 }
 SubShader {
  Tags { "Queue"="Transparent" "RenderType"="Transparent" "RenderPipeline"="UniversalPipeline" }
  Pass {
   Tags { "LightMode"="SRPDefaultUnlit" }
   Blend [_SrcBlend] [_DstBlend]
   ZWrite [_ZWrite]
   Cull Off
   HLSLPROGRAM
   #pragma vertex Vert
   #pragma fragment Frag
   #pragma target 3.0
   #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
   TEXTURE2D(_BaseMap); SAMPLER(sampler_BaseMap);
   CBUFFER_START(UnityPerMaterial)
   float4 _BaseMap_ST;
   float4 _BaseColor;
   CBUFFER_END
   struct Attributes { float4 positionOS:POSITION; float4 color:COLOR; float2 uv:TEXCOORD0; };
   struct Varyings { float4 positionCS:SV_POSITION; float4 color:COLOR; float2 uv:TEXCOORD0; };
   Varyings Vert(Attributes input) {
    Varyings output;
    output.positionCS = TransformObjectToHClip(input.positionOS.xyz);
    output.color = input.color * _BaseColor;
    output.uv = input.uv * _BaseMap_ST.xy + _BaseMap_ST.zw;
    return output;
   }
   half4 Frag(Varyings input):SV_Target {
    return SAMPLE_TEXTURE2D(_BaseMap, sampler_BaseMap, input.uv) * input.color;
   }
   ENDHLSL
  }
 }
}
'''


def _material(name: str, texture: str, *, additive: bool) -> str:
    dst = 1 if additive else 10
    return f'''%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!21 &2100000
Material:
  serializedVersion: 8
  m_ObjectHideFlags: 0
  m_CorrespondingSourceObject: {{fileID: 0}}
  m_PrefabInstance: {{fileID: 0}}
  m_PrefabAsset: {{fileID: 0}}
  m_Name: {name}
  m_Shader: {{fileID: 4800000, guid: {_guid('ParticlesUnlit.shader')}, type: 3}}
  m_Parent: {{fileID: 0}}
  m_ModifiedSerializedProperties: 0
  m_ValidKeywords: []
  m_InvalidKeywords: []
  m_LightmapFlags: 4
  m_EnableInstancingVariants: 0
  m_DoubleSidedGI: 0
  m_CustomRenderQueue: 3000
  stringTagMap:
    RenderType: Transparent
  disabledShaderPasses:
  - ShadowCaster
  m_SavedProperties:
    serializedVersion: 3
    m_TexEnvs:
    - _BaseMap:
        m_Texture: {{fileID: 2800000, guid: {_guid(texture)}, type: 3}}
        m_Scale: {{x: 1, y: 1}}
        m_Offset: {{x: 0, y: 0}}
    m_Ints: []
    m_Floats:
    - _SrcBlend: 5
    - _DstBlend: {dst}
    - _ZWrite: 0
    m_Colors:
    - _BaseColor: {{r: 1, g: 1, b: 1, a: 1}}
'''


def _uberfx_material(
    name: str,
    main_tex: str,
    *,
    detail_noise: str | None = None,
    alpha_override: str | None = None,
    flow: str | None = None,
    additive: bool = True,
    floats: dict[str, float] | None = None,
    colors: dict[str, tuple[float, float, float, float]] | None = None,
) -> str:
    dst = 1 if additive else 10
    tex_rows = [f'''    - _MainTex:
        m_Texture: {{fileID: 2800000, guid: {_guid(main_tex)}, type: 3}}
        m_Scale: {{x: 1, y: 1}}
        m_Offset: {{x: 0, y: 0}}''']
    for prop, tex in (("_DetailNoise", detail_noise), ("_AlphaOverride", alpha_override), ("_Flow", flow)):
        if tex:
            tex_rows.append(f'''    - {prop}:
        m_Texture: {{fileID: 2800000, guid: {_guid(tex)}, type: 3}}
        m_Scale: {{x: 1, y: 1}}
        m_Offset: {{x: 0, y: 0}}''')
    float_rows = [f"    - _SrcBlend: 5", f"    - _DstBlend: {dst}", "    - _ZWrite: 0"]
    for k, v in (floats or {}).items():
        float_rows.append(f"    - {k}: {v}")
    color_rows = ["    - _BaseColor: {r: 1, g: 1, b: 1, a: 1}"]
    for k, (r, g, b, a) in (colors or {}).items():
        color_rows.append(f"    - {k}: {{r: {r}, g: {g}, b: {b}, a: {a}}}")
    return f'''%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!21 &2100000
Material:
  serializedVersion: 8
  m_ObjectHideFlags: 0
  m_CorrespondingSourceObject: {{fileID: 0}}
  m_PrefabInstance: {{fileID: 0}}
  m_PrefabAsset: {{fileID: 0}}
  m_Name: {name}
  m_Shader: {{fileID: 4800000, guid: {_guid('UberFXSG.shadergraph')}, type: 3}}
  m_Parent: {{fileID: 0}}
  m_ModifiedSerializedProperties: 0
  m_ValidKeywords: []
  m_InvalidKeywords: []
  m_LightmapFlags: 4
  m_EnableInstancingVariants: 0
  m_DoubleSidedGI: 0
  m_CustomRenderQueue: 3000
  stringTagMap:
    RenderType: Transparent
  disabledShaderPasses:
  - ShadowCaster
  m_SavedProperties:
    serializedVersion: 3
    m_TexEnvs:
{chr(10).join(tex_rows)}
    m_Ints: []
    m_Floats:
{chr(10).join(float_rows)}
    m_Colors:
{chr(10).join(color_rows)}
'''


def _curve(keys: list[tuple[float, float]]) -> str:
    # Explicit one-sided tangents keep the authored segments linear in both engines.
    slopes = [(b - a) / (y - x) for (x, a), (y, b) in zip(keys, keys[1:])]
    points = []
    for i, (t, v) in enumerate(keys):
        points.append(f"        - serializedVersion: 3\n          time: {t}\n          value: {v}\n"
                      f"          inSlope: {slopes[max(0, i-1)]}\n          outSlope: {slopes[min(i, len(slopes)-1)]}\n"
                      "          tangentMode: 0\n          weightedMode: 0\n          inWeight: 0.33333334\n"
                      "          outWeight: 0.33333334")
    return ("\n      serializedVersion: 2\n      minMaxState: 1\n      scalar: 1\n      maxCurve:\n"
            "        serializedVersion: 2\n        m_Curve:\n" + "\n".join(points) +
            "\n        m_PreInfinity: 2\n        m_PostInfinity: 2\n        m_RotationOrder: 4")


def _constant(value: float) -> str:
    return f"{{serializedVersion: 2, minMaxState: 0, scalar: {value}}}"


def _gradient(keys) -> str:
    rows = ["        serializedVersion: 2"]
    for i, (_, r, g, b, a) in enumerate(keys):
        rows.append(f"        key{i}: {{r: {r}, g: {g}, b: {b}, a: {a}}}")
    for prefix in ('ctime', 'atime'):
        rows.extend(f"        {prefix}{i}: {round(t * 65535)}" for i, (t, *_) in enumerate(keys))
    rows.extend(["        m_Mode: 0", "        m_ColorSpace: -1", f"        m_NumColorKeys: {len(keys)}",
                 f"        m_NumAlphaKeys: {len(keys)}"])
    return "\n".join(rows)


def _particle_system(file_id: int, go_id: int, *, kind: str, child_id: int | None = None,
                     custom_data_override: int | None = None) -> str:
    shape_type, arc_mode, align_dir, custom_data_enabled = 0, 0, 0, 0
    uv_enabled = int(kind in ('embers', 'spark', 'glint'))
    gravity = -.012 if kind == 'smoke' else 0
    rot_speed = .24 if kind == 'smoke' else .9
    if kind == "smoke":
        life, speed, size, radius, count = 2.28, .21, .95, .24, 16
        colors = [(0, .54, .76, .86, .28), (.35, .42, .67, .78, .46),
                  (.74, .59, .72, .84, .32), (1, .7, .79, .87, 0)]
        sizes = [(0, .47), (.25, .86), (.76, 1.2), (1, 1.28)]
    elif kind == "pulse_ring":
        life, speed, size, radius, count = 2.05, .04, 1.32, .06, 4
        shape_type, arc_mode, rot_speed = 10, 3, .38
        colors = [(0, .82, .98, 1.0, .85), (.28, .28, .86, 1.0, .92),
                  (.72, .12, .48, .96, .52), (1, .06, .22, .75, 0)]
        sizes = [(0, .34), (.24, .82), (.68, 1.18), (1, 1.38)]
    elif kind == "velocity_rays":
        life, speed, size, radius, count = 1.55, .92, .22, .26, 16
        shape_type, arc_mode, align_dir, rot_speed = 10, 3, 1, 0
        colors = [(0, .96, .99, 1.0, .92), (.3, .36, .92, 1.0, .88),
                  (.76, .14, .56, .98, .46), (1, .08, .28, .72, 0)]
        sizes = [(0, .62), (.2, 1.05), (.75, .92), (1, .36)]
    elif kind == "arcane_core":
        life, speed, size, radius, count = 2.25, .06, 1.35, .10, 8
        shape_type, arc_mode, custom_data_enabled, rot_speed = 10, 3, 0, .32
        colors = [(0, .95, .92, 1.0, .94), (.3, .52, .84, 1.0, .96),
                  (.74, .78, .38, .98, .72), (1, .42, .14, .78, 0)]
        sizes = [(0, .52), (.22, .96), (.74, 1.18), (1, 1.30)]
    elif kind == "rune_motes":
        life, speed, size, radius, count = 1.85, .64, .28, .24, 20
        shape_type, arc_mode, rot_speed = 0, 0, .65
        colors = [(0, 1.0, .94, .68, .88), (.34, .62, .82, 1.0, .92),
                  (.78, .78, .36, .98, .58), (1, .46, .16, .8, 0)]
        sizes = [(0, .68), (.22, 1.0), (.78, .86), (1, .38)]
    else:
        life, speed, size, radius, count = {
            'embers': (.95, 1.08, .19, .22, 16),
            'spark': (1.28, .86, .24, .24, 32),
            'glint': (.9, .32, .19, .025, 1),
        }[kind]
        colors = [(0, 1, .92, .57, .66), (.32, 1, .81, .29, .86),
                  (.8, 1, .54, .12, .69), (1, .94, .32, .05, 0)]
        sizes = [(0, .75), (.18, 1), (.8, .86), (1, .46)]
    burst = f'''    m_Bursts:
    - serializedVersion: 2
      time: 0
      repeatInterval: 1
      countCurve: {_constant(count)}
      cycleCount: 1
      probability: 1'''
    submodule = "  SubModule:\n    serializedVersion: 2\n    enabled: 0\n    subEmitters: []\n"
    if child_id is not None:
        submodule = f'''  SubModule:
    serializedVersion: 2
    enabled: 1
    subEmitters:
    - serializedVersion: 3
      emitter: {{fileID: {child_id}}}
      type: 2
      properties: 0
      emitProbability: 1
'''
    if custom_data_override is not None:
        custom_data_enabled = custom_data_override
    custom_data_block = (
        "  CustomDataModule:\n"
        "    serializedVersion: 2\n"
        f"    enabled: {custom_data_enabled}\n"
        "    mode0: 1\n"
        "    vectorComponentCount0: 1\n"
        f"    vector0_0:{_curve([(0, 0), (1, 1)])}\n"
        if custom_data_enabled else ""
    )
    return f'''--- !u!198 &{file_id}
ParticleSystem:
  m_ObjectHideFlags: 0
  m_CorrespondingSourceObject: {{fileID: 0}}
  m_PrefabInstance: {{fileID: 0}}
  m_PrefabAsset: {{fileID: 0}}
  m_GameObject: {{fileID: {go_id}}}
  serializedVersion: 8
  lengthInSec: 2.6
  simulationSpeed: 1
  looping: 0
  prewarm: 0
  playOnAwake: {int(kind != 'glint')}
  useUnscaledTime: 0
  startDelay: {_constant(0)}
  moveWithTransform: 1
  scalingMode: 0
  randomSeed: {SEED}
  autoRandomSeed: 0
  InitialModule:
    serializedVersion: 3
    enabled: 1
    startLifetime: {_constant(life)}
    startSpeed: {_constant(speed)}
    startSize: {_constant(size)}
    startRotation: {_constant(0)}
    startColor: {{serializedVersion: 2, minMaxState: 0, maxColor: {{r: 1, g: 1, b: 1, a: 1}}}}
    gravityModifier: {_constant(gravity)}
    maxNumParticles: 32
    size3D: 0
    rotation3D: 0
  ShapeModule:
    serializedVersion: 6
    enabled: 1
    type: {shape_type}
    radius: {{value: {radius}, mode: 0, spread: 0, speed: {_constant(1)}}}
    radiusThickness: 1
    arc: {{value: 360, mode: {arc_mode}, spread: 0, speed: {_constant(1)}}}
    angle: 0
    alignToDirection: {align_dir}
    randomDirectionAmount: 0
    sphericalDirectionAmount: 0
    randomPositionAmount: 0
    m_Position: {{x: 0, y: 0, z: 0}}
    m_Rotation: {{x: 0, y: 0, z: 0}}
    m_Scale: {{x: 1, y: 1, z: 1}}
  EmissionModule:
    serializedVersion: 4
    enabled: 1
    rateOverTime: {_constant(0)}
    rateOverDistance: {_constant(0)}
    m_BurstCount: 1
{burst}
  SizeModule:
    enabled: 1
    curve:{_curve(sizes)}
    separateAxes: 0
  ColorModule:
    enabled: 1
    gradient:
      serializedVersion: 2
      minMaxState: 1
      maxGradient:
{_gradient(colors)}
  RotationModule:
    enabled: 1
    separateAxes: 0
    curve: {_constant(rot_speed)}
  UVModule:
    serializedVersion: 2
    enabled: {uv_enabled}
    mode: 0
    timeMode: 0
    tilesX: 4
    tilesY: 1
    animationType: 0
    rowMode: 0
    cycles: 1
    uvChannelMask: 1
    frameOverTime:{_curve([(0, 0), (1, 1)])}
    startFrame: {_constant(0)}
{custom_data_block}{submodule}'''


def _renderer(file_id: int, go_id: int, material: str, *, order: int, stretched: bool = False) -> str:
    return f'''--- !u!199 &{file_id}
ParticleSystemRenderer:
  m_ObjectHideFlags: 0
  m_CorrespondingSourceObject: {{fileID: 0}}
  m_PrefabInstance: {{fileID: 0}}
  m_PrefabAsset: {{fileID: 0}}
  m_GameObject: {{fileID: {go_id}}}
  m_Enabled: 1
  serializedVersion: 6
  m_CameraVelocityScale: 0
  m_VelocityScale: {0.32 if stretched else 0.25}
  m_LengthScale: {1.35 if stretched else 1}
  m_RenderMode: {1 if stretched else 0}
  m_SortMode: 0
  m_MinParticleSize: 0
  m_MaxParticleSize: 0.5
  m_RenderAlignment: 0
  m_Pivot: {{x: 0, y: 0, z: 0}}
  m_RenderingLayerMask: 1
  m_ApplyActiveColorSpace: 1
  m_UseCustomVertexStreams: 0
  m_VertexStreams: 00010304
  m_Materials:
  - {{fileID: 2100000, guid: {_guid(material)}, type: 2}}
  m_TrailMaterial: {{fileID: 0}}
  m_MaskInteraction: 0
  m_EnableGPUInstancing: 0
  m_AllowRoll: 1
  m_FreeformStretching: 0
  m_RotateWithStretchDirection: 0
  m_SortingOrder: {order}
  m_SortingFudge: 0
'''


def _game_object(file_id: int, name: str, components: list[int]) -> str:
    rows = "\n".join(f"  - component: {{fileID: {component}}}" for component in components)
    return f'''--- !u!1 &{file_id}
GameObject:
  m_ObjectHideFlags: 0
  m_CorrespondingSourceObject: {{fileID: 0}}
  m_PrefabInstance: {{fileID: 0}}
  m_PrefabAsset: {{fileID: 0}}
  serializedVersion: 6
  m_Component:
{rows}
  m_Layer: 0
  m_Name: {name}
  m_TagString: Untagged
  m_Icon: {{fileID: 0}}
  m_NavMeshLayer: 0
  m_StaticEditorFlags: 0
  m_IsActive: 1
'''


def _transform(file_id: int, go_id: int, father: int, *children: int) -> str:
    child_refs = ''.join(f'\n  - {{fileID: {child}}}' for child in children) or ' []'
    return f'''--- !u!4 &{file_id}
Transform:
  m_ObjectHideFlags: 0
  m_CorrespondingSourceObject: {{fileID: 0}}
  m_PrefabInstance: {{fileID: 0}}
  m_PrefabAsset: {{fileID: 0}}
  m_GameObject: {{fileID: {go_id}}}
  serializedVersion: 2
  m_LocalRotation: {{x: 0, y: 0, z: 0, w: 1}}
  m_LocalPosition: {{x: 0, y: 0, z: 0}}
  m_LocalScale: {{x: 1, y: 1, z: 1}}
  m_ConstrainProportionsScale: 0
  m_Children:{child_refs}
  m_Father: {{fileID: {father}}}
  m_LocalEulerAnglesHint: {{x: 0, y: 0, z: 0}}
'''


def _prefab(name: str) -> str:
    if name == 'SmokeBurst_CC0':
        root_kind, child_kind = 'smoke', 'embers'
        root_name, child_name = 'SmokeEmitter', 'Embers'
        root_material, child_material = 'SmokeMaterial.mat', 'SparkMaterial.mat'
        sub_child, child_stretched = None, False
    elif name == 'SparkFlipbook_CC0':
        root_kind, child_kind = 'spark', 'glint'
        root_name, child_name = 'SparkEmitter', 'DeathGlints'
        root_material, child_material = 'SparkMaterial.mat', 'SparkMaterial.mat'
        sub_child, child_stretched = 198100, False
    elif name == 'PlasmaRing_CC0':
        root_kind, child_kind = 'pulse_ring', 'velocity_rays'
        root_name, child_name = 'ShockwaveRing', 'VelocityRays'
        root_material, child_material = 'PulseMaterial.mat', 'StreakMaterial.mat'
        sub_child, child_stretched = None, True
    elif name == 'ArcaneDissolve_CC0':
        root_kind, child_kind = 'arcane_core', 'rune_motes'
        root_name, child_name = 'ArcaneSigilCore', 'RuneMotes'
        root_material, child_material = 'ArcaneDissolveMaterial.mat', 'ArcaneMoteMaterial.mat'
        sub_child, child_stretched = None, False
    else:
        raise ValueError(f"unknown Shuriken case: {name}")
    nested = sub_child is not None
    root_children = (4100,) if nested else (4100, 4200)
    emitter_children = (4200,) if nested else ()
    return ("%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n" +
            _game_object(1000, "Effect", [4000]) +
            _transform(4000, 1000, 0, *root_children) +
            _game_object(1100, root_name, [4100, 198000, 199000]) +
            _transform(4100, 1100, 4000, *emitter_children) +
            _particle_system(198000, 1100, kind=root_kind, child_id=sub_child) +
            _renderer(199000, 1100, root_material, order=0) +
            _game_object(1200, child_name, [4200, 198100, 199100]) +
            _transform(4200, 1200, 4100 if nested else 4000) +
            _particle_system(198100, 1200, kind=child_kind) +
            _renderer(199100, 1200, child_material, order=1, stretched=child_stretched))


def _settings() -> str:
    return '''%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!129 &1
PlayerSettings:
  m_ObjectHideFlags: 0
  serializedVersion: 26
  companyName: CC0
  productName: Shuriken CC0 Examples
  m_ActiveColorSpace: 1
  usePlayerLog: 1
'''


def _write(path: Path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data, encoding="utf-8", newline="\n")


def build(name: str, project: Path) -> Path:
    """Write one complete deterministic Unity project and return its real prefab."""
    if name not in NATIVE_CASES:
        raise ValueError(f"unknown Shuriken case: {name}")
    project = Path(project)
    if project.exists() or project.is_symlink():
        raise FileExistsError('Author examples in a new directory; no project will be overwritten')
    assets = project / "Assets" / "Bridge"
    editor = assets / "Editor"
    project.mkdir(parents=True)
    _write(project / "ProjectSettings" / "ProjectVersion.txt", f"m_EditorVersion: {EDITOR}\n")
    _write(project / "ProjectSettings" / "ProjectSettings.asset", _settings())
    _write(project / "Packages" / "manifest.json", json.dumps({"dependencies": {
        "com.unity.modules.imageconversion": "1.0.0",
        "com.unity.modules.jsonserialize": "1.0.0",
        "com.unity.modules.particlesystem": "1.0.0",
        "com.unity.modules.physics": "1.0.0",
        "com.unity.render-pipelines.universal": URP,
    }}, indent=2, sort_keys=True) + "\n")

    files = {
        "Effect.prefab": (_prefab(name), "PrefabImporter"),
        "ParticlesUnlit.shader": (PARTICLE_SHADER, "ShaderImporter"),
        "Light.shader": ((unity.HERE / "Light.shader").read_text('utf8'), "ShaderImporter"),
    }
    if name in ('SmokeBurst_CC0', 'SparkFlipbook_CC0'):
        files["SparkMaterial.mat"] = (_material("SparkMaterial", "spark_flipbook.png", additive=True), "NativeFormatImporter")
        files["spark_flipbook.png"] = (_spark_png(), "TextureImporter")
    if name == 'SmokeBurst_CC0':
        files['SmokeMaterial.mat'] = (_material('SmokeMaterial', 'smoke.png', additive=False), 'NativeFormatImporter')
        files['smoke.png'] = (_smoke_png(), 'TextureImporter')
    elif name == 'PlasmaRing_CC0':
        files['PulseMaterial.mat'] = (_material('PulseMaterial', 'pulse_ring.png', additive=True), 'NativeFormatImporter')
        files['pulse_ring.png'] = (_pulse_ring_png(), 'TextureImporter')
        files['StreakMaterial.mat'] = (_material('StreakMaterial', 'streak_bolt.png', additive=True), 'NativeFormatImporter')
        files['streak_bolt.png'] = (_streak_bolt_png(), 'TextureImporter')
    elif name == 'ArcaneDissolve_CC0':
        files['UberFXSG.shadergraph'] = (UBERFX_SHADERGRAPH_CC0, 'ScriptedImporter')
        files['ArcaneDissolveMaterial.mat'] = (_uberfx_material(
            'ArcaneDissolveMaterial', 'arcane_orb.png',
            detail_noise='noise_tile.png', alpha_override='radial_mask.png', flow='swirl_flow.png',
            additive=True,
            floats={
                'p_DisolveAmount': 0.08,
                'p_DisolveSoftness': 0.11,
                'p_DistortionIntensity': 0.055,
                'p_BillboardRadialFeather': 0.16,
            },
            colors={
                'p_MainTexturePanning': (0.06, -0.09, 0, 0),
                'p_DetailNoisePanning': (-0.24, 0.32, 0, 0),
                'p_Disolve_Fade_Range': (0.28, 0.98, 0, 0),
            },
        ), 'NativeFormatImporter')
        files['ArcaneMoteMaterial.mat'] = (_uberfx_material(
            'ArcaneMoteMaterial', 'arcane_orb.png',
            detail_noise='noise_tile.png',
            additive=True,
            floats={'p_DisolveAmount': 0.15, 'p_DisolveSoftness': 0.12},
            colors={'p_DetailNoisePanning': (0.18, 0.28, 0, 0)},
        ), 'NativeFormatImporter')
        files['arcane_orb.png'] = (_arcane_orb_png(), 'TextureImporter')
        files['noise_tile.png'] = (_noise_tile_png(), 'TextureImporter')
        files['radial_mask.png'] = (_radial_mask_png(), 'TextureImporter')
        files['swirl_flow.png'] = (_swirl_flow_png(), 'TextureImporter')
    for filename, (content, importer) in files.items():
        _write(assets / filename, content)
        meta = _texture_meta(filename) if importer == 'TextureImporter' else _meta(importer, filename)
        _write(assets / (filename + '.meta'), meta)

    # Keep the native capture source inside each project so a checkout is portable.
    for filename in (*unity.SCRIPTS, "NativePlayback.cs"):
        source = unity.HERE / filename
        destination = editor / filename if filename in unity.SCRIPTS else assets / filename
        _write(destination, source.read_text('utf8'))
        _write(destination.with_name(destination.name + '.meta'), _meta('MonoImporter', filename))

    return assets / "Effect.prefab"


if __name__ == "__main__":
    raise SystemExit('Use python -B -m scripts.check_examples --new-root <new-directory>')
