"""End-to-end control-flow checks. Never launch editors or write to shipped evidence."""
from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator, ValidationError
from PIL import Image, PngImagePlugin

from core.adapter_base import ReviewIndex, save_json
from core.particles import compile_particles
from core.validation import SCHEMA, validate
from scripts.author_examples import make
from scripts.check_examples import CASES, check, digest, generate
from scripts.sanitize_check import scan
from verifier import gate_ir_lint, gate_render_health, run_all
from verifier.gate_perf_export import theoretical_peak


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'source'
        self.examples = self.root / 'examples/cc0-demo-vfx'
        self.name = CASES[0]
        self.case = self.examples / self.name
        self.ir = make(self.name)

    def test_schema_and_malformed_curves(self):
        Draft202012Validator.check_schema(SCHEMA)
        self.assertEqual(gate_ir_lint.run(self.ir, self.case)['status'], 'pass')
        self.ir['layers'][0]['appearance']['size'] = [[0, 1], [.8, .5], [.7, .5], [1, 0]]
        self.assertEqual(gate_ir_lint.run(self.ir, self.case)['status'], 'fail')
        self.ir['seed'] = 0
        with self.assertRaises(ValidationError):
            validate(self.ir)

    def test_failed_preflight_invalidates_prior_decisions(self):
        case = self.examples / self.name
        (case / 'evidence').mkdir(parents=True)
        save_json(case / 'evidence/report.json', {
            'case': self.name, 'status': 'pass', 'gates': {}, 'evidence_digest': 'old',
        })
        save_json(self.examples / 'review-index.json', {
            self.name: {'visual_accepted': True, 'native_verified': True, 'playable': True}
        })
        failed = {'status': 'fail', 'files_scanned': 1, 'images': 0, 'private_rules': True,
                  'hits': 1, 'findings': {'private_identifier': 1}}
        with patch.object(run_all, 'EXAMPLES', self.examples), \
                patch.object(run_all, 'CASES', (self.name,)):
            self.assertEqual(run_all._invalidate_preflight(failed), None)
        index = json.loads((self.examples / 'review-index.json').read_bytes())[self.name]
        self.assertFalse(index['visual_accepted'])
        self.assertFalse(index['native_verified'])
        self.assertEqual(json.loads((case / 'evidence/report.json').read_bytes())['status'], 'blocked')
        self.assertEqual(json.loads((self.examples / 'sanitize-report.json').read_bytes()), failed)

        a, b = self.ir['layers'][:2]
        a['sub_emitters'] = [{'layer':b['id'], 'event':'collision'}]
        with self.assertRaisesRegex(ValueError, 'collider'):
            validate(self.ir)
        a['sub_emitters'][0]['event'] = 'death'
        b['sub_emitters'] = [{'layer':a['id'], 'event':'birth'}]
        with self.assertRaisesRegex(ValueError, 'Cyclic'):
            validate(self.ir)
        a['sub_emitters'] = []
        b['renderer']['kind'] = 'mesh'
        with self.assertRaisesRegex(ValueError, 'unbound mesh'):
            validate(self.ir)

    def test_preflight_invalidates_index_before_rejecting_linked_report(self):
        case = self.examples / self.name
        evidence = case / 'evidence'
        evidence.mkdir(parents=True)
        save_json(evidence / 'report.json', {'status': 'pass'})
        save_json(self.examples / 'review-index.json', {
            self.name: {'visual_accepted': True, 'native_verified': True, 'playable': True}
        })
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        shutil.rmtree(evidence)
        try:
            evidence.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest('Directory links are unavailable')
        failed = {'status': 'fail', 'files_scanned': 1, 'images': 0, 'private_rules': True,
                  'hits': 1, 'findings': {'unsupported_file': 1}}
        with patch.object(run_all, 'EXAMPLES', self.examples), \
                patch.object(run_all, 'CASES', (self.name,)):
            with self.assertRaisesRegex(ValueError, 'escaped the examples tree|Symlink|reparse'):
                run_all._invalidate_preflight(failed)
        index = json.loads((self.examples / 'review-index.json').read_bytes())[self.name]
        self.assertFalse(index['visual_accepted'] or index['native_verified'] or index['playable'])

    def test_transparency_and_reflected_local_forward(self):
        from core.transforms import sample_shape, transparent_order
        from adapters.unity_urp.unity_yaml import reference_kind
        a, b, c = self.ir['layers'][:3]
        a['renderer'].update(priority=3000,sort_bias_m=-.75)
        b['renderer']['priority'] = 2500
        c['renderer']['priority'] = 3000
        table = transparent_order([a, b, c])
        self.assertLess(table[b['id']]['render_priority'], table[a['id']]['render_priority'])
        self.assertEqual(table[a['id']]['render_priority'], table[c['id']]['render_priority'])
        self.assertEqual(table[a['id']]['sorting_offset'], -.75)
        with self.assertRaises(ValueError):
            transparent_order([a, b, c], 0, 0)
        sh = dict(a['shape'], kind='cone', forward_z=-1, angle_deg=0)
        self.assertEqual(sample_shape(sh, .3)[1].tolist(), [0,0,-1])
        self.assertEqual(reference_kind({'fileID':1}, local_ids={1}), 'local')
        self.assertEqual(reference_kind({'fileID':2,'guid':'0'*16+'e'+'0'*15}), 'builtin_extra')
        self.assertEqual(reference_kind({'fileID':2,'guid':'a'*32}), 'missing_external')
        self.assertEqual(reference_kind({'fileID':2,'guid':'a'*32}, external_guids={'a'*32}), 'external')

    def test_missing_contract_requires_typed_evidence(self):
        self.ir['runtime_contracts'] = [dict(id='hook', layer='cinders', kind='driver',
            status='bound', binding='event_source', on_missing='block', detail='Start event')]
        for value in ({}, {'event_source': {'kind':'driver','verified':False}},
                      {'event_source': {'kind':'collider','verified':True}}):
            self.assertEqual(len(validate(self.ir, bindings=value, require_complete=False)), 1)
        self.assertEqual(validate(self.ir, bindings={'event_source':{'kind':'driver','verified':True}}), [])
        with self.assertRaisesRegex(ValueError, 'Unresolved runtime contracts'):
            compile_particles(self.ir)

    def test_procedural_box_and_hemisphere_shapes_compile(self):
        for kind in ('box', 'hemisphere'):
            with self.subTest(kind=kind):
                ir = json.loads(json.dumps(self.ir))
                layer = ir['layers'][0]
                layer['shape'].update(kind=kind, radius_m=1.0, box_size_m=[2.0, 3.0, 4.0], radius_thickness=1.0)
                layer['emission'].update(count=4)
                layer['appearance']['material'].update(pattern='flame', blend='add')
                ir['layers'] = [layer]
                result = compile_particles(ir)
                self.assertEqual(len(result['particles']), 4)
                if kind == 'box':
                    positions = [row['position'] for row in result['particles']]
                    self.assertTrue(all(-1 <= p[0] <= 1 and -1.5 <= p[1] <= 1.5 and -2 <= p[2] <= 2
                                        for p in positions))

    def test_full_peak_is_not_sample_peak_and_death_is_exclusive(self):
        self.assertEqual(theoretical_peak([dict(start=0, life=1),dict(start=1,life=1)]), 1)
        for case, count, peak in zip(CASES, (105,91), (104,91)):
            births = compile_particles(make(case))['particles']
            self.assertEqual((len(births), theoretical_peak(births)), (count, peak))

    def test_project_regeneration_detects_editor_changes_and_budget(self):
        generate(self.name, self.case)
        self.assertEqual(check(self.name, self.case), dict(godot=10, unity=19))
        (self.case / 'godot/particle_process.tres').write_text('edited', encoding='utf8')
        with self.assertRaises(ValueError):
            check(self.name, self.case)
        self.ir['layers'][0]['emission']['count'] = 50000
        with self.assertRaisesRegex(ValueError, 'budget'):
            compile_particles(self.ir)

    def test_stale_capture_and_mismatched_live_count(self):
        source = run_all.EXAMPLES / self.name / 'preview/godot'
        if not (source / 'capture.json').is_file():
            self.skipTest('No native receipt in this distribution')
        target = self.case / 'evidence/godot'
        shutil.copytree(source, target)
        data = json.loads((target / 'capture.json').read_bytes())
        data['ir_digest'] = '0'*64
        data['frames'][0]['count'] += 1
        save_json(target / 'capture.json', data)
        info = gate_render_health.run(self.ir, self.case)
        self.assertEqual(info['status'], 'fail')
        self.assertIn('missing_or_stale_receipt', info['godot']['issues'])
        self.assertIn('birth_schedule_mismatch_100', info['godot']['issues'])
        self.assertFalse((self.case / 'evidence/comparison.png').exists())

    def test_empty_engine_configuration_never_reuses_baseline(self):
        generate(self.name, self.case)
        texture = self.case / 'godot/texture.png'
        old = self.case / 'evidence/godot/capture.json'
        save_json(old, dict(status='pass'))
        sheet = self.case / 'evidence/comparison.png'
        Image.new('RGB', (64,64), 'black').save(sheet)
        save_json(self.examples / 'provenance.json', {'files':{
            path.relative_to(self.root).as_posix():digest(path) for path in (texture,sheet)}})
        with patch.object(run_all,'ROOT',self.root), patch.object(run_all,'EXAMPLES',self.examples), \
             patch.dict(os.environ, GODOT_BIN='no-such-editor', UNITY_EDITOR=''), redirect_stdout(StringIO()):
            self.assertEqual(run_all.run([self.name]), 2)
        report = json.loads((self.case / run_all.REPORT).read_bytes())
        self.assertEqual((self.case / 'evidence' / report['index']).resolve(), (self.examples / run_all.INDEX).resolve())
        self.assertEqual(report['gates']['L2']['godot']['status'], 'blocked')
        self.assertEqual(report['gates']['L4']['status'], 'blocked')
        self.assertEqual(report['gates']['L5']['status'], 'pass')
        self.assertFalse(sheet.exists())
        state = ReviewIndex(self.examples / run_all.INDEX).read()[self.name]
        self.assertFalse(state['playable'] or state['visual_accepted'] or state['native_verified'])
        self.assertEqual(scan(self.root), json.loads((self.examples / run_all.SCAN).read_bytes()))

    def test_private_metadata_and_trailing_bytes_are_rejected(self):
        image = self.case / 'godot/texture.png'
        image.parent.mkdir(parents=True)
        meta = PngImagePlugin.PngInfo()
        meta.add_text('Description','hidden metadata')
        for with_meta in (True,False):
            Image.new('RGB',(32,32),'white').save(image, pnginfo=meta if with_meta else None)
            if not with_meta:
                with image.open('ab') as f:
                    f.write(b'extra bytes')
            save_json(self.examples / 'provenance.json', {'files':{
                image.relative_to(self.root).as_posix():digest(image)}})
            self.assertIn('invalid_image', scan(self.root)['findings'])

    def test_review_compares_and_swaps_version(self):
        book = ReviewIndex(self.root / 'decisions.json')
        args = dict(playable=True, approximate=True, evidence_hash='evidence')
        states = dict(L1='pass',L2='blocked',L3='blocked',L4='pass',L5='pass')
        record = book.record(self.ir,states,**args)
        with self.assertRaises(ValueError):
            book.record(self.ir,states,reviewer='Tester',decision=True,expected_version='stale',**args)
        accepted = book.record(self.ir,states,reviewer='Tester',decision=True,
                               expected_version=record['version'],**args)
        self.assertTrue(accepted['visual_accepted'])
        self.assertFalse(accepted['native_verified'])
        changed = book.record(self.ir,dict(states,L4='fail'),**args)
        self.assertFalse(changed['visual_accepted'])
        with self.assertRaises(ValueError):
            book.record(self.ir,states,reviewer='Tester',decision=True,playable=True,approximate=True)

    def test_timeout_is_not_a_missing_editor(self):
        def timeout():
            raise TimeoutError('Do not publish this message')
        self.assertEqual(run_all.guarded(timeout), dict(status='fail', reason='watchdog_timeout'))
        self.assertEqual(run_all.status(['pass','blocked','fail']), 'fail')


if __name__ == '__main__':
    unittest.main()
