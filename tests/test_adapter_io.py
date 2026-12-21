"""Offline procedural adapter I/O checks. No editor processes are launched."""
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from PIL import Image

from adapters.godot4 import parser_emitter as godot
from adapters.godot4 import native_capture
from adapters.unity_urp import parser_emitter as unity
from core.adapter_base import SAMPLES
from scripts.author_examples import make


class AdapterIOTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ir = make('FlameCone_CC0')
        self.other = self.root / 'other'
        self.other.mkdir()
        self.keep = self.other / 'keep'
        self.keep.write_bytes(b'untouched')

    def test_rebuild_preserves_unrelated_files(self):
        for adapter in (godot, unity):
            with self.subTest(adapter=adapter.name):
                dest = adapter.emit(self.ir, self.root / adapter.name)
                (dest / 'keep').write_bytes(b'keep')
                (dest / 'recipe.json').write_bytes(b'broken')
                adapter.emit(self.ir, dest)
                self.assertEqual(adapter.parse(dest), self.ir)
                self.assertEqual((dest / 'keep').read_bytes(), b'keep')

    def test_texture_payload_tampering_rejected(self):
        project = godot.emit(self.ir, self.root / 'scene')
        path = project / 'texture.png'
        original = path.read_bytes()
        Image.new('RGB', (32, 32), 'white').save(path, compress_level=0)
        self.assertNotEqual(original, path.read_bytes())
        self.assertEqual(godot.parse(project), self.ir)

        def chunk(kind, data):
            return len(data).to_bytes(4, 'big') + kind + data + zlib.crc32(kind + data).to_bytes(4, 'big')

        def png(mode='RGB', size=(32, 32), color='white'):
            buf = BytesIO()
            Image.new(mode, size, color).save(buf, format='PNG')
            return buf.getvalue()

        header, compressed, end = original[:33], original[41:-16], original[-12:]
        for label, bad in {
            'pixels': png(color=(255, 255, 254)), 'alpha': png('RGBA'), 'dimensions': png(size=(32, 31)),
            'truncated': original[:-1], 'tail': original + b'extra',
            'metadata': header + chunk(b'tEXt', b'key\0value') + original[33:],
            'crc': original[:-13] + bytes([original[-13] ^ 1]) + end,
            'hidden IDAT data': header + chunk(b'IDAT', compressed + b'extra') + end,
            'incomplete stream': header + chunk(b'IDAT', compressed[:-1]) + end,
            'extra scanline': header + chunk(b'IDAT', zlib.compress(zlib.decompress(compressed) + bytes(97))) + end,
        }.items():
            with self.subTest(label=label):
                path.write_bytes(bad)
                with self.assertRaises(ValueError):
                    godot.parse(project)
        with patch.object(godot, 'launch') as launch, self.assertRaises(ValueError):
            godot.capture(project, self.root / 'out')
        launch.assert_not_called()

    def test_unity_cleans_only_its_case_on_success_timeout_and_failure(self):
        project = unity.emit(self.ir, self.root / 'source')
        cache = self.other / 'unity-upm-cache'
        cache.mkdir()
        (cache / 'keep').write_bytes(b'cache')
        unrelated = self.other / 'unity-case-existing'
        unrelated.mkdir()
        workdirs = []

        def fake_run(command, *, cwd, env, **kwargs):
            workdirs.append(cwd)
            (cwd / 'editor.log').write_text('ok')
            out = Path(env['BRIDGE_OUTPUT'])
            out.mkdir()
            if failure:
                raise failure
            data = dict(engine='unity', version=unity.EDITOR, urp_version=unity.URP, backend='GPU',
                        camera=self.ir['camera'], seed=self.ir['seed'], window_s=self.ir['window_s'],
                        shader_errors=0, self_check_lit=100,
                        frames=[dict(ms=ms, count=1, draw_calls=1) for ms in SAMPLES])
            (out / 'capture.json').write_text(json.dumps(data))
            for ms in SAMPLES:
                Image.new('RGB', (self.ir['camera']['pixels'],) * 2).save(out / f'{ms}.png')

        with patch.dict(os.environ, UNITY_EDITOR=sys.executable, UNITY_WORK_ROOT=str(self.other), VFX_URP_VERSION=''), \
                patch.object(unity, 'run_case', side_effect=fake_run):
            for failure in (TimeoutError, OSError, None):
                with self.subTest(failure=failure):
                    dest = self.root / 'out'
                    if failure:
                        with self.assertRaises(TimeoutError if failure is TimeoutError else RuntimeError):
                            unity.capture(project, dest)
                        self.assertFalse(dest.exists())
                    else:
                        receipt = unity.capture(project, dest)
                        self.assertTrue(json.loads(receipt.read_bytes())['repeat_verified'])
                        self.assertTrue((dest / '100.png').is_file())
                    self.assertFalse(any(path.exists() for path in workdirs))
                    self.assertEqual((cache / 'keep').read_bytes(), b'cache')
                    self.assertTrue(unrelated.is_dir())
                    self.assertEqual(self.keep.read_bytes(), b'untouched')
            self.assertEqual(len(workdirs), 4)
            with patch.object(unity, '_workspace', return_value=self.other), self.assertRaises(FileExistsError):
                unity._capture_once(project, self.root / 'new', 1)
            self.assertEqual(self.keep.read_bytes(), b'untouched')
