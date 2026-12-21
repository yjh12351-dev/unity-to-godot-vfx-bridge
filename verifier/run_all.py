"""Re-render the authored short effects and record measured, versioned evidence."""
from __future__ import annotations

import argparse
from itertools import islice
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from adapters.godot4 import parser_emitter as godot
from adapters.unity_urp import parser_emitter as unity
from adapters.unity_urp.unity_assets import safe_path
from core.adapter_base import ReviewIndex, SAMPLES, fingerprint, save_json
from scripts.check_examples import ROOT, CASES, SAMPLES as EXAMPLES, check, digest
from scripts.sanitize_check import scan, scoped_scan
from verifier import auto_refine_loop, gate_ir_lint, gate_perf_export, gate_visual_align, verify_runtime

ENGINES = (godot, unity)
REPORT = 'evidence/report.json'
SCAN = 'sanitize-report.json'
INDEX = 'review-index.json'
FRESH_CAPTURE_SCOPE = 'fresh_captures_from_configured_engines'


def _release_destination(path):
    """Return a writable public evidence path after rejecting links and escapes."""
    target = safe_path(path)
    root = safe_path(EXAMPLES)
    if target != root and root not in target.parents:
        raise ValueError('Release evidence path escaped the examples tree')
    target.parent.mkdir(parents=True, exist_ok=True)
    probe = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
            probe = Path(handle.name)
            handle.write(b'')
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        if probe is not None:
            probe.unlink(missing_ok=True)
    return target


def _save_release_json(path, obj):
    return save_json(_release_destination(path), obj)


def status(states):
    states = set(states)
    if 'fail' in states:
        return 'fail'
    return 'pass' if states == {'pass'} else 'blocked'


def guarded(func, *args):
    try:
        return func(*args)
    except TimeoutError:
        return dict(status='fail', reason='watchdog_timeout')
    except (OSError, ValueError, RuntimeError, ArithmeticError, LookupError, subprocess.SubprocessError) as exc:
        # Private paths, command lines and editor messages never enter public evidence.
        return dict(status='fail', reason=type(exc).__name__)


def render(adapter, case, dest, timeout):
    if adapter is godot and not shutil.which(os.environ.get('GODOT_BIN', 'godot')):
        return dict(status='blocked', reason='godot_executable_unavailable')
    if adapter is unity and not Path(os.environ.get('UNITY_EDITOR', '')).is_file():
        return dict(status='blocked', reason='licensed_unity_editor_not_configured')
    ir = json.loads((case / 'ir.json').read_bytes())
    if 'source' in ir:
        if adapter is godot:
            from adapters.godot4.native_capture import capture_native
            capture_native(case / 'godot', dest, timeout)
        else:
            unity.capture_shuriken(case / 'unity', dest, ir, timeout)
    else:
        adapter.capture(case / adapter.name, dest, timeout)
    return dict(status='pass', repetitions=2)


def try_gain(ir, scene, work, timeout, limit, comparison):
    """Trial a single linear-light factor. No source edit or automatic acceptance."""
    def recapture(factor, value):
        trial = work.parent / ('trial-' + str(value))
        project = trial / 'godot'
        shutil.copytree(scene, project)
        shutil.copytree(work / 'evidence/unity', trial / 'evidence/unity')
        shader = project / 'light.gdshader'
        text = shader.read_text('utf8')
        assignment = 'ALBEDO = tint.rgb'
        if factor != 'linear_gain' or text.count(assignment) != 1:
            raise ValueError('Not a supported shader')
        shader.write_text(text.replace(assignment, f'ALBEDO = {value:.6f} * tint.rgb'), encoding='utf8')
        godot.capture(project, trial / 'evidence/godot', timeout)
        return trial

    ratios = [r['energy_ratio'] for r in comparison['frames'] if 'energy_ratio' in r]
    sign = 1 if sum(ratios) < len(ratios) else -1
    steps = (.05, .10, .15, .20, -.05, -.10, -.15, -.20)
    values = islice((1 + sign * step for step in steps), limit)
    return auto_refine_loop.run(ir, work, factor='linear_gain', values=values,
                                capture=recapture, max_trials=limit)


