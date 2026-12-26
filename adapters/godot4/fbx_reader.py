"""Pure-Python static FBX 7.x Binary and ASCII geometry reader.

Reads static mesh geometry (Vertices, PolygonVertexIndex, LayerElementUV,
LayerElementNormal), Model TRS hierarchies, and GlobalSettings UnitScaleFactor
with strict size/node/depth bounds and zero external binary dependencies.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
import struct
from typing import Any
import zlib

import numpy as np

_BINARY_MAGIC = b'Kaydara FBX Binary  \x00\x1a\x00'
_MAX_FBX_DEPTH = 64
_MAX_FBX_NODES = 200_000
_MAX_DECOMPRESSED_BYTES = 32 << 20
_MAX_VERTICES = 200_000
_MAX_CORNERS = 150_000


@dataclass
class _Node:
    name: str
    props: list[Any]
    children: list[_Node]

    def child(self, name: str) -> _Node | None:
        for item in self.children:
            if item.name == name:
                return item
        return None

    def iter_children(self, name: str):
        for item in self.children:
            if item.name == name:
                yield item


def _require(condition: Any, message: str, error_cls: type[Exception]) -> None:
    if not condition:
        raise error_cls(message)


def _decompress_bounded(data: bytes, expected_bytes: int, error_cls: type[Exception]) -> bytes:
    _require(0 <= expected_bytes <= _MAX_DECOMPRESSED_BYTES, 'FBX array size limit exceeded', error_cls)
    decompressor = zlib.decompressobj()
    try:
        out = decompressor.decompress(data, expected_bytes + 1)
        out += decompressor.flush()
    except zlib.error as exc:
        raise error_cls('Corrupt compressed FBX array') from exc
    _require(len(out) == expected_bytes, 'FBX decompressed array size mismatch', error_cls)
    return out


def _read_binary_property(raw: memoryview, pos: int, error_cls: type[Exception]) -> tuple[Any, int]:
    _require(pos < len(raw), 'Truncated FBX property', error_cls)
    code = chr(raw[pos])
    pos += 1
    if code == 'Y':
        _require(pos + 2 <= len(raw), 'Truncated FBX int16', error_cls)
        return struct.unpack_from('<h', raw, pos)[0], pos + 2
    if code == 'C':
        _require(pos + 1 <= len(raw), 'Truncated FBX bool', error_cls)
        return bool(raw[pos]), pos + 1
    if code == 'I':
        _require(pos + 4 <= len(raw), 'Truncated FBX int32', error_cls)
        return struct.unpack_from('<i', raw, pos)[0], pos + 4
    if code == 'F':
        _require(pos + 4 <= len(raw), 'Truncated FBX float32', error_cls)
        return struct.unpack_from('<f', raw, pos)[0], pos + 4
    if code == 'D':
        _require(pos + 8 <= len(raw), 'Truncated FBX float64', error_cls)
        return struct.unpack_from('<d', raw, pos)[0], pos + 8
    if code == 'L':
        _require(pos + 8 <= len(raw), 'Truncated FBX int64', error_cls)
        return struct.unpack_from('<q', raw, pos)[0], pos + 8
    if code in ('S', 'R'):
        _require(pos + 4 <= len(raw), 'Truncated FBX string/raw length', error_cls)
        length = struct.unpack_from('<I', raw, pos)[0]
        pos += 4
        _require(pos + length <= len(raw), 'Truncated FBX string/raw payload', error_cls)
        payload = bytes(raw[pos:pos + length])
        pos += length
        if code == 'S':
            return payload.decode('utf-8', errors='replace'), pos
        return payload, pos
    array_dtypes = {
        'f': np.dtype('<f4'),
        'd': np.dtype('<f8'),
        'l': np.dtype('<i8'),
        'i': np.dtype('<i4'),
        'b': np.dtype('u1'),
    }
    dtype = array_dtypes.get(code)
    _require(dtype is not None, f'Unsupported FBX property type {code!r}', error_cls)
    _require(pos + 12 <= len(raw), 'Truncated FBX array header', error_cls)
    arr_len, encoding, comp_len = struct.unpack_from('<III', raw, pos)
    pos += 12
    byte_len = arr_len * dtype.itemsize
    _require(byte_len <= _MAX_DECOMPRESSED_BYTES, 'FBX array exceeds byte limit', error_cls)
    if encoding == 0:
        _require(pos + byte_len <= len(raw), 'Truncated uncompressed FBX array', error_cls)
        buf = raw[pos:pos + byte_len]
        pos += byte_len
        return np.frombuffer(buf, dtype=dtype).copy(), pos
    if encoding == 1:
        _require(pos + comp_len <= len(raw), 'Truncated compressed FBX array', error_cls)
        buf = _decompress_bounded(bytes(raw[pos:pos + comp_len]), byte_len, error_cls)
        pos += comp_len
        return np.frombuffer(buf, dtype=dtype).copy(), pos
    raise error_cls(f'Unsupported FBX array encoding {encoding}')


def _parse_binary_fbx(data: bytes, error_cls: type[Exception]) -> list[_Node]:
    _require(len(data) >= 27 and data[:23] == _BINARY_MAGIC, 'Invalid binary FBX header', error_cls)
    version = struct.unpack_from('<I', data, 23)[0]
    _require(6000 <= version <= 9000, f'Unsupported FBX binary version {version}', error_cls)
    wide = version >= 7500
    hdr_fmt = '<QQQB' if wide else '<IIIB'
    hdr_size = 25 if wide else 13
    sentinel_size = hdr_size
    view = memoryview(data)
    node_budget = [_MAX_FBX_NODES]

    def read_node(pos: int, depth: int) -> tuple[_Node | None, int]:
        _require(depth <= _MAX_FBX_DEPTH, 'FBX nesting depth limit exceeded', error_cls)
        _require(pos + hdr_size <= len(view), 'Truncated FBX node header', error_cls)
        end_offset, num_props, prop_list_len, name_len = struct.unpack_from(hdr_fmt, view, pos)
        pos += hdr_size
        if end_offset == 0 and num_props == 0 and prop_list_len == 0 and name_len == 0:
            return None, pos
        node_budget[0] -= 1
        _require(node_budget[0] >= 0, 'FBX node count limit exceeded', error_cls)
        _require(pos + name_len <= len(view) and end_offset <= len(view) and end_offset >= pos + name_len,
                 'Invalid FBX node bounds', error_cls)
        name = bytes(view[pos:pos + name_len]).decode('utf-8', errors='replace')
        pos += name_len
        props_end = pos + prop_list_len
        _require(props_end <= end_offset, 'Invalid FBX property list bounds', error_cls)
        props: list[Any] = []
        for _ in range(num_props):
            val, pos = _read_binary_property(view, pos, error_cls)
            props.append(val)
        _require(pos == props_end, 'FBX property list length mismatch', error_cls)
        children: list[_Node] = []
        if pos < end_offset:
            while pos < end_offset - sentinel_size:
                child, pos = read_node(pos, depth + 1)
                if child is None:
                    break
                children.append(child)
            # Consume trailing null sentinel if present.
            if pos + sentinel_size == end_offset:
                pos += sentinel_size
        _require(pos == end_offset, 'FBX node end offset mismatch', error_cls)
        return _Node(name, props, children), pos

    roots: list[_Node] = []
    pos = 27
    while pos + hdr_size <= len(view):
        node, pos = read_node(pos, 0)
        if node is None:
            break
        roots.append(node)
    return roots


_ASCII_TOKEN_RE = re.compile(
    r'\s*(?:'
    r'(;[^\r\n]*)'                        # 1: comment
    r'|("[^"]*")'                         # 2: string
    r'|([{}:\*,])'                        # 3: punctuation
    r'|([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)'  # 4: number
    r'|([A-Za-z_][A-Za-z0-9_.\-]*)'       # 5: identifier
    r')'
)


def _parse_ascii_fbx(data: bytes, error_cls: type[Exception]) -> list[_Node]:
    text = data.decode('utf-8-sig', errors='replace')
    tokens: list[tuple[str, str]] = []
    pos = 0
    length = len(text)
    while pos < length:
        match = _ASCII_TOKEN_RE.match(text, pos)
        if not match or match.end() == pos:
            if text[pos].isspace():
                pos += 1
                continue
            raise error_cls('Unexpected token in ASCII FBX')
        pos = match.end()
        if match.group(1) is not None:
            continue
        if match.group(2) is not None:
            tokens.append(('STR', match.group(2)[1:-1]))
        elif match.group(3) is not None:
            tokens.append(('PUNC', match.group(3)))
        elif match.group(4) is not None:
            tokens.append(('NUM', match.group(4)))
        elif match.group(5) is not None:
            tokens.append(('ID', match.group(5)))

    idx = 0
    total = len(tokens)
    node_budget = [_MAX_FBX_NODES]

    def parse_value() -> Any:
        nonlocal idx
        kind, val = tokens[idx]
        idx += 1
        if kind == 'STR':
            return val
        if kind == 'NUM':
            if '.' in val or 'e' in val or 'E' in val:
                return float(val)
            return int(val)
        return val

    def parse_block(depth: int) -> list[_Node]:
        nonlocal idx
        _require(depth <= _MAX_FBX_DEPTH, 'ASCII FBX nesting depth limit exceeded', error_cls)
        nodes: list[_Node] = []
        while idx < total:
            kind, val = tokens[idx]
            if kind == 'PUNC' and val == '}':
                idx += 1
                break
            _require(kind == 'ID', 'Expected ASCII FBX node name', error_cls)
            name = val
            idx += 1
            _require(idx < total and tokens[idx] == ('PUNC', ':'), 'Expected colon after FBX node name', error_cls)
            idx += 1
            node_budget[0] -= 1
            _require(node_budget[0] >= 0, 'FBX node count limit exceeded', error_cls)
            props: list[Any] = []
            children: list[_Node] = []
            # Check for *N { a: ... } compact array syntax
            if idx < total and tokens[idx] == ('PUNC', '*'):
                idx += 1
                _require(idx < total and tokens[idx][0] == 'NUM', 'Expected FBX array length', error_cls)
                expected_len = int(tokens[idx][1])
                idx += 1
                _require(idx < total and tokens[idx] == ('PUNC', '{'), 'Expected FBX array block', error_cls)
                idx += 1
                arr_vals: list[float] = []
                if idx < total and tokens[idx] == ('ID', 'a'):
                    idx += 1
                    _require(idx < total and tokens[idx] == ('PUNC', ':'), 'Expected a: in FBX array', error_cls)
                    idx += 1
                    while idx < total and tokens[idx] != ('PUNC', '}'):
                        if tokens[idx] == ('PUNC', ','):
                            idx += 1
                            continue
                        arr_vals.append(parse_value())
                _require(idx < total and tokens[idx] == ('PUNC', '}'), 'Unterminated FBX array block', error_cls)
                idx += 1
                if all(isinstance(v, int) for v in arr_vals):
                    props.append(np.asarray(arr_vals, dtype=np.int64))
                else:
                    props.append(np.asarray(arr_vals, dtype=np.float64))
                _require(len(arr_vals) == expected_len or expected_len == 0, 'ASCII FBX array length mismatch', error_cls)
                nodes.append(_Node(name, props, children))
                continue

            while idx < total:
                tk_kind, tk_val = tokens[idx]
                if tk_kind == 'PUNC' and tk_val == '{':
                    idx += 1
                    children = parse_block(depth + 1)
                    break
                if tk_kind == 'PUNC' and tk_val == '}':
                    break
                if tk_kind == 'ID' and idx + 1 < total and tokens[idx + 1] == ('PUNC', ':'):
                    break
                if tk_kind == 'PUNC' and tk_val == ',':
                    idx += 1
                    continue
                props.append(parse_value())
            nodes.append(_Node(name, props, children))
        return nodes

    return parse_block(0)


def _properties70(node: _Node) -> dict[str, list[Any]]:
    table: dict[str, list[Any]] = {}
    p70 = node.child('Properties70') or node.child('Properties60')
    if not p70:
        return table
    for prop in p70.children:
        if prop.name in ('P', 'Property') and len(prop.props) >= 5:
            key = str(prop.props[0])
            table[key] = prop.props[4:]
    return table


def _euler_xyz_matrix(deg: tuple[float, float, float]) -> np.ndarray:
    rx, ry, rz = (math.radians(float(a)) for a in deg)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    mx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]], dtype=float)
    my = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]], dtype=float)
    mz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]], dtype=float)
    return mz @ my @ mx


def _trs_matrix(trans=(0.0, 0.0, 0.0), rot=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0), pre_rot=(0.0, 0.0, 0.0)) -> np.ndarray:
    mat = np.eye(4, dtype=float)
    rot_mat = _euler_xyz_matrix(pre_rot) @ _euler_xyz_matrix(rot)
    mat[:3, :3] = rot_mat @ np.diag([float(s) for s in scale])
    mat[:3, 3] = [float(t) for t in trans]
    return mat


def _prop_vec3(table: dict[str, list[Any]], key: str, default: tuple[float, float, float]) -> tuple[float, float, float]:
    vals = table.get(key)
    if not vals or len(vals) < 3:
        return default
    try:
        out = (float(vals[0]), float(vals[1]), float(vals[2]))
    except (TypeError, ValueError):
        return default
    return out if all(math.isfinite(v) for v in out) else default


def _prop_float(table: dict[str, list[Any]], key: str, default: float) -> float:
    vals = table.get(key)
    if not vals:
        return default
    try:
        out = float(vals[0])
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _as_numeric_array(node: _Node | None, dtype) -> np.ndarray | None:
    if node is None or not node.props:
        return None
    if len(node.props) == 1 and isinstance(node.props[0], np.ndarray):
        return node.props[0].astype(dtype, copy=False)
    return np.asarray(node.props, dtype=dtype)


def _decode_layer_element(
    layer_node: _Node | None,
    data_key: str,
    index_key: str,
    width: int,
    vertex_indices: np.ndarray,
    polygon_ids: np.ndarray,
    error_cls: type[Exception],
) -> np.ndarray | None:
    if layer_node is None:
        return None
    raw_data = _as_numeric_array(layer_node.child(data_key), np.float64)
    if raw_data is None or raw_data.size == 0:
        return None
    _require(raw_data.size % width == 0, f'Invalid FBX {data_key} width', error_cls)
    values = raw_data.reshape(-1, width)
    mapping_node = layer_node.child('MappingInformationType')
    ref_node = layer_node.child('ReferenceInformationType')
    mapping = str(mapping_node.props[0]) if mapping_node and mapping_node.props else 'ByPolygonVertex'
    reference = str(ref_node.props[0]) if ref_node and ref_node.props else 'Direct'
    if mapping == 'ByPolygonVertex':
        selectors = np.arange(len(vertex_indices), dtype=np.int64)
    elif mapping in ('ByVertice', 'ByVertex', 'ByControlPoint'):
        selectors = vertex_indices
    elif mapping == 'ByPolygon':
        selectors = polygon_ids
    elif mapping == 'AllSame':
        selectors = np.zeros(len(vertex_indices), dtype=np.int64)
    else:
        return None

    if reference in ('IndexToDirect', 'Index'):
        idx_arr = _as_numeric_array(layer_node.child(index_key), np.int64)
        if idx_arr is None or idx_arr.size == 0:
            return None
        if int(selectors.max(initial=0)) >= len(idx_arr):
            return None
        direct_indices = idx_arr[selectors]
        # Negative sentinel indices can appear for unmapped UVs; clamp safely to 0.
        direct_indices = np.where((direct_indices >= 0) & (direct_indices < len(values)), direct_indices, 0)
        return values[direct_indices]
    if reference == 'Direct':
        if int(selectors.max(initial=0)) >= len(values):
            return None
        return values[selectors]
    return None


def _triangulate_polygon(corner_ids: list[int], positions: np.ndarray) -> list[tuple[int, int, int]]:
    count = len(corner_ids)
    if count < 3:
        return []
    if count == 3:
        return [(corner_ids[0], corner_ids[1], corner_ids[2])]
    if count == 4:
        return [
            (corner_ids[0], corner_ids[1], corner_ids[2]),
            (corner_ids[0], corner_ids[2], corner_ids[3]),
        ]
    # Project onto Newell polygon plane for robust concave ngon ear-clipping.
    pts = positions[corner_ids]
    nxt = np.roll(pts, -1, axis=0)
    normal = np.array([
        np.sum((pts[:, 1] - nxt[:, 1]) * (pts[:, 2] + nxt[:, 2])),
        np.sum((pts[:, 2] - nxt[:, 2]) * (pts[:, 0] + nxt[:, 0])),
        np.sum((pts[:, 0] - nxt[:, 0]) * (pts[:, 1] + nxt[:, 1])),
    ], dtype=float)
    nlen = float(np.linalg.norm(normal))
    if nlen <= 1e-12:
        return [(corner_ids[0], a, b) for a, b in zip(corner_ids[1:], corner_ids[2:])]
    normal /= nlen
    ref = np.array([1.0, 0.0, 0.0]) if abs(normal[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u_axis = np.cross(normal, ref)
    u_axis /= np.linalg.norm(u_axis)
    v_axis = np.cross(normal, u_axis)
    pts2d = np.column_stack((pts @ u_axis, pts @ v_axis))

    remaining = list(range(count))
    tris: list[tuple[int, int, int]] = []
    guard = count * count
    while len(remaining) > 3 and guard > 0:
        guard -= 1
        ear_found = False
        m = len(remaining)
        for i in range(m):
            ia, ib, ic = remaining[(i - 1) % m], remaining[i], remaining[(i + 1) % m]
            a, b, c = pts2d[ia], pts2d[ib], pts2d[ic]
            area2 = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if area2 <= 1e-12:
                continue
            contains = False
            for j in remaining:
                if j in (ia, ib, ic):
                    continue
                p = pts2d[j]
                c1 = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
                c2 = (c[0] - b[0]) * (p[1] - b[1]) - (c[1] - b[1]) * (p[0] - b[0])
                c3 = (a[0] - c[0]) * (p[1] - c[1]) - (a[1] - c[1]) * (p[0] - c[0])
                if c1 >= -1e-12 and c2 >= -1e-12 and c3 >= -1e-12:
                    contains = True
                    break
            if not contains:
                tris.append((corner_ids[ia], corner_ids[ib], corner_ids[ic]))
                remaining.pop(i)
                ear_found = True
                break
        if not ear_found:
            break
    if len(remaining) == 3:
        tris.append((corner_ids[remaining[0]], corner_ids[remaining[1]], corner_ids[remaining[2]]))
    elif len(remaining) > 3:
        # Degenerate/self-intersecting fallback: triangle fan over remaining vertices.
        head = corner_ids[remaining[0]]
        for a, b in zip(remaining[1:], remaining[2:]):
            tris.append((head, corner_ids[a], corner_ids[b]))
    return tris


def _extract_geometry(geom_node: _Node, error_cls: type[Exception]) -> tuple[np.ndarray, np.ndarray, np.ndarray | None, np.ndarray | None] | None:
    verts_raw = _as_numeric_array(geom_node.child('Vertices'), np.float64)
    pvi_raw = _as_numeric_array(geom_node.child('PolygonVertexIndex'), np.int64)
    if verts_raw is None or pvi_raw is None or verts_raw.size == 0 or pvi_raw.size == 0:
        return None
    _require(verts_raw.size % 3 == 0, 'FBX Vertices length is not a multiple of 3', error_cls)
    positions = verts_raw.reshape(-1, 3)
    _require(len(positions) <= _MAX_VERTICES, 'FBX vertex count limit exceeded', error_cls)
    _require(len(pvi_raw) <= _MAX_CORNERS, 'FBX polygon corner count limit exceeded', error_cls)

    vertex_indices = np.where(pvi_raw < 0, ~pvi_raw, pvi_raw)
    _require(int(vertex_indices.min()) >= 0 and int(vertex_indices.max()) < len(positions),
             'FBX polygon vertex index out of range', error_cls)

    polygons: list[list[int]] = []
    polygon_ids = np.empty(len(pvi_raw), dtype=np.int64)
    current: list[int] = []
    poly_idx = 0
    for pv_idx, raw_idx in enumerate(pvi_raw.tolist()):
        polygon_ids[pv_idx] = poly_idx
        current.append(pv_idx)
        if raw_idx < 0:
            polygons.append(current)
            current = []
            poly_idx += 1
    if current:
        polygons.append(current)

    corner_positions = positions[vertex_indices]
    triangles: list[tuple[int, int, int]] = []
    for poly in polygons:
        triangles.extend(_triangulate_polygon(poly, corner_positions))
    if not triangles:
        return None
    _require(len(triangles) * 3 <= _MAX_CORNERS, 'FBX triangle count limit exceeded', error_cls)

    uv = _decode_layer_element(
        geom_node.child('LayerElementUV'), 'UV', 'UVIndex', 2, vertex_indices, polygon_ids, error_cls
    )
    if uv is not None:
        uv = uv.copy()
        uv[:, 1] = 1.0 - uv[:, 1]

    normals = _decode_layer_element(
        geom_node.child('LayerElementNormal'), 'Normals', 'NormalsIndex', 3, vertex_indices, polygon_ids, error_cls
    )
    return corner_positions, np.asarray(triangles, dtype=np.int64), normals, uv


def load_fbx_primitives(
    data: bytes,
    *,
    error_cls: type[Exception] = ValueError,
    fbx_meta: dict[str, Any] | None = None,
) -> list[tuple[np.ndarray, np.ndarray, np.ndarray | None, np.ndarray | None, np.ndarray]]:
    """Parse static FBX geometry into (positions, triangles, normals, uv, matrix) tuples in metres."""
    if data[:23] == _BINARY_MAGIC:
        roots = _parse_binary_fbx(data, error_cls)
    else:
        roots = _parse_ascii_fbx(data, error_cls)

    unit_scale_factor = 1.0
    up_axis = 1
    up_axis_sign = 1
    for node in roots:
        if node.name == 'GlobalSettings':
            props = _properties70(node)
            unit_scale_factor = _prop_float(props, 'UnitScaleFactor', 1.0)
            up_axis = int(round(_prop_float(props, 'UpAxis', 1.0)))
            up_axis_sign = int(round(_prop_float(props, 'UpAxisSign', 1.0)))

    # Normalize to metres using FBX UnitScaleFactor (1.0 == cm == 0.01 m) + Unity .fbx.meta overrides.
    fbx_unit_to_m = unit_scale_factor * 0.01 if unit_scale_factor > 0 else 0.01
    if fbx_meta:
        global_scale = float(fbx_meta.get('global_scale', 1.0))
        use_file_scale = bool(fbx_meta.get('use_file_scale', True))
        file_scale = fbx_meta.get('file_scale')
        base_scale = float(file_scale) if (use_file_scale and file_scale is not None) else (fbx_unit_to_m if use_file_scale else 1.0)
        scale_to_m = base_scale * global_scale
    else:
        scale_to_m = fbx_unit_to_m
    _require(math.isfinite(scale_to_m) and scale_to_m > 0, 'Invalid FBX unit scale', error_cls)

    root_mat = np.eye(4, dtype=float)
    if up_axis == 2:
        # Convert Z-up right-handed FBX into Y-up right-handed Godot basis (-90 deg around X).
        sign = 1.0 if up_axis_sign >= 0 else -1.0
        axis_rot = np.array([
            [1.0, 0.0, 0.0],
            [0.0, 0.0, sign],
            [0.0, -sign, 0.0],
        ], dtype=float)
        root_mat[:3, :3] = axis_rot * scale_to_m
    else:
        root_mat[:3, :3] = np.eye(3, dtype=float) * scale_to_m

    geometries: dict[int, _Node] = {}
    models: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    fallback_geometries: list[_Node] = []

    for node in roots:
        if node.name != 'Objects':
            continue
        for obj in node.children:
            obj_id = obj.props[0] if obj.props and isinstance(obj.props[0], int) else None
            if obj.name == 'Geometry':
                subtype = str(obj.props[2]) if len(obj.props) >= 3 else 'Mesh'
                if subtype == 'Mesh' or obj.child('Vertices') is not None:
                    if obj_id is not None:
                        geometries[obj_id] = obj
                    else:
                        fallback_geometries.append(obj)
            elif obj.name == 'Model' and obj_id is not None:
                p70 = _properties70(obj)
                local_mat = _trs_matrix(
                    trans=_prop_vec3(p70, 'Lcl Translation', (0.0, 0.0, 0.0)),
                    rot=_prop_vec3(p70, 'Lcl Rotation', (0.0, 0.0, 0.0)),
                    scale=_prop_vec3(p70, 'Lcl Scaling', (1.0, 1.0, 1.0)),
                    pre_rot=_prop_vec3(p70, 'PreRotation', (0.0, 0.0, 0.0)),
                )
                geo_mat = _trs_matrix(
                    trans=_prop_vec3(p70, 'GeometricTranslation', (0.0, 0.0, 0.0)),
                    rot=_prop_vec3(p70, 'GeometricRotation', (0.0, 0.0, 0.0)),
                    scale=_prop_vec3(p70, 'GeometricScaling', (1.0, 1.0, 1.0)),
                )
                models[obj_id] = (local_mat, geo_mat)

    parent_of: dict[int, int] = {}
    geom_to_models: dict[int, list[int]] = {}
    for node in roots:
        if node.name != 'Connections':
            continue
        for conn in node.children:
            if conn.name in ('C', 'Connect') and len(conn.props) >= 3 and str(conn.props[0]) == 'OO':
                child_id, parent_id = conn.props[1], conn.props[2]
                if not isinstance(child_id, int) or not isinstance(parent_id, int):
                    continue
                if child_id in geometries and parent_id in models:
                    geom_to_models.setdefault(child_id, []).append(parent_id)
                elif child_id in models and parent_id in models:
                    parent_of[child_id] = parent_id

    world_cache: dict[int, np.ndarray] = {}

    def model_world(model_id: int) -> np.ndarray:
        if model_id in world_cache:
            return world_cache[model_id]
        chain: list[int] = []
        visited: set[int] = set()
        curr: int | None = model_id
        while curr is not None and curr in models:
            _require(curr not in visited, 'Cyclic FBX model hierarchy', error_cls)
            visited.add(curr)
            chain.append(curr)
            curr = parent_of.get(curr)
        mat = root_mat.copy()
        for mid in reversed(chain):
            mat = mat @ models[mid][0]
            world_cache[mid] = mat
        return world_cache[model_id]

    primitives: list[tuple[np.ndarray, np.ndarray, np.ndarray | None, np.ndarray | None, np.ndarray]] = []
    for geom_id, geom_node in geometries.items():
        extracted = _extract_geometry(geom_node, error_cls)
        if extracted is None:
            continue
        positions, triangles, normals, uv = extracted
        owners = geom_to_models.get(geom_id)
        if owners:
            for model_id in owners:
                mat = model_world(model_id) @ models[model_id][1]
                primitives.append((positions, triangles, normals, uv, mat))
        else:
            primitives.append((positions, triangles, normals, uv, root_mat))

    for geom_node in fallback_geometries:
        extracted = _extract_geometry(geom_node, error_cls)
        if extracted is not None:
            positions, triangles, normals, uv = extracted
            primitives.append((positions, triangles, normals, uv, root_mat))

    _require(primitives, 'FBX contains no static mesh geometry', error_cls)
    return primitives
