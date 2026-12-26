"""Static, self-contained particle geometry. Never resolve material or buffer paths."""
from __future__ import annotations

from io import BytesIO, StringIO, TextIOWrapper
from pathlib import Path
import struct

import numpy as np

from adapters.unity_urp.unity_assets import load_json, read_limited


class MeshDecodeError(ValueError):
    """Malformed or unsupported mesh data."""


MAX_MESH_BYTES = 32 << 20
_MAX_CORNERS = 150_000
_MAX_OBJ_LINE = 64 << 10
_MAX_NODES = 4096


def _require(condition, message):
    if not condition:
        raise MeshDecodeError(message)


def _uint(value):
    _require(type(value) is int and value >= 0, 'Invalid unsigned integer')
    return value


def _unit(values):
    lengths = np.linalg.norm(values, axis=-1, keepdims=True)
    _require(np.all(lengths > 0), 'Zero normal or quaternion')
    return values / lengths


def _append(out, positions, triangles, normals=None, uv=None, matrix=None):
    """Bake one primitive. Expand corners to preserve seams and flat normals."""
    base = len(out['vertices'])
    _require(0 < triangles.size <= _MAX_CORNERS - base, 'Invalid mesh size')
    _require(triangles.min() >= 0 and triangles.max() < len(positions), 'Invalid vertex index')
    if matrix is not None:
        basis = matrix[:3, :3]
        det = np.linalg.det(basis)
        _require(det != 0, 'Singular node transform')
        positions = positions @ basis.T + matrix[:3, 3]
        if normals is not None:
            normals = normals @ np.linalg.inv(basis)
        if det < 0:
            triangles = triangles[:, [0, 2, 1]]
    points = positions[triangles]
    cross = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    valid = np.any(cross != 0, axis=1)
    if not valid.any():
        return
    corners = triangles[valid].reshape(-1)
    flat = _unit(cross[valid]).repeat(3, axis=0)
    if normals is None:
        ns = flat
    else:
        ns = normals[corners]
        missing = np.all(ns == 0, axis=1)
        ns[missing] = flat[missing]
        ns = _unit(ns)
    ts = uv[corners] if uv is not None else np.zeros((len(corners), 2))
    for key, data in [('vertices', positions[corners]), ('normals', ns), ('uv', ts)]:
        _require(np.isfinite(data.astype('f4')).all(), 'Non-finite mesh data')
        out[key].extend(data.tolist())
    clockwise = np.arange(base, base + len(corners)).reshape(-1, 3)[:, [0, 2, 1]]
    out['indices'].extend(clockwise.ravel().tolist())


def _obj_index(token, count):
    index = int(token)
    _require(0 < abs(index) <= count, 'OBJ index out of range')
    return index - 1 if index > 0 else count + index


