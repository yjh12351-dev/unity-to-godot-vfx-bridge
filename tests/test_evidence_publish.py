"""Publication tests use only synthetic captures and a disposable release tree."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from core.adapter_base import ReviewIndex, SAMPLES, save_json
from verifier import run_all


def contents(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob('*') if p.is_file()}


class EvidencePublishTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'tree'
        self.examples = self.root / 'examples/cc0-demo-vfx'
        self.case = self.examples / run_all.CASES[0]
        self.output = self.case / 'evidence'
        self.work = Path(tmp.name) / 'work'
        self.source = self.work / 'evidence'
        self.enterContext(patch.object(run_all, 'ROOT', self.root))
        self.enterContext(patch.object(run_all, 'EXAMPLES', self.examples))
        for folder, color in ((self.output, 'red'), (self.source, 'blue')):
            image = Image.new('RGB', (8, 8), color)
            for engine in ('godot', 'unity'):
                dest = folder / engine
                dest.mkdir(parents=True)
                hashes = {}
                for ms in SAMPLES:
                    frame = dest / f'{ms}.png'
                    image.save(frame)
                    hashes[str(ms)] = run_all.digest(frame)
                save_json(dest / 'capture.json', dict(image_sha256=hashes))
            for sheet in ('godot-strip.png', 'comparison.png'):
                image.save(folder / sheet)
            save_json(folder / 'refine_diagnosis.json', dict(color=color))
        save_json(self.output / 'report.json', dict(status='pass'))
        (self.output / 'godot/notes.txt').write_bytes(b'keep')
        (self.source / 'extra.txt').write_bytes(b'never publish')
        self.manifest_path = self.examples / 'provenance.json'
        self.manifest = dict(files=self.inventory())
        save_json(self.manifest_path, self.manifest)
        self.health = dict(status='pass', godot=dict(status='pass'), unity=dict(status='pass'))
        self.report = dict(case=self.case.name, gates=dict(L2=self.health))
        self.original = contents(self.root)

    def inventory(self):
        return {p.relative_to(self.root).as_posix(): run_all.digest(p) for p in self.output.rglob('*.png')}

    def publish(self):
        run_all.publish(self.case, self.work, self.report, self.manifest, self.manifest_path)

    def assert_unchanged(self):
        self.assertEqual(contents(self.root), self.original)
        self.assertEqual(self.manifest, json.loads(self.manifest_path.read_bytes()))
        self.assertEqual(list(self.case.iterdir()), [self.output])

    def test_late_copy_failure_does_not_touch_live_files_or_manifest(self):
        copy = shutil.copyfile
        before = contents(self.output)

        def fail(source, target, **kwargs):
            if Path(source) == self.source / 'comparison.png':
                self.assertEqual(contents(self.output), before)
                raise OSError('copy interrupted')
            return copy(source, target, **kwargs)

        with patch.object(shutil, 'copyfile', side_effect=fail), self.assertRaisesRegex(OSError, 'copy interrupted'):
            self.publish()
        self.assert_unchanged()

    def test_bad_frame_digest_aborts_before_switch(self):
        (self.source / 'unity/5000.png').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'Native images'):
            self.publish()
        self.assert_unchanged()

    def test_switch_and_manifest_failures_restore_previous_tree(self):
        replace = os.replace
        failed = False

        def fail_once(source, target):
            nonlocal failed
            if Path(target) == destination and not failed:
                failed = True
                raise PermissionError('injected')
            return replace(source, target)

        for destination in (self.output, self.manifest_path):
            with self.subTest(destination=destination.name):
                failed = False
                with patch.object(os, 'replace', side_effect=fail_once), self.assertRaises(PermissionError):
                    self.publish()
                self.assert_unchanged()

    def test_failed_restore_leaves_original_backup_intact(self):
        replace = os.replace
        before = contents(self.output)

        def locked(source, target):
            if Path(target) == self.output:
                raise PermissionError('locked')
            return replace(source, target)

        with patch.object(os, 'replace', side_effect=locked), self.assertRaises(PermissionError):
            self.publish()
        backup, = self.case.glob('.evidence-*/previous')
        self.assertEqual(contents(backup), before)
        self.assertFalse(self.output.exists())

    def test_first_publish_installs_only_approved_assets(self):
        shutil.rmtree(self.output)
        self.manifest = dict(files={})
        save_json(self.manifest_path, self.manifest)
        self.publish()
        self.assertEqual(self.manifest['files'], self.inventory())
        self.assertEqual(run_all.scan(self.root)['status'], 'pass')
        self.assertFalse((self.output / 'extra.txt').exists())
        self.assertEqual(list(self.case.iterdir()), [self.output])

    def test_success_then_blocked_preserves_unowned_files_and_inactive_captures(self):
        self.publish()
        expected = contents(self.source)
        del expected[Path('extra.txt')]
        expected[Path('godot/notes.txt')] = b'keep'
        expected[Path('report.json')] = (self.output / 'report.json').read_bytes()
        self.assertEqual(json.loads(expected[Path('report.json')]), dict(status='blocked'))
        self.assertEqual(contents(self.output), expected)
        self.assertEqual(self.manifest['files'], self.inventory())
        self.assertEqual(json.loads(self.manifest_path.read_bytes()), self.manifest)
        self.assertEqual(list(self.case.iterdir()), [self.output])
        self.health.update(status='blocked', unity=dict(status='blocked'))
        (self.source / 'unity/capture.json').unlink()
        self.publish()
        del expected[Path('comparison.png')]
        self.assertEqual(contents(self.output), expected)
        self.assertEqual(self.manifest['files'], self.inventory())
        shutil.rmtree(self.source)
        self.publish()
        self.assertFalse((self.output / 'godot-strip.png').exists())
        self.assertEqual(json.loads((self.output / 'refine_diagnosis.json').read_bytes())['category'], 'invalid_source')
        self.assertEqual(self.manifest['files'], self.inventory())

    def accepted_run(self):
        ir = dict(id=self.case.name, runtime_contracts=[], window_s=5)
        book = ReviewIndex(self.examples / run_all.INDEX)

        def measure(case, work, timeout, refine):
            shutil.copytree(self.source, work / 'evidence')
            gates = dict(L1=dict(status='pass'), L2=self.health, L3=dict(status='pass'),
                         L4=dict(status='pass'), L5=dict(paths=dict(status='pass')))
            return ir, dict(case=case.name, gates=gates, scope=run_all.FRESH_CAPTURE_SCOPE)

        self.enterContext(patch.object(run_all, 'measure', side_effect=measure))
        self.enterContext(redirect_stdout(StringIO()))
        self.assertEqual(run_all.run([self.case.name]), 0)
        state = book.read()[self.case.name]
        accepted = book.record(ir, state['gates'], playable=True, approximate=False, evidence_hash=state['evidence'],
                               reviewer='Fixture', decision=True, expected_version=state['version'])
        self.assertTrue(accepted['visual_accepted'])
        return book

    def test_identical_rerun_keeps_review_then_failed_publication_closes_it(self):
        book = self.accepted_run()
        prior = book.read()
        self.assertEqual(run_all.run([self.case.name]), 0)
        self.assertEqual(book.read(), prior)
        before = contents(self.output)
        (self.source / 'godot/100.png').write_bytes(b'bad frame')
        self.assertEqual(run_all.run([self.case.name]), 1)
        after = contents(self.output)
        self.assertEqual(json.loads(after.pop(Path('report.json')))['status'], 'fail')
        del before[Path('report.json')]
        self.assertEqual(after, before)
        self.assertFalse(book.read()[self.case.name]['visual_accepted'])

    def test_interrupt_before_publication_preserves_review(self):
        book = self.accepted_run()
        prior = book.read()
        with patch.object(run_all, 'measure', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            run_all.run([self.case.name])
        self.assertEqual(book.read(), prior)

    def test_final_scan_error_retires_previous_acceptance(self):
        book = self.accepted_run()
        with patch.object(run_all, 'scoped_scan', side_effect=OSError('scan interrupted')), \
                self.assertRaisesRegex(OSError, 'scan interrupted'):
            run_all.run([self.case.name])
        current = book.read()[self.case.name]
        self.assertFalse(current['playable'] or current['visual_accepted'] or current['eligible_for_release_review'])
        self.assertEqual(json.loads((self.output / 'report.json').read_bytes()), dict(status='blocked'))