def measure(case, work, timeout, refine):
    name = case.name
    ir = json.loads((case / 'ir.json').read_bytes())
    report = dict(case=name, samples_ms=list(SAMPLES), scope=FRESH_CAPTURE_SCOPE,
                  index='../../' + INDEX, captures={}, gates={})
    gates = report['gates']
    gates['L1'] = gate_ir_lint.run(ir, case)
    if gates['L1']['status'] == 'pass':
        try:
            gates['L1']['regenerated_project_files'] = check(name, case)
        except (OSError, ValueError, KeyError):
            gates['L1'].update(status='fail', reason='authored_project_mismatch')
    paths = verify_runtime.run(ir, case)
    gates['L5'] = dict(paths=paths, status='blocked')
    if gates['L1']['status'] != 'pass' or paths['status'] != 'pass':
        for k in ('L2', 'L3', 'L4'):
            gates[k] = dict(status='blocked', reason='invalid_source')
        return ir, report
    for engine in ENGINES:
        out = work / 'evidence' / engine.name
        info = guarded(render, engine, case, out, timeout)
        if info['status'] == 'pass' and (info.get('repetitions') != 2 or not (out / 'capture.json').is_file()):
            info = dict(status='fail', reason='incomplete_capture')
        report['captures'][engine.name] = info
        if info['status'] != 'pass' and out.exists():
            # A timed-out or failed capture cannot contribute even a complete-looking pair.
            shutil.rmtree(out)
    visual = gate_visual_align.run(ir, work)
    engines = {e.name: visual[e.name] for e in ENGINES}
    for key, info in report['captures'].items():
        if info['status'] != 'pass':
            engines[key].update(info)
    health = status(e['status'] for e in engines.values())
    gates['L2'] = dict(status=health, thresholds=visual['health_thresholds'], **engines)
    compare = visual['comparison']
    gates['L3'] = dict(**compare, thresholds=visual['thresholds'], min_extent_m=visual['min_extent_m'])
    if 'comparison_image' in visual:
        gates['L3']['image'] = visual['comparison_image']
    if health != 'pass':
        visual['status'] = health
        gates['L3']['status'] = 'blocked'
        gates['L3'].pop('image', None)
        gates['L3']['reason'] = 'both_healthy_captures_required'
        auto_refine_loop.write_diagnosis(visual, work)
    elif 'source' not in ir and compare['status'] == 'fail' and refine and auto_refine_loop.diagnose(visual)['category'] == 'rendering':
        try_gain(ir, case / 'godot', work, timeout, refine, compare)
    if engines['godot']['status'] == 'pass':
        shutil.copytree(case / 'godot', work / 'godot')
        gates['L4'] = guarded(gate_perf_export.run, ir, work, timeout)
    else:
        gates['L4'] = dict(status='blocked', reason='healthy_godot_required')
    return ir, report


def _stage_evidence(case, work, report, candidate, files):
    """Only admit pictures from this run's verified native outputs and derived sheets."""
    prefix = (case / 'evidence').relative_to(ROOT)
    staged = work / 'evidence'
    approved = set()
    if not staged.is_dir():
        save_json(candidate / 'refine_diagnosis.json', dict(status='blocked', category='invalid_source', trials=[]))
    else:
        health = report['gates']['L2']
        for engine in ENGINES:
            key = engine.name
            if health[key]['status'] != 'pass':
                continue
            (candidate / key).mkdir(exist_ok=True)
            receipt = candidate / key / 'capture.json'
            shutil.copyfile(staged / key / 'capture.json', receipt)
            hashes = json.loads(receipt.read_bytes())['image_sha256']
            for ms in SAMPLES:
                frame = Path(key) / f'{ms}.png'
                shutil.copyfile(staged / frame, candidate / frame)
                actual = digest(candidate / frame)
                if hashes[str(ms)] != actual:
                    raise ValueError('Native images changed before publication')
                files[(prefix / frame).as_posix()] = actual
        if health['godot']['status'] == 'pass':
            approved.add('godot-strip.png')
        if health['status'] == 'pass':
            approved.add('comparison.png')
        shutil.copyfile(staged / 'refine_diagnosis.json', candidate / 'refine_diagnosis.json')
    # Retain older raw captures on blocked runs, never stale derived sheets.
    for filename in ('comparison.png', 'godot-strip.png'):
        target = candidate / filename
        name = (prefix / filename).as_posix()
        if filename in approved:
            shutil.copyfile(staged / filename, target)
            files[name] = digest(target)
        else:
            target.unlink(missing_ok=True)
            files.pop(name, None)


