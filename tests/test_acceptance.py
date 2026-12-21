"""Regression checks for probe decisions. Only temporary copies receive test decisions."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from adapters.godot4 import parser_emitter as godot
from adapters.unity_urp import parser_emitter as unity
from core.adapter_base import ReviewIndex, save_json
from scripts.author_examples import make
from scripts.check_examples import CASES, SAMPLES as DEMOS
from scripts.sanitize_check import scoped_scan
from verifier import gate_render_health, review, run_all


class DecisionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.index = ReviewIndex(self.tmp / 'book.json')
        self.ir = make(CASES[0])
        self.gates = {f'L{i}': 'pass' for i in range(1, 6)}
        self.args = dict(playable=True, approximate=False, evidence_hash='fixture', private_rules=True)

    def decide(self, gates, **overrides):
        args = dict(self.args, **overrides)
        entry = self.index.record(self.ir, gates, **args)
        return self.index.record(self.ir, gates, **args, reviewer='Fixture',
                                 decision=True, expected_version=entry['version'])

    def test_delivery_checks_never_redefine_native_alignment(self):
        for key in ('L4', 'L5'):
            for outcome in ('fail', 'blocked', None):
                with self.subTest(key=key, outcome=outcome):
                    accepted = self.decide(self.gates)
                    self.assertTrue(accepted['eligible_for_release_review'])
                    changed = self.gates.copy()
                    if outcome is None:
                        del changed[key]
                    else:
                        changed[key] = outcome
                    item = self.index.record(self.ir, changed, **self.args)
                    self.assertTrue(item['native_verified'])
                    self.assertFalse(item['visual_accepted'] or item['eligible_for_release_review'])
                    self.assertEqual(item['reviews'], [])
                    for version in (item['version'], accepted['version']):
                        with self.assertRaises(ValueError):
                            self.index.record(self.ir, changed, **self.args, reviewer='Fixture',
                                              decision=True, expected_version=version)
                    self.assertEqual(self.index.read()[self.ir['id']], item)

    def test_no_release_review_for_preview_public_policy_or_approximation(self):
        previews = (self.decide(dict(self.gates, L2='blocked', L3='blocked'), approximate=True),
                    self.decide(self.gates, private_rules=False), self.decide(self.gates, approximate=True))
        for state in previews:
            self.assertTrue(state['visual_accepted'])
            self.assertFalse(state['eligible_for_release_review'])
        self.assertFalse(previews[0]['native_verified'])
        self.assertFalse(previews[1]['private_rules'])

    def test_stale_history_and_non_boolean_flags_are_not_reused(self):
        accepted = self.decide(self.gates)
        for field, value in [('version', 'another'), ('accepted', 'yes'), ('reviewer', ' ')]:
            corrupted = dict(accepted, reviews=[dict(accepted['reviews'][0], **{field:value})])
            save_json(self.index.path, {self.ir['id']: corrupted})
            with self.assertRaisesRegex(ValueError, 'history'):
                self.index.record(self.ir, self.gates, **self.args)
        for key in ('playable', 'approximate', 'private_rules'):
            with self.assertRaisesRegex(ValueError, 'booleans'):
                self.index.record(self.ir, self.gates, **dict(self.args, **{key:'false'}))

    def test_policy_binds_bytes_without_disclosing_a_list_or_digest(self):
        tree = self.tmp / 'tree'
        tree.mkdir()
        text = tree / 'notes.md'
        text.write_bytes(b'First')
        rules = self.tmp / 'terms.txt'
        rules.write_bytes(b'FixtureCanary')
        receipt, scope = scoped_scan(tree, rules)
        self.assertEqual(set(receipt), {'status', 'files_scanned', 'images', 'private_rules', 'hits', 'findings'})
        self.assertEqual(receipt['status'], 'pass')
        rules.write_bytes(b'AnotherCanary')
        measured, new_scope = scoped_scan(tree, rules)
        self.assertEqual(receipt, measured)
        self.assertNotEqual(scope, new_scope)
        text.write_bytes(b'Other')
        self.assertNotEqual(scoped_scan(tree, rules)[1], new_scope)
        self.assertNotIn(scope, json.dumps(receipt))


class ReviewEntryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / 'tree'
        self.examples = self.root / 'examples/cc0-demo-vfx'
        self.name, self.other = CASES[:2]
        # Use only the historical fixtures, never another run's live evidence.
        shutil.copytree(DEMOS, self.examples, ignore=shutil.ignore_patterns('evidence'))
        provenance = self.examples / 'provenance.json'
        images = json.loads(provenance.read_bytes())['files']
        save_json(provenance, {'files': {k.replace('/preview/', '/evidence/'): v
                                         for k, v in images.items() if '/evidence/' not in k}})
        self.book = ReviewIndex(self.examples / run_all.INDEX)
        self.path = self.examples / self.name / run_all.REPORT
        self.rules = self.tmp / 'policy.txt'
        self.rules.write_bytes(b'RejectedAliasFixture')
        self.document = self.root / 'readme.md'
        self.document.write_bytes(b'First')
        self.enterContext(patch.dict(os.environ, VFX_PRIVATE_TERMS=str(self.rules)))
        for module in (run_all, review):
            self.enterContext(patch.object(module, 'EXAMPLES', self.examples))
            self.enterContext(patch.object(module, 'ROOT', self.root))
        # Shipped preview images and receipts are historical, not a reviewable release.
        # Rebuild L1 in this disposable test tree so an older Editor file count cannot
        # create a false rejection. Never modify the real evidence or decision store.
        from scripts.check_examples import check
        from verifier import gate_ir_lint, verify_runtime
        self.reports = {}
        for name in CASES:
            folder = self.examples / name
            ir = json.loads((folder / 'ir.json').read_bytes())
            (folder / 'preview').rename(folder / 'evidence')
            archive = folder / 'evidence/receipt.json'
            report = json.loads(archive.read_bytes())['recorded_report']
            archive.unlink()
            report['scope'] = run_all.FRESH_CAPTURE_SCOPE
            save_json(folder / run_all.REPORT, report)
            report['gates']['L1'] = gate_ir_lint.run(ir, folder)
            report['gates']['L1']['regenerated_project_files'] = check(name, folder)
            report['gates']['L5']['paths'] = verify_runtime.run(ir, folder)
            self.reports[name] = ir, report
        if any(report['gates']['L2'].get('godot', {}).get('status') != 'pass'
               or report['gates']['L4']['status'] != 'pass' for _, report in self.reports.values()):
            self.skipTest('Needs the shipped Godot captures and export receipts')
        save_json(self.book.path, {})
        self.refresh(self.rules)
        self.version = self.book.read()[self.name]['version']

    def refresh(self, policy, names=CASES):
        receipt, scope = scoped_scan(self.root, policy)
        self.assertEqual(receipt['status'], 'pass')
        run_all.finalize({name: self.reports[name] for name in names}, receipt, scope)

    def rejected(self, alias='Fixture'):
        old = self.book.path.read_bytes()
        with self.assertRaises(ValueError):
            review.record(self.name, alias, self.version, True)
        self.assertEqual(old, self.book.path.read_bytes())

    def test_archived_preview_is_never_a_decision_input(self):
        report = json.loads(self.path.read_bytes())
        report['scope'] = 'historical_preview'
        save_json(self.path, report)
        with self.assertRaisesRegex(ValueError, 'Preview evidence'):
            review.record(self.name, 'Fixture', self.version, True)

    def test_private_decision_and_downgrade_across_cases(self):
        approved = review.record(self.name, 'Fixture', self.version, True)
        self.assertTrue(approved['visual_accepted'])
        self.refresh(self.rules, [self.other])
        self.assertEqual(self.book.read()[self.name], approved)
        self.refresh(None, [self.other])
        item = self.book.read()[self.name]
        self.assertNotEqual(item['version'], self.version)
        self.assertFalse(item['visual_accepted'] or item['eligible_for_release_review'] or item['reviews'])
        self.refresh(None)
        self.assertNotEqual(self.version, self.book.read()[self.name]['version'])
        self.rejected()

    def test_private_review_requires_matching_rules_and_clean_alias(self):
        self.rejected('RejectedAliasFixture')
        with patch.dict(os.environ, VFX_PRIVATE_TERMS=''):
            self.rejected()
        self.rules.write_bytes(b'AnotherRule')
        self.rejected()
        self.refresh(self.rules)
        self.assertNotEqual(self.version, self.book.read()[self.name]['version'])

    def test_unchanged_file_count_does_not_hide_a_source_edit(self):
        self.document.write_bytes(b'Other')
        self.rejected()
        self.refresh(self.rules)
        self.assertNotEqual(self.version, self.book.read()[self.name]['version'])

    def test_contradictory_receipts_are_not_reviewable(self):
        original = self.path.read_bytes()
        for field in ('scan', 'paths', 'capture', 'case', 'export', 'timing'):
            with self.subTest(field=field):
                report = json.loads(original)
                g = report['gates']
                if field == 'scan':
                    g['L5']['sanitization'].update(status='fail', hits=1)
                if field == 'paths':
                    g['L5']['paths']['status'] = 'fail'
                if field == 'capture':
                    report['captures']['godot']['repetitions'] = 1
                if field == 'case':
                    report['case'] = self.other
                if field == 'export':
                    g['L4']['export_verified'] = False
                if field == 'timing':
                    report['samples_ms'][0] += 1
                save_json(self.path, report)
                self.rejected()
        self.path.write_bytes(original)
        save_json(self.examples / run_all.SCAN, dict(status='pass'))
        self.rejected()

    def test_passing_label_alone_cannot_certify_an_export(self):
        receipt = self.reports[self.name][1]['gates']['L4']
        receipt['export_verified'] = False
        self.refresh(self.rules)
        self.version = self.book.read()[self.name]['version']
        self.rejected()
        receipt['export_verified'] = True
        receipt['particle_parity']['frames'][2]['max_channel_delta'] = 2
        self.refresh(self.rules)
        self.version = self.book.read()[self.name]['version']
        self.rejected()

    def test_new_public_decision_cannot_imply_permission_to_release(self):
        self.refresh(None)
        version = self.book.read()[self.name]['version']
        with patch.dict(os.environ, VFX_PRIVATE_TERMS=''):
            state = review.record(self.name, 'Fixture', version, True)
        self.assertTrue(state['visual_accepted'])
        self.assertFalse(state['private_rules'] or state['eligible_for_release_review'])


class CaptureGuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.name = CASES[0]
        self.case = DEMOS / self.name
        self.source = self.case / 'preview/godot'
        if not (self.source / 'capture.json').is_file():
            self.skipTest('Needs a shipped Godot receipt')

    def test_timeout_disqualifies_already_written_output(self):
        def interrupted(adapter, case, out, timeout):
            if adapter is godot:
                shutil.copytree(self.source, out)
                raise TimeoutError()
            return dict(status='blocked', reason='no_editor')
        with patch.object(run_all, 'render', side_effect=interrupted):
            _, report = run_all.measure(self.case, self.tmp, 1, 0)
        gates = report['gates']
        self.assertEqual(gates['L2']['status'], 'fail')
        self.assertEqual(gates['L2']['godot']['reason'], 'watchdog_timeout')
        self.assertEqual(gates['L3']['frames'], [])
        self.assertEqual(gates['L4']['status'], 'blocked')
        self.assertFalse((self.tmp / 'evidence/godot-strip.png').exists())

    def test_godot_repeat_includes_camera_and_device_not_just_frames(self):
        def fake_launch(args, scene, log, timeout):
            if '--capture' not in args:
                return
            target = Path(args[-1])
            shutil.copytree(self.source, target, dirs_exist_ok=True)
            path = target / 'capture.json'
            raw = json.loads(path.read_bytes())
            for key in ('repeat_verified', 'image_sha256', 'ir_digest', 'shader_errors'):
                raw.pop(key, None)
            if target.name == 'repeat':
                raw['camera']['ortho_height_m'] += 1
            save_json(path, raw)
        with patch.object(godot, 'launch', side_effect=fake_launch):
            path = godot.capture(self.case / 'godot', self.tmp / 'target')
        self.assertFalse(json.loads(path.read_bytes())['repeat_verified'])

    def test_wrong_godot_profile_or_late_draws_fail_health(self):
        dest = self.tmp / 'evidence/godot'
        shutil.copytree(self.source, dest)
        path = dest / 'capture.json'
        capture = json.loads(path.read_bytes())
        capture['backend'] = '  NuLl  '
        capture['frames'][-1]['draw_calls'] = 1
        save_json(path, capture)
        health = gate_render_health.run(make(self.name), self.tmp)['godot']
        self.assertEqual(health['status'], 'fail')
        self.assertTrue({'late_draws_5000', 'no_graphics_device', 'unexpected_godot_profile'} <= set(health['issues']))

    def test_probe_integration_is_wired_to_the_offline_policy(self):
        layer = (unity.HERE / 'NativeLayerProbe.cs').read_text('utf8')
        batch = (unity.HERE / 'NativeCaseCapture.cs').read_text('utf8')
        setup = (unity.HERE / 'NativeSetupURP.cs').read_text('utf8')
        self.assertIn('NativeProbePolicy.cs', unity.SCRIPTS)
        self.assertIn('NativeProbePolicy.SimulationRoots(active, links, top)', layer)
        self.assertIn('systems[i].transform.parent', layer)
        self.assertIn('foreach (int index in roots)', layer)
        self.assertEqual(layer.count('.Simulate('), 1)
        self.assertIn('systems[index].Simulate(ms / 1000f, withChildren: true, restart: true, fixedTimeStep: true)', layer)
        entry = (unity.HERE / 'NativeShurikenCapture.cs').read_text('utf8')
        self.assertLess(entry.index('lit pixels={lit}'), entry.index('Insufficient visible particle contribution'))
        self.assertIn('lit < NativeProbePolicy.MinimumPixels', entry)
        self.assertIn('populations[ms].SequenceEqual', layer)
        self.assertIn('view.ParticleContribution(', layer)
        self.assertIn('opt.requiredVisible.Contains(ms)', layer)
        self.assertIn('NativeProbePolicy.Contributes(', setup)
        self.assertIn('NativeProbePolicy.Status(', batch)
        self.assertIn('failed |= status != "OK"', batch)
        self.assertIn('if (failed) throw', batch)
