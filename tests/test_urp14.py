"""Offline policy and launcher tests. No Unity process, real renders or published evidence."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from adapters.unity_urp import parser_emitter as unity
from adapters.unity_urp.unity_yaml import parse_prefab
from core.adapter_base import SAMPLES, fingerprint, save_json
from scripts.author_examples import make
from scripts.author_shuriken import build, NATIVE_CASES


class CaptureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / 'project'
        self.dest = self.root / 'results'
        self.work = []
        self.enterContext(patch.dict(os.environ, UNITY_WORK_ROOT=str(self.root / 'private'),
                                    UNITY_EDITOR=sys.executable, VFX_URP_VERSION=''))

    def fixture(self):
        prefab = build(NATIVE_CASES[0], self.project)
        self.ir = parse_prefab(prefab, self.project / 'Assets')
        self.assertEqual([layer['id'] for layer in self.ir['layers']], ['layer_0', 'layer_1'])
        return self.ir

    def test_version_range_preserves_baseline_and_requested_package(self):
        ir = make('FlameCone_CC0')
        unity.emit(ir, self.project)
        manifest = unity._manifest(self.project)
        self.assertEqual(manifest['dependencies'][unity.PACKAGE], '14.0.11')
        for version in ('14.0.1', '14.0.12', '14.1.0', '14.2.0-t1'):
            manifest['dependencies'][unity.PACKAGE] = version
            save_json(self.project / 'Packages/manifest.json', manifest)
            self.assertEqual(unity.parse(self.project), ir)
        def timeout(command, **kwargs):
            staging = command[command.index('-projectPath') + 1]
            self.assertEqual(unity._manifest(staging), manifest)
            self.assertIn('Bridge.NativeCapture.Run', command)
            raise TimeoutError
        with patch.object(unity, 'run_case', timeout), self.assertRaises(TimeoutError):
            unity.capture(self.project, self.dest)
        for version in (None, 14, '14', '14.x', '14.00.1', '14.0.2\n', '14.0.12-preview', '14.2.0-t', '14.2.0-t1/path', '114.0.1', '15.0.0'):
            manifest['dependencies'][unity.PACKAGE] = version
            save_json(self.project / 'Packages/manifest.json', manifest)
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, 'URP'):
                unity.parse(self.project)

    def test_only_known_pipe_accept_warning_is_nonfatal(self):
        header = 'warn: Unity.AspNetCore.NamedPipeSupport.NamedPipeServer[0]'
        detail = '      Exception occured while accepting client connection: System.IO.IOException: closed'
        block = header + '\r\n' + detail + '\r\n         at System.IO.Pipes.NamedPipeServerStream.WaitForConnectionAsync()'
        self.assertFalse(unity._editor_log_has_error(block))
        self.assertFalse(unity._editor_log_has_error(block.replace('\r\n', '\n').replace('occured', 'occurred')))
        for invalid in (detail, block.replace('warn:', 'fail:'), block.replace('Server[0]', 'Client[0]'),
                        block.replace('IOException', 'InvalidOperationException'), header + '\nother\n' + detail,
                        'Shader error in material', 'Build.cs(8): error CS1002', 'NullReferenceException: missing',
                        'InvalidOperationException: bad sample', 'Fatal error: abort', 'System.IO.IOException: disk'):
            with self.subTest(invalid=invalid):
                self.assertTrue(unity._editor_log_has_error(block + '\n' + invalid))
                self.assertTrue(unity._editor_log_has_error(invalid + '\n' + block))
        self.assertTrue(unity._editor_log_has_error(header + '\n' + detail + ' NullReferenceException: fatal'))

    def test_requested_package_is_confined_to_disposable_copy(self):
        ir = self.fixture()
        requested = '14.2.0-t1'
        def capture(command, **kwargs):
            staging = command[command.index('-projectPath') + 1]
            self.assertNotEqual(staging, self.project)
            self.assertEqual(unity._manifest(staging)['dependencies'][unity.PACKAGE], requested)
            raise TimeoutError
        with patch.dict(os.environ, VFX_URP_VERSION=requested), patch.object(unity, 'run_case', capture):
            with self.assertRaises(TimeoutError):
                unity.capture_shuriken(self.project, self.dest, ir)
        self.assertEqual(unity._manifest(self.project)['dependencies'][unity.PACKAGE], '14.0.11')
        with patch.dict(os.environ, VFX_URP_VERSION=requested), patch.object(unity, 'run_case', self.runner):
            with self.assertRaises(RuntimeError) as ctx:
                unity.capture_shuriken(self.project, self.dest, ir, .25)
        self.assertIn('Resolved URP differs', str(ctx.exception.__cause__))
        self.assertFalse(self.dest.exists())

    def test_both_project_types_include_runtime_and_editor_closure(self):
        unity.emit(make('FlameCone_CC0'), self.project)
        for case in (None, *NATIVE_CASES):
            if case:
                self.project = self.root / case
                build(case, self.project)
            assets = self.project / unity.ASSETS
            expected = {assets / 'NativePlayback.cs', *(assets / 'Editor' / f for f in unity.SCRIPTS)}
            self.assertEqual(set(assets.rglob('*.cs')), expected)
            for path in expected:
                self.assertEqual(path.read_text('utf8'), (unity.HERE / path.name).read_text('utf8'))
            text = '\n'.join(path.read_text('utf8') for path in expected)
            self.assertEqual(set(re.findall(r'\bNative[A-Z]\w*\b', text)), {path.stem for path in expected})
        entry = (assets / 'Editor/NativeShurikenCapture.cs').read_text('utf8')
        for call in ('NativeSetupURP.Prepare()', 'NativeLayerProbe.Simulate(', 'TryGetGUIDAndLocalFileIdentifier',
                     'GetCorrespondingObjectFromSource', 'GetParticles(', 'space.TransformPoint(p.position)',
                     'NativeCapture.Aim(', 'view.ParticleContribution(', 'particle_centers', 'NativeSetupURP.UrpVersion'):
            self.assertIn(call, entry)
        self.assertNotIn('draw_calls', entry)
        self.assertNotIn('renderer.bounds', entry)
        setup = (assets / 'Editor/NativeSetupURP.cs').read_text('utf8')
        for check in ('GraphicsDeviceType.Null', 'UrpVersion = package.version', 'lit < 50', 'ShaderErrors('):
            self.assertIn(check, setup)
        self.assertIn('NativeSetupURP.UrpVersion', (assets / 'Editor/NativeCapture.cs').read_text('utf8'))

    def test_csharp_file_ids_and_reflected_extrema(self):
        compiler = shutil.which('csc')
        if not compiler and os.name == 'nt':
            compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        if not compiler or not Path(compiler).is_file() or (os.name != 'nt' and not shutil.which('mono')):
            self.skipTest('Optional standalone C# compiler and runtime unavailable')
        source = self.root / 'Centers.cs'
        source.write_text(r'''using Bridge;
using System;
using System.Globalization;
using System.Threading;
class Check {
    static void Main() {
        Thread.CurrentThread.CurrentCulture = new CultureInfo("fr-FR");
        string text = "--- !u!199 &1\nParticleSystemRenderer:\n--- !u!198 &9876543210\r\nParticleSystem:\r\n"
                    + "--- !u!199 &4\nParticleSystemRenderer:\n--- !u!198 &-33\nParticleSystem:\n";
        Console.WriteLine(string.Join(",", NativeProbePolicy.SystemIds(text)));
        try { NativeProbePolicy.SystemIds(text + text); throw new Exception(); }
        catch (InvalidOperationException) { }
        var centers = new NativeProbePolicy.Centers();
        Console.WriteLine(centers.Json());
        centers.Add(1.5f, -3, 4);
        Console.WriteLine(centers.Json());
        centers.Add(-7, 2.5f, -6);
        Console.WriteLine(centers.Json());
        try { centers.Add(float.NaN, 0, 0); throw new Exception(); }
        catch (InvalidOperationException) { }
    }
}''', encoding='utf8')
        exe = self.root / 'Centers.exe'
        subprocess.run([str(compiler), '/nologo', '/out:' + str(exe), str(unity.HERE / 'NativeProbePolicy.cs'),
                        str(source)], cwd=self.root, check=True, timeout=30)
        result = subprocess.check_output(([str(exe)] if os.name == 'nt' else ['mono', str(exe)]),
                                         cwd=self.root, text=True, timeout=10)
        self.assertEqual(result.splitlines(), ['9876543210,-33', 'null', '[1.5,-3,-4,1.5,-3,-4]', '[-7,-3,-4,1.5,2.5,6]'])

    def metadata(self):
        frames = []
        for ms in SAMPLES:
            n = 2 if ms < 2800 else 0
            box = [-1, 0, -2, 1, 0, 3] if n else None
            frames.append(dict(ms=ms, count=n, counts=dict(layer_0=n, layer_1=0), active_renderers=int(bool(n)),
                               aabb=box, layers={'layer_0': box} if n else {}))
        return dict(engine='unity', version=unity.EDITOR, backend='TestDevice', urp_version='14.0.12',
                    profile='unity_shuriken', bounds_method='particle_centers', seed=5237, camera=self.ir['camera'],
                    window_s=5.1, shader_errors=0, self_check_lit=50, frames=frames)

    def test_invalid_measurements(self):
        ir = self.fixture()
        unity._validate_capture(dict(self.metadata(), urp_version='14.2.0-t1', version='2022.3.62t19'), ir, True)
        for key, value in (('urp_version', '15.0.0'), ('urp_version', None), ('self_check_lit', 49),
                           ('shader_errors', False), ('backend', ' Null '), ('backend', ''), ('seed', 1),
                           ('bounds_method', 'renderer'), ('profile', ''), ('window_s', 5), ('repeat_verified', True)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                unity._validate_capture(dict(self.metadata(), **{key: value}), ir, True)
        for key, value in (('counts', {'layer_0': 2}), ('count', 3), ('counts', {'layer_0': 2, 'layer_1': False}),
                           ('layers', {}), ('layers', {'layer_0': [0]*6, 'layer_1': [0]*6}), ('ms', 100.0),
                           ('aabb', [-1, 0, -2, 1, 0, 3.0000001]), ('draw_calls', 1), ('active_renderers', 0)):
            data = self.metadata()
            data['frames'][0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                unity._validate_capture(data, ir, True)
        row = dict(counts={'layer_0': 2, 'layer_1': 1}, count=3, active_renderers=2,
                   layers={'layer_0': [-1, 0, -2, 1, 0, 3], 'layer_1': [-2, 1, 0, -2, 1, 0]},
                   aabb=[-2, 0, -2, 1, 1, 3])
        unity._check_centers(row, set(row['counts']))

    def runner(self, command, *, cwd, timeout_s, log, env):
        self.assertNotIn('-nographics', command)
        self.assertIn('Bridge.NativeShurikenCapture.Run', command)
        self.assertEqual(timeout_s, .25)
        staged = command[command.index('-projectPath') + 1]
        self.assertNotIn(staged, self.work)
        self.assertFalse((staged / 'Library').exists())
        self.assertTrue((staged / unity.ASSETS / 'Effect.prefab').is_file())
        self.work.append(staged)
        (cwd / 'editor.log').write_text('offline launcher test')
        output = Path(env['BRIDGE_OUTPUT'])
        save_json(output / 'capture.json', self.metadata())
        for ms in SAMPLES:
            Image.new('RGB', (512, 512), 'blue' if ms < 2800 else 'black').save(output / f'{ms}.png')
        return output

    def test_independent_imports_and_verified_pair(self):
        ir = self.fixture()
        (self.project / 'Library').mkdir()
        with patch.object(unity, 'run_case', self.runner):
            path = unity.capture_shuriken(self.project, self.dest, ir, .25)
        self.assertEqual(len(self.work), 2)
        self.assertFalse(any(folder.exists() for folder in self.work))
        self.assertTrue((self.project / 'Library').exists())
        data = json.loads(path.read_bytes())
        self.assertIs(data['repeat_verified'], True)
        self.assertEqual(data['ir_digest'], fingerprint(ir))
        self.assertEqual(data['urp_version'], '14.0.12')
        self.assertEqual(data['image_sha256'], {str(ms): sha256((self.dest / f'{ms}.png').read_bytes()).hexdigest()
                                                for ms in SAMPLES})

    def test_corrupt_or_different_repeats_are_private(self):
        ir = self.fixture()
        for fault in ('metadata', 'pixels', 'decode', 'compile'):
            self.work.clear()
            def altered(*args, **kwargs):
                output = self.runner(*args, **kwargs)
                if len(self.work) == 2:
                    if fault == 'metadata':
                        save_json(output / 'capture.json', dict(self.metadata(), self_check_lit=51))
                    elif fault == 'pixels':
                        Image.new('RGB', (512, 512), 'green').save(output / '100.png')
                    elif fault == 'decode':
                        (output / '300.png').write_bytes(b'invalid')
                    else:
                        (output.parent / 'editor.log').write_text('Example.cs(1,2): error CS0103')
            with self.subTest(fault=fault), patch.object(unity, 'run_case', altered), self.assertRaises(RuntimeError):
                unity.capture_shuriken(self.project, self.dest, ir, .25)
            self.assertFalse(self.dest.exists())
            self.assertEqual(len(self.work), 2)

    def test_no_editor_bad_input_or_timeout_cannot_publish(self):
        ir = self.fixture()
        with patch.dict(os.environ, UNITY_EDITOR=''), self.assertRaises(FileNotFoundError):
            unity.capture_shuriken(self.project, self.dest, ir)
        with patch.object(unity, 'run_case', side_effect=TimeoutError) as runner:
            for change in (dict(seed=1), dict(camera=dict(ir['camera'], ortho_height_m=5)), dict(window_s=4.9)):
                with self.assertRaises(ValueError):
                    unity.capture_shuriken(self.project, self.dest, dict(ir, **change))
            with self.assertRaises(TimeoutError):
                unity.capture_shuriken(self.project, self.dest, ir)
            (self.project / unity.ASSETS / 'Effect.prefab').write_text('changed')
            with self.assertRaises(RuntimeError):
                unity.capture_shuriken(self.project, self.dest, ir)
            runner.assert_called_once()
        self.assertFalse(self.dest.exists())