def publish(case, work, report, manifest, manifest_path=None):
    """Prepare a whole case on its destination volume before changing live evidence."""
    output = case / 'evidence'
    files = manifest['files'].copy()
    transaction = Path(tempfile.mkdtemp(prefix='.evidence-', dir=case))
    candidate = transaction / 'new'
    backup = transaction / 'previous'
    try:
        # Preflight excludes links. Preserve unowned files and inactive engines.
        existing = output.exists()
        if existing:
            shutil.copytree(output, candidate)
        else:
            candidate.mkdir()
        _stage_evidence(case, work, report, candidate, files)
        # The previous report must never describe newly published captures.
        save_json(candidate / 'report.json', dict(status='blocked'))
        installed = False
        if existing:
            os.replace(output, backup)
        try:
            os.replace(candidate, output)
            installed = True
            if manifest_path is not None:
                save_json(manifest_path, dict(manifest, files=files))
        except BaseException:
            if installed:
                os.replace(output, candidate)
            if existing:
                os.replace(backup, output)
            raise
        manifest['files'] = files
        if existing:
            shutil.rmtree(backup)
    finally:
        # Never discard the only original if a restore itself failed.
        if candidate.exists():
            shutil.rmtree(candidate)
        if not backup.exists():
            transaction.rmdir()


def evidence_identity(report, scope):
    """Bind the report including all gates, repetitions and the original scan context."""
    payload = {k: v for k, v in report.items() if k != 'evidence_digest'}
    return fingerprint([payload, scope])


def finalize(reports, scan_result, scope):
    index = ReviewIndex(EXAMPLES / INDEX)
    for name, (ir, report) in reports.items():
        gates = report['gates']
        last = gates['L5']
        last.update(sanitization=scan_result, status=status([last['paths']['status'], scan_result['status']]))
        states = {k: v['status'] for k, v in gates.items()}
        report['status'] = status(states.values())
        playable = gates['L2'].get('godot', {}).get('status') == 'pass'
        identity = evidence_identity(report, scope) if playable else None
        report['evidence_digest'] = identity
        if ir.get('id') == name and gates['L1']['status'] == 'pass':
            index.record(ir, states, playable=playable, approximate=playable and (states['L3'] != 'pass' or
                         gates['L1'].get('approximations', 0) > 0),
                         evidence_hash=identity, private_rules=scan_result.get('private_rules') is True)
        else:
            # Invalidate this slot even if malformed input no longer has its old identifier.
            index.record(dict(id=name, runtime_contracts=[]), states, playable=False, approximate=False)
        _save_release_json(EXAMPLES / name / REPORT, report)

    # A single-case run can change the shared policy or inventory. Never leave a
    # different case's old acceptance active against a new scan or changed report.
    for name, item in index.read().items():
        if name in reports or name not in CASES or not item.get('playable'):
            continue
        try:
            prior = json.loads((EXAMPLES / name / REPORT).read_bytes())
            same = (prior['case'] == name and prior['gates']['L5']['sanitization'] == scan_result
                    and prior['evidence_digest'] == item['evidence'] == evidence_identity(prior, scope))
        except (OSError, TypeError, ValueError, KeyError):
            same = False
        if not same:
            index.invalidate(name)
    _save_release_json(EXAMPLES / SCAN, scan_result)


