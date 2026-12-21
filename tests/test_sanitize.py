"""Synthetic rejection fixtures stay in temporary directories outside the source tree."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import quote

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.godot4 import parser_emitter as godot
from adapters.unity_urp import parser_emitter as unity
from scripts import sanitize_check
from scripts.sanitize_check import scan
from verifier.verify_runtime import relocate, run

DEMOS = Path('examples/cc0-demo-vfx')


class ScanTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'tree'
        self.root.mkdir()
        self.rules = self.root.parent / 'rules.txt'
        self.marker = 'SampleCanary'
        self.rules.write_text(self.marker, encoding='utf-8')

    def test_path_and_content_redaction(self):
        hidden = self.root / '.cache' / 'sample-canary'
        hidden.mkdir(parents=True)
        (hidden / 'notes.md').write_text(self.marker, encoding='utf-8')
        result = scan(self.root, self.rules)
        self.assertEqual(result['status'], 'fail')
        self.assertGreaterEqual(result['findings']['private_identifier'], 2)
        self.assertNotIn(self.marker.lower(), json.dumps(result).lower())
        self.assertNotIn(str(self.root), json.dumps(result))

    def test_invalid_rules_never_pass(self):
        path = self.root / 'readme.md'
        path.write_text('Clean', encoding='utf-8')
        self.assertEqual(scan(self.root)['status'], 'pass')
        self.rules.write_bytes(b'')
        self.assertEqual(scan(self.root, self.rules)['status'], 'fail')
        self.rules.unlink()
        self.assertEqual(scan(self.root, self.rules)['status'], 'fail')
        self.assertEqual(scan(self.root, path)['status'], 'fail')

    def test_binary_and_external_assets(self):
        for name, data in [('other.bin', b'plain'), ('sample.txt', b'\x00\x01'),
                           ('other.jpg', b'fake'), ('photo.png', b'fake')]:
            path = self.root / name
            path.write_bytes(data)
            self.assertEqual(scan(self.root)['status'], 'fail')
            path.unlink()
        (self.root / 'wide.dat').write_bytes(self.marker.encode('utf-16-le'))
        self.assertIn('private_identifier', scan(self.root, self.rules)['findings'])

    def test_denied_digest_and_unexpected_text_assets(self):
        sample = self.root / 'example.txt'
        sample.write_bytes(b'synthetic fixture')
        self.rules.write_text(sha256(sample.read_bytes()).hexdigest(), encoding='utf-8')
        self.assertIn('private_asset', scan(self.root, self.rules)['findings'])
        sample.rename(self.root / 'example.prefab')
        self.assertIn('unexpected_asset', scan(self.root)['findings'])

    def test_secrets_and_absolute_references(self):
        path = self.root / 'notes.md'
        drive = 'Q' + ':' + '/folder/item'
        for value in [drive, drive.replace('/', '\\'), quote(drive, safe=''),
                      '/' + 'home' + '/reader/sample', 'api' + '_key=' + 'x'*20,
                      'ey' + 'Jabcdef.abcdef.abcdef', 'gh' + 'p_' + 'x'*36,
                      '-----' + 'BEGIN PRIVATE KEY-----']:
            path.write_text(value, encoding='utf-8')
            result = scan(self.root)
            self.assertEqual(result['status'], 'fail')
            self.assertNotIn(value, json.dumps(result))

    def test_image_scope_integrity_and_manifest_closure(self):
        case = self.root / DEMOS / 'FlameCone_CC0'
        path = case / 'godot/texture.png'
        path.parent.mkdir(parents=True)
        Image.new('RGB', (32, 32), 'white').save(path)
        manifest = case.parent / 'provenance.json'

        def declare(image):
            entries = {image.relative_to(self.root).as_posix(): sha256(image.read_bytes()).hexdigest()}
            manifest.write_text(json.dumps({'files': entries}), encoding='utf-8')

        self.assertEqual(scan(self.root)['status'], 'fail')
        declare(path)
        self.assertEqual(scan(self.root)['status'], 'pass')
        Image.new('RGB', (32, 32), 'blue').save(path)
        self.assertIn('provenance_mismatch', scan(self.root)['findings'])
        declare(path)
        self.assertIn('invalid_image', scan(self.root)['findings'])
        for name in ['evidence/godot/100.png', 'evidence/unity/5000.png',
                     'evidence/comparison.png', 'evidence/godot-strip.png', 'other.png']:
            target = case / name
            target.parent.mkdir(parents=True, exist_ok=True)
            path = path.rename(target)
            declare(path)
            self.assertEqual(scan(self.root)['status'], 'fail' if name == 'other.png' else 'pass')
        path.unlink()
        self.assertEqual(scan(self.root)['status'], 'fail')
        manifest.write_text('{"files":{},"files":{}}', encoding='utf-8')
        self.assertIn('invalid_manifest', scan(self.root)['findings'])

    def test_environment_and_explicit_policy(self):
        (self.root / 'notes.txt').write_text(self.marker, encoding='utf-8')
        cmd = [sys.executable, '-B', str(ROOT / 'scripts/sanitize_check.py'), '--root', str(self.root)]
        other = self.rules.with_name('other.txt')
        other.write_bytes(b'no-match-here')
        for policy, extra, code in [(self.rules, [], 1), (self.rules, ['--private-terms', str(other)], 0),
                                    (other.with_suffix('.missing'), [], 1)]:
            proc = subprocess.run(cmd + extra, capture_output=True, text=True, timeout=15,
                                  env=dict(os.environ, VFX_PRIVATE_TERMS=str(policy)))
            self.assertEqual(proc.returncode, code)
            self.assertEqual(json.loads(proc.stdout)['status'], 'pass' if code == 0 else 'fail')
            self.assertNotIn(self.marker, proc.stdout + proc.stderr)
            self.assertNotIn(self.rules.name, proc.stdout + proc.stderr)

    def _reject_report(self, report, code=2):
        err = StringIO()
        with patch.dict(os.environ, VFX_PRIVATE_TERMS=str(self.rules)), redirect_stderr(err), \
                self.assertRaises(SystemExit) as caught:
            sanitize_check.main(['--root', str(self.root), '--report', str(report)])
        self.assertEqual(caught.exception.code, code)
        self.assertNotIn(report.name, err.getvalue())

    def test_report_outside_both_trees_and_never_overwrites(self):
        repo = self.root.parent / 'repo'
        repo.mkdir()
        existing = self.root.parent / 'existing.json'
        existing.write_bytes(b'original')
        with patch.object(sanitize_check, 'ROOT', repo):
            for target in (self.root / 'new.json', repo / 'new.json', self.rules, existing):
                self._reject_report(target)
            self.assertFalse(list(repo.iterdir()) or list(self.root.iterdir()))
        self.assertEqual(existing.read_bytes(), b'original')
        self.assertEqual(self.rules.read_text(), self.marker)
        self.rules.unlink()
        self._reject_report(self.rules)
        self.assertFalse(self.rules.exists())

    def test_report_publish_race_and_interrupt(self):
        report = self.root.parent / 'new.json'
        before = set(report.parent.iterdir())
        link = os.link

        def compete(source, destination):
            with Path(destination).open('xb') as stream:
                stream.write(b'other writer')
            link(source, destination)

        def interrupt_after_link(source, destination):
            link(source, destination)
            raise KeyboardInterrupt

        for interrupt in (KeyboardInterrupt, interrupt_after_link):
            with patch.object(os, 'link', side_effect=interrupt):
                self._reject_report(report, 130)
            self.assertEqual(set(report.parent.iterdir()), before)
        with patch.object(os, 'link', side_effect=compete):
            self._reject_report(report)
        self.assertEqual(report.read_bytes(), b'other writer')
        self.assertEqual(set(report.parent.iterdir()), before | {report})

    def test_linked_ancestor_rejected_for_report_and_rules(self):
        real = self.root.parent / 'real'
        nested = real / 'nested'
        nested.mkdir(parents=True)
        alias = self.root.parent / 'alias'
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(real), str(alias))
            self.addCleanup(alias.rmdir)
        else:
            alias.symlink_to(real, target_is_directory=True)
        self._reject_report(alias / 'nested' / 'new.json')
        self.assertFalse(list(nested.iterdir()))
        (nested / 'terms.txt').write_bytes(b'no-match-here')
        (self.root / 'demo.txt').write_bytes(b'ok')
        result = scan(self.root, alias / 'nested' / 'terms.txt')
        self.assertIn('invalid_private_rules', result['findings'])

    def test_change_after_read_fails_closed(self):
        path = self.root / 'demo.txt'
        path.write_bytes(b'ok')
        read = sanitize_check._read_regular

        def change(entry, info):
            data = read(entry, info)
            if entry == path:
                path.write_bytes(b'different')
            return data

        with patch.object(sanitize_check, '_read_regular', change):
            self.assertIn('changed_entry', scan(self.root, self.rules)['findings'])

    def test_report_cli_and_exit_status(self):
        (self.root / 'notes.txt').write_text(self.marker, encoding='utf-8')
        report = self.root.parent / 'report.json'
        proc = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/sanitize_check.py'),
                               '--root', str(self.root), '--private-terms', str(self.rules),
                               '--report', str(report)], capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout), json.loads(report.read_bytes()))
        self.assertNotIn(self.marker, proc.stdout + proc.stderr)


class BundleScanTests(unittest.TestCase):
    def setUp(self):
        from scripts.author_shuriken import build, NATIVE_CASES
        from vfx_ir_bridge.converter import convert
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.bundle = root / 'bundle'
        self.rules = root / 'private-list.txt'
        self.rules.write_bytes(b'NeverMatchThisFixture')
        self.marker = 'BundleCanary'
        prefab = build(NATIVE_CASES[1], root / 'source')
        convert(prefab, root / 'source/Assets', self.bundle, name=self.marker)

    def verify(self, *extra, code=1):
        from vfx_ir_bridge.__main__ import main
        out, err = StringIO(), StringIO()
        with patch.dict(os.environ, VFX_PRIVATE_TERMS=str(self.rules)), \
                redirect_stdout(out), redirect_stderr(err):
            actual = main(['verify', str(self.bundle), *map(str, extra)])
        text = out.getvalue() + err.getvalue()
        self.assertEqual(actual, code, text)
        for value in (self.rules.name, self.marker, self.bundle.parent.name, 'conversion_report.json'):
            self.assertNotIn(value, text)
        return json.loads(text)

    def test_clean_bundle_uses_checked_bytes_and_explicit_precedence(self):
        explicit = self.rules.with_suffix('.external')
        self.rules.rename(explicit)
        self.rules.write_text(self.marker, encoding='utf-8')
        with patch('adapters.godot4.native_capture.smoke_bundle', return_value={'status': 'pass'}) as smoke:
            result = self.verify('--private-terms', explicit, '--godot', code=0)
            self.assertEqual(result['scan']['status'], 'pass')
            self.assertGreater(result['scan']['images'], 0)
            smoke.assert_called_once()
            snapshot = smoke.call_args.args[0]
            self.assertNotEqual(snapshot, self.bundle)
            self.assertFalse(snapshot.exists())
        self.assertIn('unexpected_asset', scan(self.bundle)['findings'])

    def test_private_path_content_and_digest_block_godot(self):
        digest = sha256((self.bundle / 'conversion_report.json').read_bytes()).hexdigest()
        (self.bundle / 'path-only-canary').mkdir()
        with patch('adapters.godot4.native_capture.smoke_bundle') as smoke:
            for term in ('PathOnlyCanary', 'bundle-canary', digest):
                self.rules.write_text(term, encoding='utf-8')
                result = self.verify('--godot')
                self.assertIn('private_asset' if term == digest else 'private_identifier',
                              result['scan']['findings'])
                self.assertNotIn(term, json.dumps(result))
            smoke.assert_not_called()

    def test_rules_invalid_or_internal_and_verification_error_redacted(self):
        with patch('adapters.godot4.native_capture.smoke_bundle') as smoke:
            for data in (b'', b'# ignored', b'\xff', b'a\x00b'):
                self.rules.write_bytes(data)
                self.assertIn('invalid_private_rules', self.verify('--godot')['scan']['findings'])
            internal = self.bundle / 'ir.json'
            result = self.verify('--private-terms', internal, '--godot')
            self.assertIn('invalid_private_rules', result['scan']['findings'])
            self.rules.write_bytes(b'NeverMatchThisFixture')
            with patch('vfx_ir_bridge.__main__.verify_bundle', side_effect=ValueError(self.marker)):
                self.assertEqual(self.verify('--godot')['status'], 'fail')
            smoke.assert_not_called()


class RuntimeTests(unittest.TestCase):
    def test_first_mapping_wins(self):
        target = 'new/\u03bb'
        self.assertEqual(relocate('old/root/a', 'old/root', target), target + '/a')
        self.assertEqual(relocate('old%20root/a', 'old root', target), quote(target) + '/a')

    def test_both_portable_projects_and_dangling_references(self):
        for name in ('FlameCone_CC0', 'MagicRing_CC0'):
            with self.subTest(case=name), TemporaryDirectory() as tmp:
                root = Path(tmp)
                shutil.copyfile(ROOT / DEMOS / name / 'ir.json', root / 'ir.json')
                ir = json.loads((root / 'ir.json').read_bytes())
                godot.emit(ir, root / 'godot')
                unity.emit(ir, root / 'unity')
                result = run(ir, root)
                self.assertEqual(result['status'], 'pass', result)
                self.assertTrue(result['relocate'] and result['godot'] and result['unity'])
                for engine, relative in [('godot', 'texture.png'), ('unity', 'Assets/Bridge/Light.shader.meta')]:
                    path = root / engine / relative
                    data = path.read_bytes()
                    path.unlink()
                    self.assertEqual(run(ir, root)['failed_stage'], engine)
                    path.write_bytes(data)
                script = root / 'godot/capture_godot_vfx.gd'
                with script.open('a', encoding='utf-8') as stream:
                    stream.write('\nvar extra = preload("res://missing.gd")\n')
                self.assertEqual(run(ir, root)['failed_stage'], 'godot')
                ir['resources'] = [{'uri': '../outside', 'sha256': '0'*64}]
                (root / 'ir.json').write_text(json.dumps(ir), encoding='utf-8')
                self.assertEqual(run(ir, root)['failed_stage'], 'resources')


if __name__ == '__main__':
    unittest.main()
