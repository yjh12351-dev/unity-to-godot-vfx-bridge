"""Synthetic capture fixtures stay inside a temporary directory for each test."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.adapter_base import SAMPLES, save_json
from verifier import auto_refine_loop as refine
from verifier import gate_render_health as health
from verifier import gate_visual_align as align


class VisualTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.case = self.root / 'baseline'
        self.evidence = self.case / 'evidence'
        emission = dict(start_s=0, span_s=1, lifetime_s=1)
        camera = dict(pixels=48, ortho_height_m=4, position_m=[0, 0, 6],
                      up=[0, 1, 0], target_m=[0, 0, 0])
        self.ir = dict(id='Test', seed=23, window_s=5.1, camera=camera,
                       layers=[dict(id=k, emission=emission) for k in ('outer', 'core')])

    @staticmethod
    def image(path, color=(180, 100, 40), box=(12, 12, 35, 35)):
        image = Image.new('RGB', (48, 48))
        if color:
            ImageDraw.Draw(image).rectangle(box, fill=color)
        image.save(path)

    def capture(self, engine, case=None):
        folder = (case or self.case) / 'evidence' / engine
        folder.mkdir(parents=True, exist_ok=True)
        data = dict(engine=engine, version='test', backend='fixture', seed=23.0,
                    window_s=5.1, camera=self.ir['camera'], shader_errors=0, frames=[])
        data['repeat_verified'] = True
        if engine == 'unity':
            data['self_check_lit'] = 80
        for ms in SAMPLES:
            live = ms < 2800
            box = [-1, -1, 0, 1, 1, 0] if live else None
            layers = dict(outer=box, core=[-.5, -.5, 0, .5, .5, 0]) if live else {}
            data['frames'].append(dict(ms=ms, count=2 if live else 0, aabb=box,
                                       draw_calls=len(layers), layers=layers))
            self.image(folder / f'{ms}.png', (180, 100, 40) if live else None)
        save_json(folder / 'capture.json', data)
        return data

    def test_blocked_with_independent_health_and_strip(self):
        self.assertEqual(align.run(self.ir, self.case)['godot']['status'], 'blocked')
        self.capture('godot')
        for gate in (health, align):
            report = gate.run(self.ir, self.case)
            self.assertEqual(report['status'], 'blocked')
            self.assertEqual(report['godot']['status'], 'pass')
            self.assertEqual(report['unity']['status'], 'blocked')
        self.assertTrue((self.evidence / 'godot-strip.png').is_file())
        self.assertFalse((self.evidence / 'comparison.png').exists())
        self.assertEqual(json.loads((self.evidence / 'refine_diagnosis.json').read_bytes())['category'],
                         'missing_input')
        self.image(self.evidence / 'godot/600.png', None)
        result = align.run(self.ir, self.case)
        self.assertEqual((result['status'], result['godot']['status']), ('fail', 'fail'))
        self.assertIn('black_frame_600', result['godot']['issues'])

    def test_receipt_checks(self):
        self.capture('unity')
        for change, issue in [({'engine': 'unity'}, 'invalid_engine_metadata'),
                              ({'camera': {}}, 'camera_mismatch'), ({'seed': 42}, 'seed_mismatch'),
                              ({'window_s': 4}, 'window_mismatch'), ({'shader_errors': 1}, 'shader_errors'),
                              ({'repeat_verified': False}, 'nondeterministic_repeat'),
                              ({'image_sha256': {}}, 'hash_mismatch_100'),
                              ({'frames': []}, 'incomplete_sampling')]:
            with self.subTest(issue=issue):
                receipt = self.capture('godot')
                receipt.update(change)
                save_json(self.evidence / 'godot/capture.json', receipt)
                report = health.run(self.ir, self.case)
                self.assertEqual(report['status'], 'fail')
                self.assertIn(issue, report['godot']['issues'])
        receipt = self.capture('godot')
        del receipt['repeat_verified']
        receipt['frames'][0]['count'] = 0
        receipt['frames'][5]['count'] = 1
        receipt['frames'][6]['aabb'] = [0] * 6
        receipt['frames'][1]['layers']['core'][0] = -2
        save_json(self.evidence / 'godot/capture.json', receipt)
        issues = health.run(self.ir, self.case)['godot']['issues']
        self.assertTrue({'repeat_unverified', 'unexpected_lifetime_window_100',
                         'unexpected_lifetime_window_2800', 'late_geometry_5000',
                         'inconsistent_layer_bounds_300'} <= set(issues))

    def test_unity_needs_urp_and_repeat(self):
        self.capture('godot')
        data = self.capture('unity')
        data.pop('repeat_verified')
        data['self_check_lit'] = 49
        save_json(self.evidence / 'unity/capture.json', data)
        report = align.run(self.ir, self.case)
        self.assertEqual(report['status'], 'fail')
        self.assertIn('repeat_unverified', report['unity']['issues'])
        self.assertIn('urp_self_check', report['unity']['issues'])
        self.assertFalse((self.evidence / 'comparison.png').exists())

    def test_invalid_simulation_window(self):
        self.ir['window_s'] = 4
        for engine in ('godot', 'unity'):
            receipt = self.capture(engine)
            receipt['window_s'] = 4
            save_json(self.evidence / engine / 'capture.json', receipt)
        self.assertIn('invalid_sample_window', health.run(self.ir, self.case)['godot']['issues'])

    def test_invalid_images_and_stale_comparison(self):
        self.capture('godot')
        self.capture('unity')
        health.run(self.ir, self.case)
        folder = self.evidence / 'unity'
        self.image(folder / '100.png', (255, 0, 255))
        self.image(folder / '300.png', (5, 5, 5))
        (folder / '600.png').unlink()
        (folder / '1000.png').write_bytes(b'invalid')
        Image.new('RGB', (3, 4)).save(folder / '1600.png')
        for ms in (2800, 5000):
            self.image(folder / f'{ms}.png')
        report = align.run(self.ir, self.case)
        self.assertEqual(report['status'], 'fail')
        self.assertFalse((self.evidence / 'comparison.png').exists())
        self.assertEqual(report['unity']['issues'], ['pink_output_100', 'black_frame_300',
                         'missing_image_600', 'invalid_image_1000', 'invalid_dimensions_1600',
                         'late_residue_2800', 'late_residue_5000'])
        (folder / 'capture.json').write_bytes(b'[')
        self.assertEqual(align.run(self.ir, self.case)['unity']['status'], 'fail')

    def test_identical_planar_layers_and_empty_tails(self):
        self.capture('godot')
        self.capture('unity')
        report = align.run(self.ir, self.case)
        self.assertEqual(report['status'], 'pass')
        self.assertEqual(report['unity']['stability'], 'repeat')
        frames = report['comparison']['frames']
        self.assertEqual([r['ms'] for r in frames], list(SAMPLES))
        self.assertEqual(frames[0]['layers']['core']['aabb_iou'], 1)
        self.assertEqual(frames[0]['centroid_error'], 0)
        self.assertEqual(frames[0]['energy_ratio'], 1)
        self.assertTrue(all(row['aabb_iou'] is None and row['mask_iou'] is None for row in frames[-2:]))
        with Image.open(self.evidence / 'godot-strip.png') as single, Image.open(self.evidence / 'comparison.png') as pair:
            self.assertGreater(pair.height, single.height)
        json.dumps(report, allow_nan=False)

    def test_layer_mismatch_with_unchanged_total(self):
        self.capture('godot')
        receipt = self.capture('unity')
        receipt['frames'][1]['layers'].pop('core')
        receipt['frames'][2]['layers']['core'][3] = -.2
        receipt['frames'][3]['count'] += 1
        save_json(self.evidence / 'unity/capture.json', receipt)
        report = align.run(self.ir, self.case)
        self.assertEqual(report['status'], 'fail')
        self.assertEqual(report['worst_ms'], 600)
        frames = report['comparison']['frames']
        self.assertIn('missing_layers', frames[1]['issues'])
        self.assertIn('layer/core/size_error', frames[2]['issues'])
        self.assertIn('layer/core/aabb_iou', frames[2]['issues'])
        self.assertIn('count_delta', frames[3]['issues'])
        self.assertEqual(frames[2]['aabb_iou'], 1)

    def test_pixel_regression_in_one_sample(self):
        self.capture('unity')
        self.capture('godot')
        self.image(self.evidence / 'godot/1600.png', (20, 40, 200), (1, 1, 15, 15))
        report = align.run(self.ir, self.case)
        self.assertEqual(report['worst_ms'], 1600)
        self.assertTrue({'mask_iou', 'centroid_error', 'coverage_error', 'color_error', 'energy_error'}
                        <= set(report['comparison']['frames'][4]['issues']))

    def test_refine_is_bounded_isolated_and_monotone(self):
        self.capture('unity')
        self.capture('godot')
        self.image(self.evidence / 'godot/600.png', (50, 100, 40))
        calls = []

        def capture(key, value):
            calls.append((key, value))
            case = self.root / str(value)
            self.capture('godot', case)
            self.capture('unity', case)
            if value == 1:
                self.image(case / 'evidence/godot/600.png', (50, 100, 40))
            if value == 2:
                self.image(case / 'evidence/godot/300.png', (160, 100, 40))
            if value == 3:
                self.image(case / 'evidence/unity/600.png', (150, 100, 40))
            if value == 4:
                self.image(case / 'evidence/godot/600.png', (130, 100, 40))
            return case

        result = refine.run(self.ir, self.case, factor='red_gain', values=range(1, 10), capture=capture)
        self.assertEqual(calls, [('red_gain', x) for x in range(1, 5)])
        self.assertEqual([r['decision'] for r in result['trials']],
                         ['no_improvement', 'regression', 'changed_reference', 'accepted'])
        self.assertEqual(result['selected_value'], 4)
        self.assertLess(result['selected_score'], result['baseline_score'])
        self.assertEqual(json.loads((self.evidence / 'refine_diagnosis.json').read_bytes()), result)
        self.assertEqual(align.run(self.ir, self.case)['status'], 'fail')
        with self.assertRaises(ValueError):
            refine.run(self.ir, self.case, max_trials=refine.MAX_TRIALS + 1)
        with self.assertRaises(ValueError):
            refine.run(self.ir, self.case, factor='gain', capture=capture, values=[(1, 2)])

    def test_unity_failed_repeat_cannot_use_seed_fallback(self):
        self.capture('godot')
        data = self.capture('unity')
        data['repeat_verified'] = False
        save_json(self.evidence / 'unity/capture.json', data)
        report = align.run(self.ir, self.case)
        self.assertEqual(report['status'], 'fail')
        self.assertIn('nondeterministic_repeat', report['unity']['issues'])
        self.assertFalse((self.evidence / 'comparison.png').exists())

    def test_refine_stops_on_first_pass_after_timeout(self):
        self.capture('unity')
        self.capture('godot')
        self.image(self.evidence / 'godot/300.png', (40, 100, 40))

        def capture(key, value):
            if value == 1:
                raise TimeoutError()
            self.assertEqual(value, 2)
            case = self.root / 'candidate'
            self.capture('godot', case)
            self.capture('unity', case)
            return case

        result = refine.run(self.ir, self.case, factor='gain', values=[1, 2, 3], capture=capture)
        self.assertEqual(result['selected_status'], 'pass')
        self.assertEqual([r['decision'] for r in result['trials']], ['capture_failed', 'accepted'])

    def test_no_trials_without_evidence_or_after_pass(self):
        for engine in ('godot', 'unity'):
            self.capture(engine)
            report = refine.run(self.ir, self.case, factor='gain', values=[1], capture=self.fail)
            self.assertEqual(report['trials'], [])


if __name__ == '__main__':
    unittest.main()
