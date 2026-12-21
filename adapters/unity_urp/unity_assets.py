"""Force Text references and content-addressed resources for Shuriken imports."""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat

from PIL import Image
import yaml

from core.transforms import srgb_to_linear
from vfx_ir_bridge.uberfx import (
    map_uberfx_properties,
    texture_slots_from_saved_properties,
)

HEADER = re.compile(r'^--- !u!\d+ &(-?\d+)(?: stripped)?[ \t]*\r?$', re.M)
GUID = re.compile(r'^guid:[ \t]*[\'"]?([a-f0-9]{32})[\'"]?\s*$', re.M | re.I)
BUILTINS = {'0'*16 + 'e' + '0'*15: 'builtin_extra', '0'*16 + 'f' + '0'*15: 'builtin_default'}
MESHES = {10202: 'cube', 10206: 'cylinder', 10207: 'sphere', 10208: 'capsule', 10209: 'plane', 10210: 'quad'}
BLENDS = {(1, 1): 'add', (5, 1): 'add', (5, 10): 'alpha', (1, 10): 'premultiplied', (2, 0): 'multiply'}


MAX_YAML_BYTES = 32 << 20
MAX_META_BYTES = 4 << 20
MAX_JSON_BYTES = 16 << 20
MAX_TEXTURE_BYTES = 64 << 20
MAX_ASSET_BYTES = 1024 << 20
MAX_YAML_NODES = 500_000
MAX_YAML_DOCUMENTS = 16_384
MAX_INDEX_ENTRIES = 500_000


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


def _material(mat):
    props = mat.get('m_SavedProperties', {})

    def table(key):
        rows = props.get(key) or []
        return rows if isinstance(rows, dict) else {k: v for row in rows for k, v in row.items()}

    nums = {**table('m_Ints'), **table('m_Floats')}
    colors = table('m_Colors')
    tint = rgba(colors.get('_BaseColor', colors.get('_TintColor', colors.get('_Color', {}))))
    modes = ('alpha', 'premultiplied', 'add', 'multiply')
    blend = BLENDS.get((nums.get('_SrcBlend'), nums.get('_DstBlend')))
    mode = int(nums.get('_Blend', -1))
    if '_SrcBlend' not in nums and '_DstBlend' not in nums and 0 <= mode < len(modes):
        blend = modes[mode]
    maps = {k: v for k, v in table('m_TexEnvs').items() if v and file_id(v.get('m_Texture'))}
    summary = dict(blend=blend or 'alpha', known_blend=bool(blend), depth_write=bool(nums.get('_ZWrite', 0)),
                   color_linear=[srgb_to_linear(v) for v in tint[:3]], alpha=tint[3], textures=list(maps))
    return summary, nums, colors, maps


def parse_material(path: Path) -> dict:
    for _, kind, data in documents(read_limited(path)):
        if kind == 'Material':
            return _material(data)[0]
    raise ValueError('Expected a Material document')