def _load_obj(path, out):
    positions, textures, normals = [], [], []
    corners, lookup, triangles = [], {}, []
    with TextIOWrapper(BytesIO(read_limited(path, MAX_MESH_BYTES)), encoding='utf-8-sig') as source:
        while line := source.readline(_MAX_OBJ_LINE + 1):
            _require(len(line) <= _MAX_OBJ_LINE, 'OBJ line size limit exceeded')
            fields = line.partition('#')[0].split()
            if not fields:
                continue
            kind, args = fields[0], fields[1:]
            if kind in ('v', 'vn', 'vt'):
                _require(len({'v': positions, 'vn': normals, 'vt': textures}[kind]) < _MAX_CORNERS,
                         'OBJ attribute count limit exceeded')
                width = 2 if kind == 'vt' else 3
                _require(len(args) >= width, 'Truncated OBJ attribute')
                values = list(map(float, args[:width]))
                if kind == 'vt':
                    textures.append([values[0], 1 - values[1]])
                elif kind == 'vn':
                    normals.append(values)
                else:
                    positions.append(values)
            elif kind == 'f':
                _require(3 <= len(args) and (len(triangles) + len(args) - 2) * 3 <= _MAX_CORNERS,
                         'Invalid OBJ face size')
                face = []
                for token in args:
                    parts = token.split('/')
                    _require(len(parts) <= 3, 'Invalid OBJ face')
                    v = _obj_index(parts[0], len(positions))
                    t = _obj_index(parts[1], len(textures)) if len(parts) > 1 and parts[1] else None
                    n = _obj_index(parts[2], len(normals)) if len(parts) == 3 and parts[2] else None
                    ref = (v, t, n)
                    if ref not in lookup:
                        lookup[ref] = len(corners)
                        corners.append(ref)
                    face.append(lookup[ref])
                if len(face) > 3:
                    polygon = np.array([positions[corners[i][0]] for i in face])
                    edges = np.roll(polygon, -1, axis=0) - polygon
                    turns = np.cross(edges, np.roll(edges, -1, axis=0))
                    _require(np.all(turns @ turns.sum(axis=0) >= 0),
                             'Triangulate concave OBJ polygons before import')
                triangles.extend((face[0], a, b) for a, b in zip(face[1:], face[2:]))
    _require(triangles, 'OBJ has no faces')
    points = np.array([positions[v] for v, _, _ in corners])
    uv = np.array([textures[t] if t is not None else [0., 0.] for _, t, _ in corners])
    ns = None
    if normals:
        ns = np.array([normals[n] if n is not None else [0., 0., 0.] for _, _, n in corners])
    _append(out, points, np.array(triangles), ns, uv)


def _read_glb(path):
    raw = read_limited(path, MAX_MESH_BYTES)
    magic, version, length = struct.unpack_from('<4sII', raw)
    _require((magic, version, length) == (b'glTF', 2, len(raw)), 'Invalid GLB header')
    offset = 12
    chunks = []
    while offset < length:
        size, kind = struct.unpack_from('<I4s', raw, offset)
        offset += 8
        _require(size % 4 == 0 and offset + size <= length, 'Invalid GLB chunk size')
        if len(chunks) < 2:
            _require(kind == (b'JSON', b'BIN\0')[len(chunks)], 'Expected JSON and BIN chunks')
            chunks.append(memoryview(raw)[offset:offset + size])
        else:
            _require(kind not in (b'JSON', b'BIN\0'), 'Duplicate GLB chunk')
        offset += size
    encoded, binary = chunks
    doc = load_json(encoded)
    _require(doc['asset']['version'] == '2.0' and not doc.get('extensionsRequired'),
             'Unsupported glTF version or required extensions')
    buffer, = doc['buffers']
    size = _uint(buffer['byteLength'])
    _require('uri' not in buffer and 0 <= len(binary) - size <= 3, 'Expected one embedded GLB buffer')
    return doc, binary[:size]


def _accessor(doc, binary, index, semantic):
    acc = doc['accessors'][_uint(index)]
    view = doc['bufferViews'][_uint(acc['bufferView'])]
    _require(_uint(view['buffer']) == 0 and 'sparse' not in acc and not view.get('extensions'),
             'Unsupported GLB buffer view or sparse accessor')
    kind, width, types = {
        'POSITION': ('VEC3', 3, (5126,)), 'NORMAL': ('VEC3', 3, (5126,)),
        'TEXCOORD_0': ('VEC2', 2, (5121, 5123, 5126)), 'indices': ('SCALAR', 1, (5121, 5123, 5125)),
    }[semantic]
    component = _uint(acc['componentType'])
    normalized = semantic == 'TEXCOORD_0' and component != 5126
    _require(acc['type'] == kind and component in types and acc.get('normalized', False) is normalized,
             'Invalid GLB attribute type')
    dtype = np.dtype({5121: 'u1', 5123: '<u2', 5125: '<u4', 5126: '<f4'}[component])
    count = _uint(acc['count'])
    start = _uint(view.get('byteOffset', 0))
    length = _uint(view['byteLength'])
    local = _uint(acc.get('byteOffset', 0))
    packed = width * dtype.itemsize
    stride = _uint(view.get('byteStride', packed))
    _require(0 < count <= _MAX_CORNERS and packed <= stride <= 252 and stride % dtype.itemsize == 0
             and (start + local) % dtype.itemsize == 0 and start + length <= len(binary)
             and local + (count - 1) * stride + packed <= length, 'Invalid GLB accessor bounds')
    data = np.ndarray((count, width), dtype, binary, start + local, (stride, dtype.itemsize))
    if semantic == 'indices':
        return data[:, 0].astype(np.int64)
    _require(np.isfinite(data).all(), 'Non-finite GLB attribute')
    return data.astype(float) / np.iinfo(dtype).max if normalized else data.astype(float)


