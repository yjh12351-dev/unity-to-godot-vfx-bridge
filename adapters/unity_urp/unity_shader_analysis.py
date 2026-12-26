"""Pure static analysis of Unity .shader, .shadergraph, and .fbx.meta files.

Never executes HLSL/CG/ShaderGraph code or emits vendor/asset filenames.
"""
from __future__ import annotations

import json
import math
import re
from typing import Any

# Standard Unity ShaderLab blend factor names -> normalized token.
_BLEND_FACTOR: dict[str, str] = {
    'one': 'one',
    'zero': 'zero',
    'srcalpha': 'src_alpha',
    'oneminussrcalpha': 'one_minus_src_alpha',
    'dstcolor': 'dst_color',
    'srccolor': 'src_color',
    'oneminusdstcolor': 'one_minus_dst_color',
    'oneminussrccolor': 'one_minus_src_color',
    'dstalpha': 'dst_alpha',
    'oneminusdstalpha': 'one_minus_dst_alpha',
}

# Normalized (src, dst) -> (ir_blend, src_alpha)
_BLEND_PAIR: dict[tuple[str, str], tuple[str, bool]] = {
    ('src_alpha', 'one'): ('add', True),
    ('one', 'one'): ('add', False),
    ('one_minus_dst_color', 'one'): ('add', False),
    ('src_alpha', 'one_minus_src_alpha'): ('alpha', True),
    ('one', 'one_minus_src_alpha'): ('premultiplied', False),
    ('dst_color', 'zero'): ('multiply', False),
    ('zero', 'src_color'): ('multiply', False),
    ('dst_color', 'src_color'): ('multiply', False),
}

_CULL_VALUES = {'off': 'disabled', 'back': 'back', 'front': 'front'}
_CULL_INT = {0: 'disabled', 1: 'front', 2: 'back'}

_SHADER_BLEND_RE = re.compile(
    r'\bBlend\s+(?:\d+\s+)?([A-Za-z_][A-Za-z0-9_\[\]]*)\s+([A-Za-z_][A-Za-z0-9_\[\]]*)',
    re.I,
)
_SHADER_BLEND_OFF_RE = re.compile(r'\bBlend\s+Off\b', re.I)
_SHADER_BLENDOP_RE = re.compile(r'\bBlendOp\s+(?:\d+\s+)?([A-Za-z]+)', re.I)
_SHADER_CULL_RE = re.compile(r'\bCull\s+(Off|Back|Front|\[\w+\])', re.I)
_SHADER_ZWRITE_RE = re.compile(r'\bZWrite\s+(Off|On|\[\w+\])', re.I)
_SHADER_TAG_RE = re.compile(r'"(Queue|RenderType)"\s*=\s*"([^"]+)"', re.I)
_SHADER_NAME_RE = re.compile(r'\bShader\s+"([^"]+)"')

# Property default parser: _Name ("Label", Float|Range(...)|Int) = 1.5
_PROP_FLOAT_RE = re.compile(
    r'^\s*(_?[A-Za-z][A-Za-z0-9_]*)\s*\(\s*"[^"]*"\s*,\s*(?:Float|Int|Range\s*\([^)]*\))\s*\)\s*=\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)',
    re.M | re.I,
)
_PROP_COLOR_RE = re.compile(
    r'^\s*(_?[A-Za-z][A-Za-z0-9_]*)\s*\(\s*"[^"]*"\s*,\s*(?:Color|Vector)\s*\)\s*=\s*\(\s*([^)]+)\)',
    re.M | re.I,
)


def _strip_comments(source: str) -> str:
    return re.sub(r'/\*.*?\*/|//[^\n]*', '', source, flags=re.S)


def cull_from_numeric(value: Any) -> str | None:
    try:
        idx = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    return _CULL_INT.get(idx)


def _extract_properties_block(text: str) -> tuple[dict[str, float], dict[str, list[float]]]:
    floats: dict[str, float] = {}
    vectors: dict[str, list[float]] = {}
    match = re.search(r'\bProperties\s*\{', text)
    if not match:
        return floats, vectors
    start = match.end()
    depth = 1
    pos = start
    limit = min(len(text), start + 65536)
    while pos < limit and depth > 0:
        ch = text[pos]
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
        pos += 1
    block = text[start:pos - 1]
    for m in _PROP_FLOAT_RE.finditer(block):
        try:
            val = float(m.group(2))
        except ValueError:
            continue
        if math.isfinite(val):
            floats[m.group(1)] = val
    for m in _PROP_COLOR_RE.finditer(block):
        parts = [p.strip() for p in m.group(2).split(',')]
        if len(parts) >= 2:
            try:
                nums = [float(p) for p in parts[:4]]
            except ValueError:
                continue
            if all(math.isfinite(v) for v in nums):
                vectors[m.group(1)] = nums
    return floats, vectors


