"""Bounded, single-factor trials on isolated captures. Never edit the source case."""
from __future__ import annotations

from itertools import islice
import math
from pathlib import Path
import subprocess

from core.adapter_base import save_json

MAX_TRIALS = 8
EPSILON = 1e-9


def diagnose(report: dict) -> dict:
    comparison = report['comparison']
    metric = comparison.get('worst_metric', '')
    if report['status'] == 'blocked':
        category, action = 'missing_input', 'Capture the missing native engine at all seven sample times.'
    elif report['status'] == 'pass':
        category, action = 'aligned', 'Retain the measured baseline.'
    elif not comparison['frames']:
        category, action = 'render_health', 'Resolve the engine issues before tuning any visual parameters.'
    else:
        row = next(r for r in comparison['frames'] if r['ms'] == comparison['worst_ms'])
        if row['missing_layers'] or row['count_delta'] or any(k.endswith('/count_delta') for k in row['issues']):
            category, action = 'timing', 'Check birth times and lifetime boundaries for the affected layer.'
        elif any(issue.endswith('size_error') for issue in row['issues']):
            category, action = 'size', 'Isolate the layer and check one scale axis or size curve.'
        elif metric.endswith('aabb_iou') or metric == 'centroid_error':
            category, action = 'direction', 'Check the signed center offset, pivot and axis conversion.'
        elif metric == 'mask_iou':
            category, action = 'phase', 'Compare the layer clock and pattern phase at the worst sample.'
        else:
            category, action = 'rendering', 'Inspect linear color, opacity and blending on the affected layer.'
    return dict(status=report['status'], category=category, action=action,
                failing_samples=[dict(ms=f['ms'], issues=f['issues'], unmatched_layers=f['unmatched_layers'])
                                 for f in comparison['frames'] if f['issues']],
                ir_digest=report['ir_digest'], worst_ms=comparison['worst_ms'],
                worst_metric=metric or None, worst_score=comparison.get('worst_score'),
                engines={key: {k: v for k, v in report[key].items() if k in ('status', 'reason', 'issues')}
                         for key in ('godot', 'unity')}, trials=[])


def write_diagnosis(report: dict, case_dir: Path) -> dict:
    result = diagnose(report)
    save_json(case_dir / 'evidence/refine_diagnosis.json', result)
    return result


def _decision(base, trial):
    if not trial['comparison']['frames']:
        return 'invalid_evidence'
    if (any(base[key] != trial[key] for key in ('ir_digest', 'thresholds', 'health_thresholds', 'min_extent_m'))
            or base['unity']['digest'] != trial['unity']['digest']
            or any(base['godot'][key] != trial['godot'][key] for key in ('backend', 'version'))):
        return 'changed_reference'
    # Preserve every control measurement, even on samples that already passed.
    before, after = base['comparison'], trial['comparison']
    for old, new in zip(before['frames'], after['frames'], strict=True):
        if old['ms'] != new['ms'] or old['scores'].keys() != new['scores'].keys():
            return 'changed_controls'
        if any(new['scores'][key] > score + EPSILON for key, score in old['scores'].items()):
            return 'regression'
    if after['worst_score'] >= before['worst_score'] - EPSILON:
        return 'no_improvement'
    return 'accepted'


def run(ir, case_dir: Path, *, factor=None, values=(), capture=None, max_trials=4) -> dict:
    """Diagnose, or evaluate one named numeric adapter setting over a bounded grid.

    capture(factor, value) must render into a fresh case directory, return its Path,
    and enforce a per-render timeout. The caller owns those directories and applies
    the returned recommendation explicitly. The reference engine is Unity.
    """
    from verifier.gate_visual_align import run as measure

    if type(max_trials) is not int or not 0 <= max_trials <= MAX_TRIALS:
        raise ValueError(f'max_trials must be between 0 and {MAX_TRIALS}')
    if capture is not None and (not callable(capture) or not isinstance(factor, str) or not factor.strip()):
        raise ValueError('One factor name and a capture callback are required')
    root = Path(case_dir).resolve()
    best = measure(ir, root)
    result = diagnose(best)
    if capture is None or not best['comparison']['frames'] or best['status'] == 'pass':
        return result
    result.update(factor=factor, selected_value=None, baseline_score=result['worst_score'])
    seen = {root}
    for value in islice(values, max_trials):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError('A trial must change exactly one finite numeric setting')
        record = dict(value=value)
        result['trials'].append(record)
        try:
            directory = Path(capture(factor, value)).resolve()
            if directory in seen or root in directory.parents or directory in root.parents:
                record['decision'] = 'nonisolated_trial'
                continue
            seen.add(directory)
            if not (directory / 'evidence').is_dir():
                record['decision'] = 'invalid_evidence'
                continue
            candidate = measure(ir, directory)
        except (OSError, TimeoutError, ValueError, subprocess.SubprocessError):
            record['decision'] = 'capture_failed'
            continue
        record.update(decision=_decision(best, candidate), worst_score=candidate['comparison'].get('worst_score'))
        if record['decision'] == 'accepted':
            best = candidate
            result.update(selected_value=value, selected_score=record['worst_score'], selected_status=best['status'])
            if best['status'] == 'pass':
                break
    save_json(root / 'evidence/refine_diagnosis.json', result)
    return result
