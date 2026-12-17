"""Author deterministic CC0 Shuriken source projects.

The two effects are authored from numeric primitives and PNG bytes generated here.
No screenshots, downloaded assets, or commercial materials are inputs.
"""
from __future__ import annotations

from hashlib import sha256
import json
from math import cos, exp, sin, sqrt
from pathlib import Path
import struct
import sys
import zlib

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.unity_urp import parser_emitter as unity

SAMPLES = Path(__file__).resolve().parents[1] / "examples" / "cc0-demo-vfx"
NATIVE_CASES = ("SmokeBurst_CC0", "SparkFlipbook_CC0")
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


def _particle_system(file_id: int, go_id: int, *, kind: str, child_id: int | None = None) -> str:
    if kind == "smoke":
        life, speed, size, radius, count = 2.28, .21, .95, .24, 16
        colors = [(0, .54, .76, .86, .28), (.35, .42, .67, .78, .46),
                  (.74, .59, .72, .84, .32), (1, .7, .79, .87, 0)]
        sizes = [(0, .47), (.25, .86), (.76, 1.2), (1, 1.28)]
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
    gravityModifier: {_constant(-.012 if kind == 'smoke' else 0)}
    maxNumParticles: 32
    size3D: 0
    rotation3D: 0
  ShapeModule:
    serializedVersion: 6
    enabled: 1
    type: 0
    radius: {{value: {radius}, mode: 0, spread: 0, speed: {_constant(1)}}}
    radiusThickness: 1
    arc: {{value: 360, mode: 0, spread: 0, speed: {_constant(1)}}}
    angle: 0
    alignToDirection: 0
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
    curve: {_constant(.24 if kind == 'smoke' else .9)}
  UVModule:
    serializedVersion: 2
    enabled: {int(kind != 'smoke')}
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
{submodule}'''


def _renderer(file_id: int, go_id: int, material: str, *, order: int) -> str:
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
  m_VelocityScale: 0.25
  m_LengthScale: 1
  m_RenderMode: 0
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
    smoke = name == 'SmokeBurst_CC0'
    root_kind, child_kind = ('smoke', 'embers') if smoke else ('spark', 'glint')
    root_name, child_name = ('SmokeEmitter', 'Embers') if smoke else ('SparkEmitter', 'DeathGlints')
    root_material = 'SmokeMaterial.mat' if smoke else 'SparkMaterial.mat'
    root_children = (4100, 4200) if smoke else (4100,)
    emitter_children = () if smoke else (4200,)
    return ("%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n" +
            _game_object(1000, "Effect", [4000]) +
            _transform(4000, 1000, 0, *root_children) +
            _game_object(1100, root_name, [4100, 198000, 199000]) +
            _transform(4100, 1100, 4000, *emitter_children) +
            _particle_system(198000, 1100, kind=root_kind, child_id=None if smoke else 198100) +
            _renderer(199000, 1100, root_material, order=0) +
            _game_object(1200, child_name, [4200, 198100, 199100]) +
            _transform(4200, 1200, 4000 if smoke else 4100) +
            _particle_system(198100, 1200, kind=child_kind) +
            _renderer(199100, 1200, "SparkMaterial.mat", order=1))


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
        "SparkMaterial.mat": (_material("SparkMaterial", "spark_flipbook.png", additive=True), "NativeFormatImporter"),
        "spark_flipbook.png": (_spark_png(), "TextureImporter"),
    }
    if name == 'SmokeBurst_CC0':
        files['SmokeMaterial.mat'] = (_material('SmokeMaterial', 'smoke.png', additive=False), 'NativeFormatImporter')
        files['smoke.png'] = (_smoke_png(), 'TextureImporter')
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
