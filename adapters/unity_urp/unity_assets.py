"""Force Text references and content-addressed resources for Shuriken imports."""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import stat

from PIL import Image
import yaml

from core.transforms import srgb_to_linear
from vfx_ir_bridge.uberfx import (
    TEXTURE_ALIASES,
    map_uberfx_properties,
    texture_slots_from_saved_properties,
)
from .unity_shader_analysis import (
    analyze_shader_text,
    analyze_shadergraph_text,
    cull_from_numeric,
    parse_fbx_meta,
)

HEADER = re.compile(r'^--- !u!\d+ &(-?\d+)(?: stripped)?[ \t]*\r?$', re.M)
GUID = re.compile(r'^guid:[ \t]*[\'"]?([a-f0-9]{32})[\'"]?\s*$', re.M | re.I)
BUILTINS = {'0'*16 + 'e' + '0'*15: 'builtin_extra', '0'*16 + 'f' + '0'*15: 'builtin_default'}
MESHES = {10202: 'cube', 10206: 'cylinder', 10207: 'sphere', 10208: 'capsule', 10209: 'plane', 10210: 'quad'}
BLENDS = {(1, 1): 'add', (5, 1): 'add', (5, 10): 'alpha', (1, 10): 'premultiplied', (2, 0): 'multiply'}

_TINT_COLOR_KEYS = (
    '_BaseColor', '_TintColor', '_Color', '_MainColor', '_CoreColor', '_Color0', '_Tint', '_EmissionColor',
)
_INTENSITY_FLOAT_KEYS = (
    '_Emission', '_EmissionPower', '_EmissionGain', '_EmissionIntensity',
    '_Intensity', '_Brightness', '_Glow', '_GlowIntensity',
)
_REFRACT_FLOAT_KEYS = (
    '_BumpAmt', '_Distortion', '_DistortionStrength', '_DistortStrength',
    '_Refract', '_Refraction', '_RefractionStrength', '_HeatDistortion',
)
_FRESNEL_FLOAT_KEYS = ('_FresnelPower', '_Fresnel', '_RimPower', '_EdgePower', '_FresnelExponent')
_ALL_TEXTURE_ALIASES_FOLDED = {
    alias.casefold() for aliases in TEXTURE_ALIASES.values() for alias in aliases
}

MAX_YAML_BYTES = 32 << 20
MAX_META_BYTES = 4 << 20
MAX_JSON_BYTES = 16 << 20
MAX_TEXTURE_BYTES = 64 << 20
MAX_ASSET_BYTES = 1024 << 20
MAX_YAML_NODES = 500_000
MAX_YAML_DOCUMENTS = 16_384
MAX_INDEX_ENTRIES = 500_000
_MAX_PARENT_DEPTH = 16