def analyze_shader_text(source: str) -> dict[str, Any]:
    """Statically inspect a Unity .shader file for render state and VFX cues."""
    text = _strip_comments(source)
    name_match = _SHADER_NAME_RE.search(text)
    shader_label = name_match.group(1) if name_match else ''
    is_urp = 'universal render pipeline/' in shader_label.casefold()

    blend: str | None = None
    src_alpha: bool | None = None
    blend_op: str | None = None
    blend_parameterized = False

    for m in _SHADER_BLEND_RE.finditer(text):
        src_raw, dst_raw = m.group(1), m.group(2)
        if src_raw.startswith('[') or dst_raw.startswith('['):
            blend_parameterized = True
            continue
        src = _BLEND_FACTOR.get(src_raw.casefold())
        dst = _BLEND_FACTOR.get(dst_raw.casefold())
        if src and dst and (src, dst) in _BLEND_PAIR:
            blend, src_alpha = _BLEND_PAIR[(src, dst)]
            break

    if blend is None and not blend_parameterized and _SHADER_BLEND_OFF_RE.search(text):
        blend = 'alpha'
        src_alpha = True

    op_match = _SHADER_BLENDOP_RE.search(text)
    if op_match:
        blend_op = op_match.group(1).casefold()

    cull: str | None = None
    cull_match = _SHADER_CULL_RE.search(text)
    if cull_match:
        cull_val = cull_match.group(1).casefold()
        if not cull_val.startswith('['):
            cull = _CULL_VALUES.get(cull_val)

    zwrite: bool | None = None
    zwrite_match = _SHADER_ZWRITE_RE.search(text)
    if zwrite_match:
        zw_val = zwrite_match.group(1).casefold()
        if zw_val == 'off':
            zwrite = False
        elif zw_val == 'on':
            zwrite = True

    tags = {m.group(1).casefold(): m.group(2).casefold() for m in _SHADER_TAG_RE.finditer(text)}
    is_transparent = 'transparent' in tags.get('queue', '') or 'transparent' in tags.get('rendertype', '')

    has_grab_pass = bool(re.search(
        r'\b(?:GrabPass|_GrabTexture|_CameraOpaqueTexture|SampleSceneColor|SHADERGRAPH_SAMPLE_SCENE_COLOR|ComputeGrabScreenPos)\b',
        text,
    ))

    has_fresnel = bool(re.search(
        r'\b(?:FresnelEffect|_Fresnel|_FresnelPower|_RimPower|_RimIntensity|_EdgePower)\b'
        r'|1\.0?\s*-\s*(?:saturate|abs)\s*\(\s*dot\s*\(',
        text,
        re.I,
    ))

    uses_luma_alpha = bool(
        (blend == 'add' and src_alpha is False)
        or re.search(r'\.a\s*[*+]?=\s*[^;\n]*\.(?:r|x)\b', text)
        or re.search(r'dot\s*\([^;\n]*vec3|float3\s*\(\s*0\.2(?:99|126)', text, re.I)
    )

    # Detect classic Unity Legacy particle 2.0 * _TintColor idiom (never on URP).
    tint_multiplier = 1.0
    if not is_urp and re.search(
        r'(?:2\.0f?\s*\*\s*[^;\n]*_TintColor|_TintColor\s*\*\s*2\.0f?\b|2\.0f?\s*\*\s*\w+\.color\s*\*)',
        text,
    ):
        tint_multiplier = 2.0

    default_floats, default_vectors = _extract_properties_block(text)

    # Heuristic check for additive/alpha keywords in ShaderLab name if Blend wasn't literal.
    if blend is None and not blend_parameterized:
        folded = shader_label.casefold()
        if 'additive' in folded or '/add' in folded:
            blend = 'add'
            src_alpha = True
        elif 'multiply' in folded:
            blend = 'multiply'
            src_alpha = False
        elif 'premultipl' in folded:
            blend = 'premultiplied'
            src_alpha = False

    return {
        'kind': 'shader',
        'is_urp': is_urp,
        'blend': blend,
        'src_alpha': src_alpha,
        'blend_op': blend_op,
        'blend_parameterized': blend_parameterized,
        'cull': cull,
        'zwrite': zwrite,
        'is_transparent': is_transparent,
        'has_grab_pass': has_grab_pass,
        'has_fresnel': has_fresnel,
        'uses_luma_alpha': uses_luma_alpha,
        'tint_multiplier': tint_multiplier,
        'default_floats': default_floats,
        'default_vectors': default_vectors,
    }


def _iter_json_objects(source: str, max_objects: int = 2048):
    decoder = json.JSONDecoder()
    pos = 0
    length = len(source)
    count = 0
    while pos < length and count < max_objects:
        idx = source.find('{', pos)
        if idx < 0:
            break
        try:
            obj, end = decoder.raw_decode(source, idx)
        except json.JSONDecodeError:
            pos = idx + 1
            continue
        if isinstance(obj, dict):
            count += 1
            yield obj
        pos = end