def _texture(path):
    data = read_limited(path, MAX_TEXTURE_BYTES)
    formats = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.tga': 'TGA'}
    fmt = formats.get(path.suffix.lower())
    if not fmt:
        raise ValueError('Unknown image container')
    with Image.open(BytesIO(data), formats=[fmt]) as image:
        if (max(image.size) > 8192 or image.width * image.height > 4096**2
                or getattr(image, 'n_frames', 1) != 1):
            raise ValueError('Unsupported image dimensions or animation')
        if fmt == 'PNG':
            image.verify()
        else:
            image.load()
            if fmt == 'TGA':
                output = BytesIO()
                image.convert('RGBA').save(output, format='PNG')
                if output.tell() > MAX_TEXTURE_BYTES:
                    raise ValueError('Encoded texture size limit exceeded')
                return output.getvalue(), 'png'
    if fmt == 'PNG':
        with Image.open(BytesIO(data), formats=[fmt]) as image:
            image.load()
    return data, 'jpg' if fmt == 'JPEG' else 'png'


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

    def mesh(self, renderer, ref, loss):
        if reference_kind(ref) in ('builtin_extra', 'builtin_default') and file_id(ref) in MESHES:
            renderer['builtin_mesh'] = MESHES[file_id(ref)]
            return
        path = self.resolve(ref)
        if path and path.suffix.lower() in ('.obj', '.glb'):
            try:
                from adapters.godot4.mesh_asset import load_mesh, encode_obj
                # Never pass a raw model (possibly with material paths, metadata or
                # unrelated images) through to the Godot import pipeline.
                geometry = encode_obj(load_mesh(path))
            except (ValueError, OSError):
                loss('Mesh decoder rejected the renderer asset', 'target_mesh')
                return
            renderer['mesh'] = self._store('mesh', geometry, 'obj', 'data')
            loss('Mesh uses source coordinates without Unity model importer overrides')
        else:
            loss('Unresolved or unsupported renderer mesh', 'target_mesh')

    def texture(self, profile, ref, loss, slot='texture'):
        path = self.resolve(ref)
        if not path or file_id(ref) != 2800000:
            loss('Unresolved main texture or unsupported subasset', 'external_resource')
            return
        try:
            data, ext = _texture(path)
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            loss('Main texture has an unsupported or corrupt image format', 'external_resource')
            return
        meta = _text(path.with_name(path.name + '.meta'))
        linear = re.search(r'^\s*sRGBTexture:\s*0\s*$', meta, re.M)
        profile[slot] = self._store('texture', data, ext, 'linear' if linear else 'srgb')
        if re.search(r'^\s*(?:convertToNormalMap: 1|alphaUsage: [02]|textureShape: [2-9])\s*$', meta, re.M):
            loss('Texture importer requires channel or dimension conversion', 'external_resource')

    def material(self, slots, local, loss):
        ref = slots[0] if slots else None
        mat = None
        if reference_kind(ref, local) == 'local':
            mat = local[file_id(ref)]
        elif file_id(ref):
            path = self.resolve(ref)
            if path and path.suffix.lower() == '.mat':
                try:
                    mat = next((d for fid, kind, d in documents(read_limited(path))
                                if kind == 'Material' and fid == file_id(ref)), None)
                except (ValueError, OSError):
                    loss('Material is unreadable or not valid Force Text', 'external_resource')
                    return _material({})[0], dict(pattern='unity', blend='alpha')
        if mat is None:
            loss('Unresolved material or built-in material without saved properties', 'external_resource')
            return _material({})[0], dict(pattern='unity', blend='alpha')
        if any(file_id(slot) for slot in slots[1:]):
            loss('Multiple material slots require separate draw passes', 'external_resource')
        if file_id(mat.get('m_Parent')):
            loss('Inherited material properties require variant resolution', 'external_resource')
        summary, nums, colors, maps = _material(mat)
        shader = mat.get('m_Shader')
        source = self.resolve(shader) if shader else None
        uberfx = bool(source and source.suffix.lower() == '.shadergraph'
                     and source.stem.casefold() == 'uberfxsg')
        profile = dict(pattern='uberfxsg' if uberfx else 'unity', blend=summary['blend'])
        if uberfx:
            profile['shader_name'] = 'UberFXSG'
        if not summary['known_blend']:
            loss('Unresolved blend factors require the source shader', 'external_resource')
        if reference_kind(shader) in ('builtin_extra', 'builtin_default') and 10000 <= file_id(shader) < 11000:
            loss('Built-in shader reduced to saved unlit particle properties')
        elif (file_id(shader) == 4800000 and str(shader.get('guid', '')).lower() in self.urp_guids):
            loss('URP unlit package shader approximated by saved properties and vertex tint')
        elif uberfx:
            # UberFXSG is translated by the Bridge template below.  The source
            # graph is inspected only for its stable property names.
            pass
        elif source and source.suffix.lower() == '.shadergraph':
            loss('ShaderGraph requires graph translation', 'external_resource')
        elif source and source.suffix.lower() == '.shader' and file_id(shader) == 4800000 and _particle_shader(source):
            loss('Unlit shader mapped by main texture, vertex tint and blend properties only')
        else:
            loss('Unresolved or custom shader requires translation', 'external_resource')
        if summary['blend'] == 'add':
            profile['src_alpha'] = nums.get('_SrcBlend', 5) == 5
        if '_TexturePremultiplied' in nums:
            profile['texture_premultiplied'] = bool(nums['_TexturePremultiplied'])

        slot_envs = texture_slots_from_saved_properties(maps)
        main_env = slot_envs.get('texture')
        if main_env:
            self.texture(profile, main_env['m_Texture'], loss, 'texture')
            profile['uv_scale'] = [float(main_env.get('m_Scale', {}).get(k, 1)) for k in 'xy']
            profile['uv_offset'] = [float(main_env.get('m_Offset', {}).get(k, 0)) for k in 'xy']
        elif maps:
            loss('No recognized main texture slot', 'external_resource')

        if uberfx:
            for slot in ('detail_noise', 'alpha_override', 'flow'):
                env = slot_envs.get(slot)
                if env:
                    self.texture(profile, env['m_Texture'], loss, slot)
            allowed = {alias.casefold() for aliases in (
                ('_MainTex', '_BaseMap', '_BaseColorMap', '_BaseTex'),
                ('_DetailNoise', '_Noise', '_DissolveNoise', '_TextureNoise'),
                ('_AlphaOverride', '_Mask', '_AlphaTexture'),
                ('_Flow', '_DistortionTexture'),
            ) for alias in aliases}
            if any(name.casefold() not in allowed for name in maps):
                loss('Additional shader texture inputs require translation', 'external_resource')
            source_properties = {**nums, **colors}
            mapped = map_uberfx_properties(source_properties)
            profile['parameters'] = {k: list(v) if isinstance(v, tuple) else v for k, v in mapped.items()}
            params = profile['parameters']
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
            # Preserve the narrow legacy importer behavior for ordinary shaders.
            if main_env:
                if any(row['m_Texture'] != main_env['m_Texture'] or name not in ('_BaseMap', '_MainTex', '_BaseTex')
                       for name, row in maps.items()):
                    loss('Additional shader texture inputs require translation', 'external_resource')

        if '_UVScroll' in colors:
            scroll = colors['_UVScroll']
            profile['uv_scroll'] = [float(scroll.get(k, 0)) for k in ('xy' if 'x' in scroll else 'rg')]
        elif '_ScrollX' in nums or '_ScrollY' in nums:
            profile['uv_scroll'] = [float(nums.get('_Scroll' + k, 0)) for k in 'XY']
        if '_Dissolve' in nums and 'dissolve' not in profile:
            profile['dissolve'] = float(nums['_Dissolve'])
        if any(nums.get(k) for k in ('_SoftParticlesEnabled', '_CameraFadingEnabled',
                                     '_AlphaClip', '_FlipbookBlending', '_ColorMode')):
            loss('Material requires additional shader features', 'unsupported_module')
        return summary, profile