def _check_link(path):
    """Reject symlink/reparse-point entries directly inside an asset/bundle boundary."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    flags = getattr(info, 'st_file_attributes', 0)
    if stat.S_ISLNK(info.st_mode) or flags & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError('Symlink or reparse point in asset path')
    return info


def safe_path(path):
    """Normalize a local path without rejecting valid user ancestors (OneDrive, junctions, /var, UNC)."""
    raw = str(path)
    if '\x00' in raw:
        raise ValueError('Unsafe asset path')
    p = Path(raw)
    if p.drive and not p.drive.startswith('\\\\') and not p.root:
        raise ValueError('Unsafe asset path')
    if os.name == 'nt' and p.root and not p.drive:
        raise ValueError('Unsafe asset path')
    return p.resolve(strict=False)


def read_limited(path, limit=MAX_YAML_BYTES) -> bytes:
    """Read a regular file up to the given byte limit."""
    path = safe_path(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        raise ValueError('Expected a regular file within the input size limit')
    with open(path, 'rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Expected a regular file within the input size limit')
    return data


def load_json(data, **kwargs):
    """Decode bounded JSON payloads using stdlib json.loads."""
    if len(data) > MAX_JSON_BYTES:
        raise ValueError('JSON size limit exceeded')
    return json.loads(bytes(data).decode('utf-8-sig'), **kwargs)


def _text(path):
    return read_limited(path, MAX_META_BYTES).decode('utf-8-sig')


class _Loader(yaml.SafeLoader):
    remaining = MAX_YAML_NODES
    depth = 0

    def construct_mapping(self, node, deep=False):
        value = super().construct_mapping(node, deep)
        if len(value) != len(node.value):
            raise ValueError('Duplicate Unity field or unsupported merge')
        return value

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise ValueError('YAML aliases are not Unity object references')
        self.depth += 1
        self.remaining -= 1
        if self.depth > 64 or self.remaining < 0:
            raise ValueError('Unity YAML complexity limit exceeded')
        node = super().compose_node(parent, index)
        self.depth -= 1
        return node


def documents(data):
    if len(data) > MAX_YAML_BYTES:
        raise ValueError('Unity YAML size limit exceeded')
    text = data.decode('utf-8-sig')
    for count, _ in enumerate(HEADER.finditer(text), 1):
        if count > MAX_YAML_DOCUMENTS:
            raise ValueError('Unity document count limit exceeded')
    parts = HEADER.split(text)
    remaining = MAX_YAML_NODES
    if len(parts) == 1:
        parts = ['', '1', parts[0]]
    seen = set()
    for ref, body in zip(parts[1::2], parts[2::2]):
        if int(ref) in seen:
            raise ValueError('Duplicate Unity file ID')
        seen.add(int(ref))
        # Protect digit-only GUIDs from YAML 1.1 octal and integer resolution.
        body = re.sub(r'(\bguid:\s*)([a-fA-F0-9]{32})\b', r'\1"\2"', body)
        try:
            loader = _Loader(body)
            loader.remaining = remaining
            try:
                obj = loader.get_single_data()
                remaining = loader.remaining
            finally:
                loader.dispose()
        except yaml.YAMLError:
            raise ValueError('Invalid Unity Force Text document') from None
        if not isinstance(obj, dict) or len(obj) != 1:
            raise ValueError('Expected a Unity text object')
        kind, fields = next(iter(obj.items()))
        if not isinstance(fields, dict):
            raise ValueError('Expected Unity object fields')
        yield int(ref), kind, fields


def file_id(value):
    return int((value or {}).get('fileID', 0))


def reference_kind(ref, local_ids=(), external_guids=()):
    """Classify references before binding. Built-ins also require type checks."""
    if not file_id(ref):
        return 'null'
    guid = str(ref.get('guid', '')).lower()
    if not guid or guid == '0' * 32:
        return 'local' if file_id(ref) in local_ids else 'missing_local'
    return BUILTINS.get(guid, 'external' if guid in external_guids else 'missing_external')


def rgba(color):
    if 'rgba' in color:
        packed = int(color['rgba'])
        return [(packed >> shift & 255) / 255 for shift in (0, 8, 16, 24)]
    return [float(color.get(k, 1)) for k in 'rgba']


def _color_to_linear(rgb):
    """Preserve Unity linear HDR colors (> 1.0); decode standard sRGB LDR colors."""
    vals = [max(0.0, float(v)) if math.isfinite(float(v)) else 1.0 for v in rgb]
    if any(v > 1.0 + 1e-6 for v in vals):
        return vals
    return [srgb_to_linear(v) for v in vals]


def _saved_table(mat, key):
    props = mat.get('m_SavedProperties', {}) or {}
    rows = props.get(key) or []
    return dict(rows) if isinstance(rows, dict) else {k: v for row in rows if isinstance(row, dict) for k, v in row.items()}


def _merge_material_docs(chain):
    """Merge m_Parent ancestor chain (root -> child) into one effective material dict."""
    merged = {}
    ints, floats, colors, tex_envs = {}, {}, {}, {}
    shader = None
    for doc in chain:
        if not isinstance(doc, dict):
            continue
        merged.update(doc)
        if file_id(doc.get('m_Shader')):
            shader = doc['m_Shader']
        ints.update(_saved_table(doc, 'm_Ints'))
        floats.update(_saved_table(doc, 'm_Floats'))
        colors.update(_saved_table(doc, 'm_Colors'))
        tex_envs.update(_saved_table(doc, 'm_TexEnvs'))
    if shader is not None:
        merged['m_Shader'] = shader
    merged['m_SavedProperties'] = {
        'm_Ints': ints,
        'm_Floats': floats,
        'm_Colors': colors,
        'm_TexEnvs': tex_envs,
    }
    return merged


def _select_tint(colors):
    chosen = None
    for key in _TINT_COLOR_KEYS:
        if key in colors and isinstance(colors[key], dict):
            chosen = rgba(colors[key])
            break
    if chosen is None:
        chosen = [1.0, 1.0, 1.0, 1.0]
    # If an explicit _EmissionColor carries HDR energy while base tint is neutral or near-black, fold it.
    em = colors.get('_EmissionColor')
    if isinstance(em, dict):
        em_rgba = rgba(em)
        em_peak = max(em_rgba[:3])
        base_peak = max(chosen[:3])
        if em_peak > 1e-4 and (base_peak < 0.05 or (em_peak > 1.0 + 1e-4 and all(abs(c - 1.0) < 0.05 for c in chosen[:3]))):
            chosen = [em_rgba[0], em_rgba[1], em_rgba[2], chosen[3]]
    return chosen


def _material(mat):
    nums = {**_saved_table(mat, 'm_Ints'), **_saved_table(mat, 'm_Floats')}
    colors = _saved_table(mat, 'm_Colors')
    tint = _select_tint(colors)
    modes = ('alpha', 'premultiplied', 'add', 'multiply')
    blend = BLENDS.get((nums.get('_SrcBlend'), nums.get('_DstBlend')))
    mode = int(nums.get('_Blend', -1))
    if '_SrcBlend' not in nums and '_DstBlend' not in nums and 0 <= mode < len(modes):
        blend = modes[mode]
    maps = {k: v for k, v in _saved_table(mat, 'm_TexEnvs').items() if isinstance(v, dict) and file_id(v.get('m_Texture'))}
    alpha = max(0.0, min(1.0, float(tint[3])))
    for op_key in ('_Opacity', '_Alpha'):
        if op_key in nums:
            try:
                op_val = float(nums[op_key])
            except (TypeError, ValueError):
                continue
            if math.isfinite(op_val) and 0.0 <= op_val < 1.0:
                alpha *= op_val
                break
    summary = dict(blend=blend or 'alpha', known_blend=bool(blend), depth_write=bool(nums.get('_ZWrite', 0)),
                   color_linear=_color_to_linear(tint[:3]), alpha=alpha, textures=list(maps))
    return summary, nums, colors, maps


def parse_material(path: Path) -> dict:
    for _, kind, data in documents(read_limited(path)):
        if kind == 'Material':
            return _material(data)[0]
    raise ValueError('Expected a Material document')


def _texture_info(path):
    data = read_limited(path, MAX_TEXTURE_BYTES)
    formats = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.tga': 'TGA'}
    fmt = formats.get(path.suffix.lower())
    if not fmt:
        raise ValueError('Unknown image container')
    has_useful_alpha = False
    with Image.open(BytesIO(data), formats=[fmt]) as image:
        if (max(image.size) > 8192 or image.width * image.height > 4096**2
                or getattr(image, 'n_frames', 1) != 1):
            raise ValueError('Unsupported image dimensions or animation')
        if fmt == 'PNG':
            image.verify()
        else:
            image.load()
            if fmt == 'TGA':
                rgba_img = image.convert('RGBA')
                has_useful_alpha = rgba_img.getchannel('A').getextrema()[0] < 255
                output = BytesIO()
                rgba_img.save(output, format='PNG')
                if output.tell() > MAX_TEXTURE_BYTES:
                    raise ValueError('Encoded texture size limit exceeded')
                return output.getvalue(), 'png', has_useful_alpha
    if fmt == 'PNG':
        with Image.open(BytesIO(data), formats=[fmt]) as image:
            image.load()
            if 'A' in image.getbands():
                has_useful_alpha = image.getchannel('A').getextrema()[0] < 255
            elif image.mode == 'P' and 'transparency' in image.info:
                has_useful_alpha = image.convert('RGBA').getchannel('A').getextrema()[0] < 255
    return data, 'jpg' if fmt == 'JPEG' else 'png', has_useful_alpha


def _texture(path):
    data, ext, _ = _texture_info(path)
    return data, ext


def _particle_shader(path):
    """Recognize a narrow single-pass unlit texture-times-color shader without executing HLSL."""
    try:
        source = _text(path)
    except (OSError, UnicodeError):
        return False
    text = re.sub(r'/\*.*?\*/|//[^\n]*', '', source, flags=re.S)
    compact = re.sub(r'\s+', '', text)
    return (compact.count('Pass{') == 1 and compact.count('SAMPLE_TEXTURE2D(') == 1
            and 'Blend[_SrcBlend][_DstBlend]' in compact and 'ZWrite[_ZWrite]' in compact
            and re.search(r'\w+\.color=\w+\.color\*_BaseColor;', compact)
            and re.search(r'returnSAMPLE_TEXTURE2D\(_BaseMap,sampler_BaseMap,\w+\.uv\)\*\w+\.color;', compact)
            and not any(k in compact for k in ('UsePass', 'GrabPass', 'discard', 'clip(')))


class Assets:
    """Resolve PPtrs by GUID under one inspected root. Never use serialized file paths."""

    def __init__(self, root, destination, *, urp_root=None):
        self.root = safe_path(root)
        self._stored_bytes = 0
        self.urp_guids = set()
        if urp_root is not None:
            # Package shaders live outside Assets. Only inspect a user-selected local
            # package, never search the host's caches or evaluate shader code.
            from .parser_emitter import PACKAGE, is_urp14
            package = safe_path(urp_root)
            manifest = load_json(read_limited(package / 'package.json', MAX_JSON_BYTES))
            if manifest.get('name') != PACKAGE or not is_urp14(manifest.get('version')):
                raise ValueError('Expected a local Universal Render Pipeline 14 package directory')
            for rel, label in (('Shaders/Particles/ParticlesUnlit.shader', 'Particles/Unlit'),
                               ('Shaders/Unlit.shader', 'Unlit')):
                shader = safe_path(package / rel)
                metadata = safe_path(shader.with_name(shader.name + '.meta'))
                if shader.is_file() and metadata.is_file():
                    ids = GUID.findall(_text(metadata))
                    code = _text(shader)
                    if (len(ids) == 1 and re.search(r'\bShader\s+"Universal Render Pipeline/' + label + '"', code)):
                        self.urp_guids.add(ids[0].lower())
            if not self.urp_guids:
                raise ValueError('No supported URP unlit shader and metadata pair')
        self.destination = safe_path(destination) if destination is not None else None
        self.resources = {}
        self.index = None
        self.ambiguous = {}
        self._owners = {}

    def _index(self):
        owners = {}
        malformed = set()
        entries = total = 0
        pending = [self.root]
        while pending:
            directory = safe_path(pending.pop())
            with os.scandir(directory) as children:
                for child in children:
                    entries += 1
                    if entries > MAX_INDEX_ENTRIES:
                        raise ValueError('Asset index entry limit exceeded')
                    meta = Path(child.path)
                    info = _check_link(meta)
                    if info is None:
                        raise ValueError('Asset index changed during scan')
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(meta)
                        continue
                    if not child.name.lower().endswith('.meta'):
                        continue
                    data = read_limited(meta, min(MAX_META_BYTES, MAX_ASSET_BYTES - total))
                    total += len(data)
                    matches = GUID.findall(data.decode('utf-8-sig'))
                    if len(matches) > 64:
                        raise ValueError('Metadata GUID limit exceeded')
                    path = meta.with_suffix('')
                    for guid in set(match.lower() for match in matches):
                        owners.setdefault(guid, []).append(path)
                    if len(matches) > 1:
                        malformed.update(match.lower() for match in matches)

        self._owners = {guid: tuple(sorted(paths, key=lambda p: p.relative_to(self.root).as_posix()))
                        for guid, paths in owners.items()}
        self.ambiguous = {guid: paths for guid, paths in self._owners.items()
                          if guid in malformed or len(paths) > 1}
        self.index = {guid: paths[0] for guid, paths in self._owners.items()
                      if guid not in self.ambiguous}

    def _raise_ambiguous(self, guid):
        paths = self.ambiguous.get(guid) or self._owners.get(guid, ())
        relative = ', '.join(path.relative_to(self.root).as_posix() + '.meta' for path in paths)
        raise ValueError(f'Ambiguous asset GUID {guid} in {relative}')

    def resolve(self, ref):
        if reference_kind(ref) != 'missing_external':
            return None
        if self.index is None:
            self._index()
        guid = str(ref.get('guid', '')).lower()
        if guid in self.ambiguous:
            self._raise_ambiguous(guid)
        if guid in self.urp_guids:
            if guid in self._owners:
                self._raise_ambiguous(guid)
            return None
        path = self.index.get(guid)
        if path is not None:
            path = safe_path(path)
            if path.is_file():
                return path
        return None

    def _store(self, kind, data, ext, encoding):
        digest = sha256(data).hexdigest()
        key = 'asset_' + digest
        uri = f'assets/{digest}.{ext}'
        record = dict(id=key, kind=kind, uri=uri, sha256=digest, encoding=encoding)
        if key not in self.resources:
            self._stored_bytes += len(data)
            if self._stored_bytes > MAX_ASSET_BYTES:
                raise ValueError('Staged asset size limit exceeded')
        if self.resources.setdefault(key, record) != record:
            raise ValueError('Conflicting interpretations of one resource')
        if self.destination is not None:
            assets_dir = self.destination / 'assets'
            _check_link(self.destination)
            _check_link(assets_dir)
            path = safe_path(self.destination / uri)
            if not path.is_relative_to(self.destination):
                raise ValueError('Unsafe asset destination')
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with path.open('xb') as stream:
                    stream.write(data)
            except FileExistsError:
                if read_limited(path, MAX_TEXTURE_BYTES) != data:
                    raise ValueError('Content-addressed destination has conflicting bytes')
        return key

    def mesh(self, renderer, ref, loss, *, strict=False):
        if reference_kind(ref) in ('builtin_extra', 'builtin_default') and file_id(ref) in MESHES:
            renderer['builtin_mesh'] = MESHES[file_id(ref)]
            return
        path = self.resolve(ref)
        ext = path.suffix.lower() if path else ''
        if path and ext in ('.obj', '.glb', '.fbx'):
            try:
                from adapters.godot4.mesh_asset import load_mesh, encode_obj
                fbx_meta = None
                if ext == '.fbx':
                    meta_path = path.with_name(path.name + '.meta')
                    if meta_path.is_file():
                        fbx_meta = parse_fbx_meta(_text(meta_path))
                # Never pass a raw model (possibly with material paths, metadata or
                # unrelated images) through to the Godot import pipeline.
                geometry = encode_obj(load_mesh(path, fbx_meta=fbx_meta))
            except (ValueError, OSError):
                loss('Mesh decoder rejected the renderer asset', 'target_mesh')
                if not strict:
                    renderer['builtin_mesh'] = 'quad'
                return
            renderer['mesh'] = self._store('mesh', geometry, 'obj', 'data')
            if ext == '.fbx':
                loss('FBX static mesh normalized to metres using GlobalSettings and importer scale metadata')
            else:
                loss('Mesh uses source coordinates without Unity model importer overrides')
        else:
            loss('Unresolved or unsupported renderer mesh', 'target_mesh')
            if not strict:
                renderer['builtin_mesh'] = 'quad'

    def texture(self, profile, ref, loss, slot='texture'):
        path = self.resolve(ref)
        if not path or file_id(ref) != 2800000:
            loss('Unresolved main texture or unsupported subasset', 'external_resource')
            return None
        try:
            data, ext, has_useful_alpha = _texture_info(path)
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            loss('Main texture has an unsupported or corrupt image format', 'external_resource')
            return None
        meta_path = path.with_name(path.name + '.meta')
        meta = _text(meta_path) if meta_path.is_file() else ''
        linear = re.search(r'^\s*sRGBTexture:\s*0\s*$', meta, re.M)
        profile[slot] = self._store('texture', data, ext, 'linear' if linear else 'srgb')
        if re.search(r'^\s*(?:convertToNormalMap: 1|alphaUsage: [02]|textureShape: [2-9])\s*$', meta, re.M):
            loss('Texture importer requires channel or dimension conversion', 'external_resource')
        return has_useful_alpha

    def _load_one_material(self, ref, local):
        if reference_kind(ref, local) == 'local':
            return local[file_id(ref)], ('local', file_id(ref)), False
        if file_id(ref):
            # Let ambiguous GUID conflicts propagate loudly as hard errors.
            path = self.resolve(ref)
            if path and path.suffix.lower() == '.mat':
                try:
                    doc = next((d for fid, kind, d in documents(read_limited(path))
                                if kind == 'Material' and fid == file_id(ref)), None)
                except (ValueError, OSError):
                    return None, None, True
                if doc is not None:
                    return doc, (str(path), file_id(ref)), False
        return None, None, False

    def _load_material_chain(self, ref, local):
        """Load a material and resolve any m_Parent variant chain safely."""
        doc, key, unreadable = self._load_one_material(ref, local)
        if unreadable:
            return None, False, False, True
        if doc is None:
            return None, False, False, False
        chain = [doc]
        visited = {key}
        had_parent = False
        parent_missing = False
        current = doc
        for _ in range(_MAX_PARENT_DEPTH):
            parent_ref = current.get('m_Parent')
            if not file_id(parent_ref):
                break
            had_parent = True
            pdoc, pkey, punreadable = self._load_one_material(parent_ref, local)
            if punreadable or pdoc is None or pkey in visited:
                parent_missing = True
                break
            visited.add(pkey)
            chain.append(pdoc)
            current = pdoc
        chain.reverse()
        return _merge_material_docs(chain), had_parent, parent_missing, False

    def _analyze_shader_source(self, source):
        if not source:
            return None
        suffix = source.suffix.lower()
        try:
            raw = read_limited(source, MAX_YAML_BYTES).decode('utf-8-sig', errors='replace')
        except (OSError, ValueError):
            return None
        if suffix == '.shader':
            return analyze_shader_text(raw)
        if suffix == '.shadergraph':
            return analyze_shadergraph_text(raw)
        return None

    def material(self, slots, local, loss, *, strict=False, allow_trail_slot=False, slot_index=0):
        ref = slots[slot_index] if slots and len(slots) > slot_index else None
        mat, had_parent, parent_missing, unreadable = self._load_material_chain(ref, local)
        if unreadable:
            loss('Material is unreadable or not valid Force Text', 'external_resource')
            return _material({})[0], dict(pattern='unity', blend='alpha')
        if mat is None:
            loss('Unresolved material or built-in material without saved properties', 'external_resource')
            return _material({})[0], dict(pattern='unity', blend='alpha')
        if slot_index == 0 and not allow_trail_slot and any(file_id(slot) for slot in slots[1:]):
            loss('Multiple material slots require separate draw passes', 'external_resource')
        if had_parent:
            if strict or parent_missing:
                loss('Inherited material properties require variant resolution', 'external_resource')
            else:
                loss('Resolved inherited material variant properties statically from m_Parent chain')

        summary, nums, colors, maps = _material(mat)
        shader = mat.get('m_Shader')
        source = self.resolve(shader) if shader else None
        explicit_uberfx = bool(source and source.suffix.lower() == '.shadergraph'
                               and source.stem.casefold() == 'uberfxsg')
        shader_info = self._analyze_shader_source(source) if source and not explicit_uberfx else None

        # Merge static shader property defaults without overwriting explicit .mat overrides.
        if shader_info and shader_info.get('default_floats'):
            for k, v in shader_info['default_floats'].items():
                nums.setdefault(k, v)

        # Resolve Blend / SrcAlpha / ZWrite / Cull statically when .mat omits them.
        inferred_src_alpha = None
        if not summary['known_blend'] and shader_info and shader_info.get('blend'):
            summary['blend'] = shader_info['blend']
            summary['known_blend'] = True
            inferred_src_alpha = shader_info.get('src_alpha')
            loss('Blend mode inferred statically from source shader')
        if '_ZWrite' not in nums and shader_info and shader_info.get('zwrite') is not None:
            summary['depth_write'] = bool(shader_info['zwrite'])

        cull_mode = None
        for cull_key in ('_Cull', '_CullMode', '_RenderFace'):
            if cull_key in nums:
                cull_mode = cull_from_numeric(nums[cull_key])
                if cull_mode:
                    break
        if cull_mode is None and shader_info:
            cull_mode = shader_info.get('cull')

        slot_envs = texture_slots_from_saved_properties(maps)
        main_env = slot_envs.get('texture')

        # Detect distortion/refraction materials (GrabPass / SceneColor / pure bump refraction).
        refract_raw = next((float(nums[k]) for k in _REFRACT_FLOAT_KEYS if k in nums and math.isfinite(float(nums[k]))), None)
        has_grab = bool(shader_info and shader_info.get('has_grab_pass'))
        is_refraction = bool(
            has_grab
            or (not explicit_uberfx and refract_raw is not None and refract_raw > 1e-4
                and 'flow' in slot_envs and main_env is None)
        )

        # Detect Fresnel/Rim properties.
        source_properties = {**nums, **colors}
        mapped_props = map_uberfx_properties(source_properties)
        has_fresnel_prop = (
            mapped_props.get('fresnel_power', 0.0) > 1e-4
            or any(k in nums and float(nums[k]) > 1e-4 for k in _FRESNEL_FLOAT_KEYS)
        )
        has_fresnel = has_fresnel_prop or bool(shader_info and shader_info.get('has_fresnel'))

        # Auto-select uberfxsg whenever a non-refraction material uses multi-slot textures or multi-slot features.
        has_multi_slot_textures = any(slot in slot_envs for slot in ('detail_noise', 'alpha_override', 'flow'))
        has_multi_slot_params = any(
            k in mapped_props for k in (
                'detail_scroll_speed', 'alpha_override_scroll_speed', 'dissolve_fade_range',
                'dissolve_softness', 'distortion_strength', 'billboard_radial_feather',
            )
        )
        use_uberfx = (
            not is_refraction
            and (explicit_uberfx or (not strict and (has_multi_slot_textures or has_multi_slot_params)))
        )

        profile = dict(pattern='uberfxsg' if use_uberfx else 'unity', blend=summary['blend'])
        if explicit_uberfx:
            profile['shader_name'] = 'UberFXSG'
        elif use_uberfx:
            profile['shader_name'] = 'UberFXSG'
        if cull_mode in ('back', 'front'):
            profile['cull'] = cull_mode

        if not summary['known_blend']:
            loss('Unresolved blend factors require the source shader', 'external_resource')
        if reference_kind(shader) in ('builtin_extra', 'builtin_default') and 10000 <= file_id(shader) < 11000:
            loss('Built-in shader reduced to saved unlit particle properties')
        elif (file_id(shader) == 4800000 and str(shader.get('guid', '')).lower() in self.urp_guids):
            loss('URP unlit package shader approximated by saved properties and vertex tint')
        elif explicit_uberfx:
            pass
        elif source and source.suffix.lower() == '.shadergraph':
            loss('ShaderGraph requires graph translation', 'external_resource')
        elif source and source.suffix.lower() == '.shader' and file_id(shader) == 4800000 and _particle_shader(source):
            loss('Unlit shader mapped by main texture, vertex tint and blend properties only')
        else:
            loss('Unresolved or custom shader requires translation', 'external_resource')

        if summary['blend'] == 'add':
            if '_SrcBlend' in nums:
                profile['src_alpha'] = nums['_SrcBlend'] == 5
            elif inferred_src_alpha is not None:
                profile['src_alpha'] = bool(inferred_src_alpha)
            else:
                profile['src_alpha'] = True
        if '_TexturePremultiplied' in nums:
            profile['texture_premultiplied'] = bool(nums['_TexturePremultiplied'])

        main_has_alpha = None
        if main_env:
            main_has_alpha = self.texture(profile, main_env['m_Texture'], loss, 'texture')
            profile['uv_scale'] = [float(main_env.get('m_Scale', {}).get(k, 1)) for k in 'xy']
            profile['uv_offset'] = [float(main_env.get('m_Offset', {}).get(k, 0)) for k in 'xy']
        elif maps and not is_refraction:
            if not strict:
                # Pick first valid texture slot as main texture fallback in reliable mode.
                first_env = next(iter(maps.values()))
                main_has_alpha = self.texture(profile, first_env['m_Texture'], loss, 'texture')
                profile['uv_scale'] = [float(first_env.get('m_Scale', {}).get(k, 1)) for k in 'xy']
                profile['uv_offset'] = [float(first_env.get('m_Offset', {}).get(k, 0)) for k in 'xy']
                loss('Unrecognized texture slot name mapped to main texture fallback', 'external_resource')
            else:
                loss('No recognized main texture slot', 'external_resource')

        # Stage secondary texture slots for uberfxsg and refraction materials.
        if use_uberfx or is_refraction:
            for slot in ('detail_noise', 'alpha_override', 'flow'):
                env = slot_envs.get(slot)
                if env:
                    self.texture(profile, env['m_Texture'], loss, slot)
            if any(name.casefold() not in _ALL_TEXTURE_ALIASES_FOLDED for name in maps):
                loss('Additional shader texture inputs require translation', 'external_resource')
            # Guard against uberfxsg without a main texture (e.g. noise-only custom material).
            if use_uberfx and 'texture' not in profile:
                for fallback_slot in ('detail_noise', 'alpha_override', 'flow'):
                    if fallback_slot in profile:
                        profile['texture'] = profile[fallback_slot]
                        break
                if 'texture' not in profile:
                    use_uberfx = False
                    profile['pattern'] = 'unity'
                    profile.pop('shader_name', None)
        else:
            if main_env:
                if any(row['m_Texture'] != main_env['m_Texture'] or name not in ('_BaseMap', '_MainTex', '_BaseTex')
                       for name, row in maps.items()):
                    loss('Additional shader texture inputs require translation', 'external_resource')

        # Extract emission/brightness multiplier and legacy 2.0 * _TintColor scaling.
        intensity = mapped_props.get('intensity')
        if intensity is None:
            for key in _INTENSITY_FLOAT_KEYS:
                if key in nums:
                    try:
                        val = float(nums[key])
                    except (TypeError, ValueError):
                        continue
                    if math.isfinite(val) and val > 0:
                        intensity = val
                        break
            if intensity is None and not has_fresnel and '_Power' in nums:
                try:
                    val = float(nums['_Power'])
                except (TypeError, ValueError):
                    val = None
                if val is not None and math.isfinite(val) and val > 0:
                    intensity = val
        tint_mult = float(shader_info['tint_multiplier']) if shader_info else 1.0
        effective_intensity = (float(intensity) if intensity is not None else 1.0) * tint_mult

        # Detect opaque RGB / no-alpha texture on transparent or additive materials.
        explicit_luma = any(k in nums for k in ('p_StraightWhiteAlpha', 'p_UseLumaAlpha', '_StraightWhiteAlpha', '_UseLumaAlpha'))
        uses_shader_luma = bool(shader_info and shader_info.get('uses_luma_alpha'))
        auto_luma_alpha = bool(
            not explicit_luma
            and main_has_alpha is False
            and (uses_shader_luma or summary['blend'] in ('add', 'alpha'))
            and not is_refraction
        )

        # Build normalized material parameters.
        if is_refraction:
            raw_strength = refract_raw if (refract_raw is not None and refract_raw > 0) else 0.06
            if raw_strength > 1.0:
                norm_strength = min(0.25, max(0.01, raw_strength / 400.0))
            elif raw_strength > 0.5:
                norm_strength = min(0.25, raw_strength * 0.25)
            else:
                norm_strength = min(0.25, max(0.005, raw_strength))
            if has_fresnel:
                refract_mode = 'glass'
            elif 'flow' in profile:
                refract_mode = 'flow'
            else:
                refract_mode = 'radial'
            profile['refraction'] = {
                'mode': refract_mode,
                'strength': round(norm_strength, 5),
                'chromatic_aberration': round(float(mapped_props.get('distortion_chromatic', 0.28)), 5),
                'rim_energy': 0.25 if has_fresnel else 0.12,
                'depth_reject': True,
            }
            if mapped_props:
                profile['parameters'] = {k: list(v) if isinstance(v, tuple) else v for k, v in mapped_props.items()}
            loss('Distortion/GrabPass material mapped to VFX-IR v1.1 screen-space refraction shader')
        elif use_uberfx:
            profile['parameters'] = {k: list(v) if isinstance(v, tuple) else v for k, v in mapped_props.items()}
            params = profile['parameters']
            if effective_intensity != 1.0:
                params['intensity'] = effective_intensity
            if has_fresnel:
                if 'fresnel_power' not in params or params['fresnel_power'] <= 1e-4:
                    params['fresnel_power'] = 3.0
                params.setdefault('fresnel_intensity', 1.5)
                params.setdefault('fresnel_invert', 0.0)
            if auto_luma_alpha:
                params['straight_white_alpha'] = 1.0
            profile['uv_scale'] = list(params.get('main_uv_tile', profile['uv_scale'] if 'uv_scale' in profile else (1, 1)))
            profile['uv_offset'] = list(params.get('main_uv_offset', profile['uv_offset'] if 'uv_offset' in profile else (0, 0)))
            scroll_speed = params.get('scroll_speed')
            if scroll_speed and tuple(scroll_speed) != (0.0, 0.0):
                profile['uv_scroll'] = list(scroll_speed)
            profile['dissolve'] = float(params.get('dissolve_amount', 0.0))
            profile['straight_white_alpha'] = bool(float(params.get('straight_white_alpha', 0.0)) > 0.5)
            for key in ('render_priority', '_RenderPriority', '_MaterialRenderPriority'):
                if key in nums:
                    profile['render_priority'] = int(round(float(nums[key])))
                    break
        else:
            extra_params = {}
            if effective_intensity != 1.0:
                extra_params['intensity'] = effective_intensity
            if has_fresnel:
                fp = float(mapped_props.get('fresnel_power', 0.0))
                extra_params['fresnel_power'] = fp if fp > 1e-4 else 3.0
                extra_params['fresnel_intensity'] = float(mapped_props.get('fresnel_intensity', 1.5))
                extra_params['fresnel_invert'] = float(mapped_props.get('fresnel_invert', 0.0))
            if extra_params:
                profile['parameters'] = extra_params
            if auto_luma_alpha or (explicit_luma and float(mapped_props.get('straight_white_alpha', 0.0)) > 0.5):
                profile['straight_white_alpha'] = True

        if '_UVScroll' in colors and 'uv_scroll' not in profile:
            scroll = colors['_UVScroll']
            profile['uv_scroll'] = [float(scroll.get(k, 0)) for k in ('xy' if 'x' in scroll else 'rg')]
        elif ('_ScrollX' in nums or '_ScrollY' in nums) and 'uv_scroll' not in profile:
            profile['uv_scroll'] = [float(nums.get('_Scroll' + k, 0)) for k in 'XY']
        elif 'scroll_speed' in mapped_props and 'uv_scroll' not in profile:
            ss = mapped_props['scroll_speed']
            if tuple(ss) != (0.0, 0.0):
                profile['uv_scroll'] = [float(ss[0]), float(ss[1])]
        if '_Dissolve' in nums and 'dissolve' not in profile:
            profile['dissolve'] = float(nums['_Dissolve'])
        elif 'dissolve_amount' in mapped_props and 'dissolve' not in profile and mapped_props['dissolve_amount'] > 0:
            profile['dissolve'] = float(mapped_props['dissolve_amount'])
        if any(nums.get(k) for k in ('_SoftParticlesEnabled', '_CameraFadingEnabled',
                                     '_AlphaClip', '_FlipbookBlending', '_ColorMode')):
            loss('Material requires additional shader features', 'unsupported_module')
        return summary, profile
