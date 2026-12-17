from __future__ import annotations

import json
import struct
from pathlib import Path
import tempfile
import unittest

from adapters.godot4.mesh_asset import MeshDecodeError, export_mesh, load_mesh


def make_glb(path: Path, *, mode=4, transform=False, modify=None):
    positions = [(-1, 0, 0), (0, 1, 0), (1, 0, 0), (0, -1, 0)]
    normals = [(0, 0, 1)] * 4
    uv = [(0, 0), (0.5, 1), (1, 0), (0.5, 0)]
    indices = [0, 1, 2, 3] if mode == 5 else [0, 1, 2, 0, 2, 3]
    blob = b""
    accessors = []
    views = []

    def add(values, component_type, kind):
        nonlocal blob
        fmt = "<" + {5123: "H", 5126: "f"}[component_type] * (2 if kind == "VEC2" else 3 if kind == "VEC3" else 1)
        payload = b"".join(struct.pack(fmt, *([value] if not isinstance(value, tuple) else value)) for value in values)
        offset = len(blob)
        blob += payload
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(payload)})
        accessors.append({"bufferView": len(views)-1, "componentType": component_type,
                          "count": len(values), "type": kind})
        return len(accessors) - 1

    p = add(positions, 5126, "VEC3")
    n = add(normals, 5126, "VEC3")
    t = add(uv, 5126, "VEC2")
    ind = add(indices, 5123, "SCALAR")
    node = {"mesh": 0}
    if transform:
        node["translation"] = [2, 3, 4]
        node["scale"] = [2, 1, 1]
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
           "nodes": [node], "meshes": [{"primitives": [{"attributes": {"POSITION": p, "NORMAL": n, "TEXCOORD_0": t},
           "indices": ind, "mode": mode}]}], "buffers": [{"byteLength": len(blob)}],
           "bufferViews": views, "accessors": accessors}
    if modify:
        modify(doc)
    encoded = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    encoded += b" " * ((4 - len(encoded) % 4) % 4)
    blob += b"\0" * ((4 - len(blob) % 4) % 4)
    raw = struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(encoded) + 8 + len(blob))
    raw += struct.pack("<II", len(encoded), 0x4E4F534A) + encoded
    raw += struct.pack("<II", len(blob), 0x004E4942) + blob
    path.write_bytes(raw)


class MeshAssetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_obj_polygon_negative_indices_uv_flip_and_generated_normals(self):
        source = self.work / "quad.obj"
        source.write_text("""v -1 0 0\nv 1 0 0\nv 1 1 0\nv -1 1 0\nvt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nf -4/-4 -3/-3 -2/-2 -1/-1\n""", encoding="utf-8")
        mesh = load_mesh(source)
        self.assertEqual(len(mesh["vertices"]), 6)
        self.assertEqual(mesh["uv"][0], [0.0, 1.0])
        self.assertEqual(mesh["normals"][0], [0.0, 0.0, 1.0])
        self.assertEqual(mesh["indices"], [0, 2, 1, 3, 5, 4])

    def test_glb_nodes_transforms_and_triangle_strip(self):
        source = self.work / "mesh.glb"
        make_glb(source, mode=5, transform=True)
        mesh = load_mesh(source)
        self.assertEqual(mesh["indices"], [0, 2, 1, 3, 5, 4])
        self.assertEqual(mesh["vertices"][0], [0.0, 3.0, 4.0])
        self.assertEqual(mesh["vertices"][2], [4.0, 3.0, 4.0])
        self.assertEqual(mesh["uv"][1], [0.5, 1.0])

    def test_export_is_standalone_obj_and_round_trips(self):
        source = self.work / "triangle.obj"
        target = self.work / "exported.obj"
        source.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
        export_mesh(source, target)
        self.assertEqual(load_mesh(target), load_mesh(source))
        make_glb(self.work / 'source.glb')
        export_mesh(self.work / 'source.glb', target)
        self.assertEqual(load_mesh(target), load_mesh(self.work / 'source.glb'))

    def test_hierarchy_reflection_and_inverse_transpose(self):
        def modify(doc):
            doc['nodes'] = [{'children': [1], 'matrix': [1,0,0,0, 0,1,0,0, 0,0,1,0, 1,0,0,1]},
                            {'mesh': 0, 'translation': [2,3,4], 'scale': [-2,1,1],
                             'rotation': [0,0,2**-.5,2**-.5]}]
            doc['meshes'][0]['primitives'][0]['attributes']['NORMAL'] = 0
        source = self.work / 'transform.glb'
        make_glb(source, modify=modify)
        mesh = load_mesh(source)
        for actual, expected in zip(mesh['vertices'][0], [3,5,4]):
            self.assertAlmostEqual(actual, expected)
        self.assertAlmostEqual(mesh['normals'][0][1], 1)
        self.assertAlmostEqual(mesh['vertices'][1][1], 1)

    def test_rejects_invalid_glb_data_and_external_buffers(self):
        source = self.work / 'bad.glb'
        for modify in [lambda d: d['buffers'][0].update(uri='other.bin'),
                       lambda d: d['nodes'][0].update(children=[0]),
                       lambda d: d['nodes'][0].update(skin=0),
                       lambda d: d['bufferViews'][0].update(byteLength=4),
                       lambda d: d['accessors'][0].update(byteOffset=-1),
                       lambda d: d['accessors'][3].update(count=5),
                       lambda d: d['accessors'][0].update(sparse={})]:
            make_glb(source, modify=modify)
            with self.assertRaises(MeshDecodeError):
                load_mesh(source)

    def test_obj_ignores_sidecars_and_rejects_invalid_faces(self):
        source = self.work / 'mesh.obj'
        prefix = 'mtllib unused.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvn 0 0 2\n'
        source.write_text(prefix + 'f 1//1 2//1 3//1\n', encoding='utf8')
        self.assertEqual(load_mesh(source)['normals'][0], [0, 0, 1])
        for face in ['1 2 0', '1 2 4', '1 1 1', '1 2 -4', '1 2 3/1']:
            source.write_text(prefix + 'f ' + face, encoding='utf8')
            with self.assertRaises(MeshDecodeError):
                load_mesh(source)

    def test_partial_normals_and_concave_polygon(self):
        source = self.work / 'polygon.obj'
        prefix = 'v 0 0 0\nv 2 0 0\nv 2 2 0\nv 1 1 0\nv 0 2 0\nvn 0 1 0\n'
        source.write_text(prefix + 'f 1//1 2 3', encoding='utf8')
        self.assertEqual(load_mesh(source)['normals'], [[0,1,0], [0,0,1], [0,0,1]])
        source.write_text(prefix + 'f 1 2 3 4 5', encoding='utf8')
        with self.assertRaisesRegex(MeshDecodeError, 'concave'):
            load_mesh(source)

    def test_rejects_bad_and_unsupported_inputs(self):
        bad = self.work / "bad.glb"
        bad.write_bytes(b"no")
        with self.assertRaises(MeshDecodeError):
            load_mesh(bad)
        with self.assertRaises(MeshDecodeError):
            load_mesh(self.work / "mesh.ply")


if __name__ == "__main__":
    unittest.main()