def _node_matrix(node):
    for key, length in (('matrix', 16), ('rotation', 4), ('translation', 3), ('scale', 3)):
        if key in node:
            values = node[key]
            _require(isinstance(values, list) and len(values) == length
                     and all(type(v) in (int, float) for v in values), 'Invalid GLB transform dimensions')
    if 'matrix' in node:
        _require(not any(k in node for k in ('translation', 'rotation', 'scale')), 'Mixed matrix and TRS')
        matrix = np.array(node['matrix'], dtype=float).reshape(4, 4).T
        _require(np.array_equal(matrix[3], [0, 0, 0, 1]), 'Non-affine GLB transform')
    else:
        matrix = np.eye(4)
        x, y, z, w = _unit(np.array(node.get('rotation', [0, 0, 0, 1]), dtype=float))
        rotation = np.array([[1-2*y*y-2*z*z, 2*x*y-2*z*w, 2*x*z+2*y*w],
                             [2*x*y+2*z*w, 1-2*x*x-2*z*z, 2*y*z-2*x*w],
                             [2*x*z-2*y*w, 2*y*z+2*x*w, 1-2*x*x-2*y*y]])
        matrix[:3, :3] = rotation @ np.diag(node.get('scale', [1, 1, 1]))
        matrix[:3, 3] = node.get('translation', [0, 0, 0])
    _require(np.isfinite(matrix).all(), 'Non-finite GLB transform')
    return matrix


def _primitive(doc, binary, primitive, matrix, out, remaining):
    attrs = primitive['attributes']
    _require(not primitive.get('targets') and 'JOINTS_0' not in attrs and not primitive.get('extensions'),
             'Unsupported animated or extended primitive')
    # Charge each instance, including unused positions and degenerate triangles,
    # before constructing arrays or expanding strips and fans.
    def count(index):
        return _uint(doc['accessors'][_uint(index)]['count'])

    vertices = count(attrs['POSITION'])
    size = count(primitive['indices']) if 'indices' in primitive else vertices
    mode = _uint(primitive.get('mode', 4))
    _require(mode in (4, 5, 6) and size >= 3, 'Expected GLB triangles, strip or fan')
    cost = max(vertices, size if mode == 4 else (size - 2) * 3)
    _require(cost <= remaining, 'GLB geometry limit exceeded')
    points = _accessor(doc, binary, attrs['POSITION'], 'POSITION')

    def optional(key):
        if key in attrs:
            _require(count(attrs[key]) == vertices, 'Mismatched GLB attribute counts')
            return _accessor(doc, binary, attrs[key], key)
        return None

    indices = (_accessor(doc, binary, primitive['indices'], 'indices') if 'indices' in primitive
               else np.arange(len(points)))
    if mode == 4:
        triangles = indices.reshape(-1, 3)
    elif mode == 5:
        triangles = np.column_stack((indices[:-2], indices[1:-1], indices[2:]))
        triangles[1::2, :2] = triangles[1::2, 1::-1].copy()
    else:
        triangles = np.column_stack((np.full(len(indices)-2, indices[0]), indices[1:-1], indices[2:]))
    _append(out, points, triangles, optional('NORMAL'), optional('TEXCOORD_0'), matrix)
    return cost