def analyze_shadergraph_text(source: str) -> dict[str, Any]:
    """Statically inspect a Unity .shadergraph JSON document stream."""
    blend: str | None = None
    src_alpha: bool | None = None
    cull: str | None = None
    zwrite: bool | None = None
    is_transparent = False
    has_grab_pass = False
    has_fresnel = False
    alpha_clip = False

    # Unity URP TargetData enums:
    # m_SurfaceType: 0 = Opaque, 1 = Transparent
    # m_AlphaMode / m_BlendMode: 0 = Alpha, 1 = Premultiply, 2 = Additive, 3 = Multiply
    # m_RenderFace: 0 = Front (Cull Back), 1 = Back (Cull Front), 2 = Both (Cull Off)
    # m_ZWriteControl: 0 = Auto, 1 = ForceEnabled, 2 = ForceDisabled
    alpha_modes = {
        0: ('alpha', True),
        1: ('premultiplied', False),
        2: ('add', True),
        3: ('multiply', False),
    }
    render_faces = {0: 'back', 1: 'front', 2: 'disabled'}

    if re.search(r'"SceneColorNode"|"CameraOpaqueTexture"', source):
        has_grab_pass = True
    if re.search(r'"FresnelNode"|"FresnelEffect"', source):
        has_fresnel = True

    for obj in _iter_json_objects(source):
        obj_type = str(obj.get('m_Type') or '')
        if 'SceneColorNode' in obj_type:
            has_grab_pass = True
        if 'FresnelNode' in obj_type:
            has_fresnel = True
        if 'm_SurfaceType' in obj:
            surface = obj.get('m_SurfaceType')
            if surface == 1 or str(surface).casefold() == 'transparent':
                is_transparent = True
        if 'm_AlphaMode' in obj or 'm_BlendMode' in obj:
            raw_mode = obj.get('m_AlphaMode', obj.get('m_BlendMode'))
            if isinstance(raw_mode, int) and raw_mode in alpha_modes:
                blend, src_alpha = alpha_modes[raw_mode]
            elif isinstance(raw_mode, str):
                folded = raw_mode.casefold()
                if 'add' in folded:
                    blend, src_alpha = 'add', True
                elif 'premult' in folded:
                    blend, src_alpha = 'premultiplied', False
                elif 'mult' in folded:
                    blend, src_alpha = 'multiply', False
                elif 'alpha' in folded:
                    blend, src_alpha = 'alpha', True
        if 'm_RenderFace' in obj and obj['m_RenderFace'] in render_faces:
            cull = render_faces[obj['m_RenderFace']]
        if 'm_ZWriteControl' in obj:
            zw = obj['m_ZWriteControl']
            if zw == 1:
                zwrite = True
            elif zw == 2:
                zwrite = False
        if obj.get('m_AlphaClip'):
            alpha_clip = True

    if not is_transparent and blend is None:
        # Check serialized JSON fragments for older graphs with string surface type.
        if re.search(r'"m_SurfaceType"\s*:\s*(?:1|"Transparent")', source):
            is_transparent = True

    return {
        'kind': 'shadergraph',
        'is_urp': True,
        'blend': blend,
        'src_alpha': src_alpha,
        'blend_op': None,
        'blend_parameterized': False,
        'cull': cull,
        'zwrite': zwrite,
        'is_transparent': is_transparent,
        'has_grab_pass': has_grab_pass,
        'has_fresnel': has_fresnel,
        'uses_luma_alpha': False,
        'alpha_clip': alpha_clip,
        'tint_multiplier': 1.0,
        'default_floats': {},
        'default_vectors': {},
    }


def parse_fbx_meta(meta_text: str) -> dict[str, Any]:
    """Extract Unity ModelImporter scale and axis flags from a .fbx.meta file."""
    result: dict[str, Any] = {
        'global_scale': 1.0,
        'use_file_scale': True,
        'file_scale': None,
        'bake_axis_conversion': False,
    }
    for key, pattern, cast in (
        ('global_scale', r'^\s*globalScale:\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*$', float),
        ('file_scale', r'^\s*fileScale:\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*$', float),
        ('use_file_scale', r'^\s*useFileScale:\s*(\d+)\s*$', lambda s: int(s) != 0),
        ('bake_axis_conversion', r'^\s*bakeAxisConversion:\s*(\d+)\s*$', lambda s: int(s) != 0),
    ):
        match = re.search(pattern, meta_text, re.M)
        if match:
            try:
                value = cast(match.group(1))
            except ValueError:
                continue
            if isinstance(value, float) and (not math.isfinite(value) or value <= 0):
                continue
            result[key] = value
    return result