def _invalidate_preflight(scan_result):
    """Retire every prior decision when the release tree fails preflight."""
    index_target = _release_destination(EXAMPLES / INDEX)
    index = ReviewIndex(index_target)
    blocked = {key: dict(status='blocked', reason='sanitization_preflight')
               for key in ('L1', 'L2', 'L3', 'L4', 'L5')}
    # Invalidate the complete index before checking or writing individual
    # reports. A linked or unwritable report cannot leave another case accepted.
    for name in CASES:
        index.invalidate(name)
    _release_destination(EXAMPLES / SCAN)
    for name in CASES:
        _release_destination(EXAMPLES / name / REPORT)
    for name in CASES:
        _save_release_json(EXAMPLES / name / REPORT,
                           dict(case=name, status='blocked', gates=blocked, evidence_digest=None))
    _save_release_json(EXAMPLES / SCAN, scan_result)


def run(names, timeout=300, refine=0, private=None):
    initial = scan(ROOT, private)
    if initial['status'] != 'pass':
        _invalidate_preflight(initial)
        print(json.dumps({'preflight': initial}))
        return 1
    names = tuple(names)
    if any(name not in CASES for name in names):
        raise ValueError('Only the authored demos can publish evidence')
    manifest_path = EXAMPLES / 'provenance.json'
    manifest = json.loads(manifest_path.read_bytes())
    reports = {}
    publishing = False
    try:
        for name in names:
            case = EXAMPLES / name
            with tempfile.TemporaryDirectory(prefix='bridge-run-') as tmp:
                work = Path(tmp) / 'baseline'
                try:
                    ir, report = measure(case, work, timeout, refine)
                    publishing = True
                    publish(case, work, report, manifest, manifest_path)
                except (OSError, ValueError, TypeError, RuntimeError, LookupError, ArithmeticError) as exc:
                    report = dict(case=name, gates={k: dict(status='blocked') for k in ('L2','L3','L4')})
                    report['gates']['L1'] = dict(status='fail', reason=type(exc).__name__)
                    report['gates']['L5'] = dict(paths=dict(status='fail', reason='incomplete_run'))
                    ir = {}
                reports[name] = ir, report
        result = _finish(reports, private)
    except BaseException:
        if not publishing and not reports:
            raise
        # A changed shared inventory may also retire decisions for other cases.
        index = ReviewIndex(EXAMPLES / INDEX)
        for name, item in index.read().items():
            if name in CASES and item.get('playable'):
                index.invalidate(name)
        raise
    for name, (_, report) in reports.items():
        print(json.dumps(dict(case=name, status=report['status'],
                              gates={k: v['status'] for k,v in report['gates'].items()})))
    print(json.dumps(result))
    return {'pass': 0, 'fail': 1, 'blocked': 2}[status(r['status'] for _,r in reports.values())]


def _finish(reports, private):
    # Include the reports themselves in the final file count. Converge only if
    # the exact published tree passes the same scan as the recorded result.
    # Create report destinations before scanning. Never invalidate a human
    # decision with a temporary, unmeasured status while counting new files.
    for name in reports:
        target = EXAMPLES / name / REPORT
        if not target.exists():
            _save_release_json(target, dict(status='blocked'))
    for filename in (INDEX, SCAN):
        if not (EXAMPLES / filename).exists():
            _save_release_json(EXAMPLES / filename, {})
    snapshot = scoped_scan(ROOT, private)
    for _ in range(3):
        finalize(reports, *snapshot)
        result, scope = scoped_scan(ROOT, private)
        if (result, scope) == snapshot:
            return result
        snapshot = result, scope
    raise RuntimeError('Unstable release tree')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', choices=(*CASES, 'all'), required=True)
    parser.add_argument('--timeout', type=float, default=300, help='Seconds per editor/import/export process')
    parser.add_argument('--refine', type=int, default=4, choices=range(9), help='Maximum linear gain trials')
    parser.add_argument('--private-terms', type=Path, default=os.environ.get('VFX_PRIVATE_TERMS'))
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error('Timeout must be positive and finite')
    return run(CASES if args.case == 'all' else [args.case], args.timeout, args.refine, args.private_terms)


if __name__ == '__main__':
    raise SystemExit(main())
