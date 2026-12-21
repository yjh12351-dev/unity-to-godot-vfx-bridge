"""Record a named human decision only for the exact evidence already inspected."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile

from core.adapter_base import ReviewIndex, SAMPLES, fingerprint
from scripts.check_examples import CASES, SAMPLES as EXAMPLES, ROOT, check
from scripts.sanitize_check import scoped_scan
from verifier import gate_ir_lint, gate_perf_export, gate_visual_align, verify_runtime
from verifier.run_all import FRESH_CAPTURE_SCOPE, INDEX, REPORT, SCAN, evidence_identity, status


def _close_equal(a, b, *, rel_tol=1e-9, abs_tol=1e-12) -> bool:
    """Compare nested verification dicts while tolerating 1-ULP cross-CPU/BLAS float drift."""
    if type(a) is bool or type(b) is bool:
        return a is b
    if isinstance(a, float) or isinstance(b, float):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return math.isclose(float(a), float(b), rel_tol=rel_tol, abs_tol=abs_tol)
        return False
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        return all(_close_equal(a[k], b[k], rel_tol=rel_tol, abs_tol=abs_tol) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_close_equal(x, y, rel_tol=rel_tol, abs_tol=abs_tol) for x, y in zip(a, b))
    return a == b


def _strip_float_digest(entry: dict) -> dict:
    """Drop the float-sensitive summary hash; raw PNG bytes are already locked by image_sha256."""
    return {k: v for k, v in entry.items() if k != 'digest'}


def record(name, reviewer, version, approved, private_terms=None):
    if name not in CASES or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{1,31}', reviewer):
        raise ValueError('Use a public reviewer alias and a supported case')
    directory = EXAMPLES / name
    ir = json.loads((directory / 'ir.json').read_bytes())
    index = ReviewIndex(EXAMPLES / INDEX)
    current = index.read()[name]
    report = json.loads((directory / REPORT).read_bytes())
    if report.get('scope') != FRESH_CAPTURE_SCOPE:
        raise ValueError('Preview evidence is not reviewable; run fresh verification first')
    gates = report['gates']
    states = {k: v['status'] for k, v in gates.items()}
    receipt = gates['L5']['sanitization']
    if (set(states) != {'L1', 'L2', 'L3', 'L4', 'L5'} or not current['playable']
            or version != current['version'] or states != current['gates']
            or report['case'] != name or report['status'] != status(states.values())
            or report['samples_ms'] != list(SAMPLES)
            or states['L2'] != status(gates['L2'][e]['status'] for e in ('godot', 'unity'))
            or (states['L2'] != 'pass' and states['L3'] != 'blocked')
            or current['approximate'] != (states['L3'] != 'pass' or gates['L1'].get('approximations', 0) > 0)
            or gates['L1']['ir_digest'] != fingerprint(ir) or states['L5'] != 'pass'
            or states['L1'] != 'pass' or gates['L2']['godot']['status'] != 'pass'
            or gates['L5']['paths']['status'] != 'pass' or receipt['status'] != 'pass'
            or receipt['hits'] != 0 or receipt['findings'] or current['private_rules'] != receipt['private_rules']
            or json.loads((EXAMPLES / SCAN).read_bytes()) != receipt):
        raise ValueError('This version is not reviewable')
    rules = private_terms or os.environ.get('VFX_PRIVATE_TERMS')
    if receipt['private_rules'] != bool(rules):
        raise ValueError('Use the same scan policy as the measured version')
    rules = Path(rules) if rules else None
    observed, scope = scoped_scan(ROOT, rules)
    identity = evidence_identity(report, scope)
    if (observed != receipt or report['evidence_digest'] != identity or current['evidence'] != identity):
        raise ValueError('Report, source tree or scan policy changed; rerun verification')
    observed_lint = gate_ir_lint.run(ir, directory)
    observed_lint['regenerated_project_files'] = check(name, directory)
    if (observed_lint != gates['L1'] or
            verify_runtime.run(ir, directory) != gates['L5']['paths']):
        raise ValueError('Project or relocation receipt changed; rerun verification')
    if approved and not gate_perf_export.consistent(gates['L4'], ir, directory):
        raise ValueError('The export or performance evidence is inconsistent')
    with tempfile.TemporaryDirectory(prefix='review-') as tmp:
        root = Path(tmp)
        for engine in ('godot', 'unity'):
            if gates['L2'][engine]['status'] == 'pass':
                if report['captures'][engine] != dict(status='pass', repetitions=2):
                    raise ValueError('Two successful captures are required')
                shutil.copytree(directory / 'evidence' / engine, root / 'evidence' / engine)
        measured = gate_visual_align.run(ir, root)
        for engine in ('godot', 'unity'):
            stored = gates['L2'][engine]
            if stored['status'] == 'pass' and (
                    measured[engine]['status'] != 'pass'
                    or not _close_equal(_strip_float_digest(measured[engine]), _strip_float_digest(stored))):
                raise ValueError('Capture changed; rerun verification')
        if (measured['health_thresholds'] != gates['L2']['thresholds'] or
                measured['thresholds'] != gates['L3']['thresholds'] or
                measured['min_extent_m'] != gates['L3']['min_extent_m'] or
                not _close_equal(measured['comparison']['frames'], gates['L3']['frames']) or
                measured['comparison']['status'] != states['L3']):
            raise ValueError('Comparison changed; rerun verification')
        # Test the proposed decision in a disposable tree first. This also rejects
        # any reviewer alias that would make the actual source scan fail.
        proposal = root / 'proposal'
        shutil.copytree(ROOT, proposal)
        candidate = ReviewIndex(proposal / EXAMPLES.relative_to(ROOT) / INDEX)
        kwargs = dict(playable=True, approximate=current['approximate'], evidence_hash=identity,
                      reviewer=reviewer, decision=approved, expected_version=version,
                      private_rules=receipt['private_rules'])
        candidate.record(ir, states, **kwargs)
        if scoped_scan(proposal, rules) != (receipt, scope):
            raise ValueError('The proposed decision does not satisfy the original scan policy')
    if (scoped_scan(ROOT, rules) != (receipt, scope) or json.loads((directory / REPORT).read_bytes()) != report
            or json.loads((EXAMPLES / SCAN).read_bytes()) != receipt or index.read()[name] != current):
        raise ValueError('The evidence changed during review')
    return index.record(ir, states, **kwargs)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--case', required=True, choices=CASES)
    cli.add_argument('--reviewer', required=True, help='Public alias; never personal contact information')
    cli.add_argument('--version', required=True, help='Exact review-index version you reviewed')
    cli.add_argument('--decision', required=True, choices=('accept', 'reject'))
    cli.add_argument('--private-terms', type=Path, help='Same external policy used for the capture')
    a = cli.parse_args()
    item = record(a.case, a.reviewer, a.version, a.decision == 'accept', a.private_terms)
    print(json.dumps({k: item[k] for k in ('version', 'visual_accepted', 'native_verified',
                                          'eligible_for_release_review')}))


if __name__ == '__main__':
    main()