def _load_glb(path, out):
    doc, binary = _read_glb(path)
    nodes = doc['nodes']
    _require(len(nodes) <= _MAX_NODES and sum(len(n.get('children', [])) for n in nodes) <= len(nodes),
             'GLB node limit exceeded')
    remaining = _MAX_CORNERS
    if 'scenes' in doc:
        roots = doc['scenes'][_uint(doc.get('scene', 0))]['nodes']
    else:
        children = {child for node in nodes for child in node.get('children', [])}
        roots = [i for i in range(len(nodes)) if i not in children]
    _require(len(roots) <= len(nodes), 'Invalid GLB root count')
    pending = [(i, np.eye(4)) for i in reversed(roots)]
    visited = set()
    while pending:
        index, parent = pending.pop()
        node = nodes[_uint(index)]
        _require(index not in visited and 'skin' not in node and not node.get('extensions'),
                 'Cyclic, shared, skinned or extended GLB node')
        visited.add(index)
        matrix = parent @ _node_matrix(node)
        if 'mesh' in node:
            mesh = doc['meshes'][_uint(node['mesh'])]
            for primitive in mesh['primitives']:
                remaining -= _primitive(doc, binary, primitive, matrix, out, remaining)
        pending.extend((child, matrix) for child in reversed(node.get('children', [])))


def _load_fbx(path, out, *, fbx_meta=None):
    from .fbx_reader import load_fbx_primitives
    raw = read_limited(path, MAX_MESH_BYTES)
    for positions, triangles, normals, uv, matrix in load_fbx_primitives(
        raw, error_cls=MeshDecodeError, fbx_meta=fbx_meta
    ):
        _append(out, positions, triangles, normals, uv, matrix)


def load_mesh(path: Path, *, fbx_meta: dict | None = None) -> dict:
    """Return right-handed geometry, clockwise indices and top-left UVs."""
    source = Path(path)
    ext = source.suffix.lower()
    if ext == '.obj':
        loader = _load_obj
    elif ext == '.glb':
        loader = _load_glb
    elif ext == '.fbx':
        loader = lambda p, out: _load_fbx(p, out, fbx_meta=fbx_meta)
    else:
        loader = None
    _require(loader, 'Expected an OBJ, GLB or FBX mesh')
    out = {'vertices': [], 'normals': [], 'uv': [], 'indices': []}
    try:
        with np.errstate(over='raise', invalid='raise', divide='raise'):
            loader(source, out)
    except MeshDecodeError:
        raise
    except (LookupError, TypeError, ValueError, AttributeError, ArithmeticError, RecursionError,
            struct.error, np.linalg.LinAlgError) as exc:
        raise MeshDecodeError('Malformed mesh data') from exc
    _require(out['vertices'], 'Mesh has no non-degenerate triangles')
    return out


def encode_obj(mesh: dict) -> bytes:
    """Restore OBJ conventions since Godot flips winding and V during import."""
    with StringIO(newline='\n') as stream:
        for x, y, z in mesh['vertices']:
            stream.write(f'v {x:.9g} {y:.9g} {z:.9g}\n')
        for u, v in mesh['uv']:
            stream.write(f'vt {u:.9g} {1-v:.9g}\n')
        for x, y, z in mesh['normals']:
            stream.write(f'vn {x:.9g} {y:.9g} {z:.9g}\n')
        for i in range(0, len(mesh['indices']), 3):
            a, b, c = mesh['indices'][i:i+3]
            stream.write('f ' + ' '.join(f'{j+1}/{j+1}/{j+1}' for j in (a, c, b)) + '\n')
        return stream.getvalue().encode('ascii')


def export_mesh(path: Path, destination: Path) -> None:
    data = encode_obj(load_mesh(path))
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
