"""L3: compare synchronized native captures in world and display space."""
from __future__ import annotations

from hashlib import sha256
import math
from pathlib import Path

import numpy as np

from core.adapter_base import SAMPLES, fingerprint
from core.transforms import srgb_to_linear
from verifier import gate_render_health as health
from verifier.auto_refine_loop import write_diagnosis

# All limits apply to each active sample, including every live layer.
THRESHOLDS = dict(aabb_iou_min=0.90, size_error_max=0.10, mask_iou_min=0.75,
                  coverage_error_max=0.15, energy_error_max=0.20,
                  color_error_max=0.10, centroid_error_max=0.025,
                  count_delta_max=0, missing_layers_max=0)
MIN_EXTENT_M = 0.001
LINEAR = np.array([srgb_to_linear(i / 255) for i in range(256)])


def _bounds(a, b):
    """Use a symmetric 1 mm measurement floor for coplanar particle quads."""
    a, b = np.array([a, b], dtype=float).reshape(2, 2, 3)
    sa, sb = a[1] - a[0], b[1] - b[0]
    size_error = np.abs(sa - sb) / np.maximum(np.maximum(sa, sb), MIN_EXTENT_M)
    ca, cb = a.mean(axis=0), b.mean(axis=0)
    ea, eb = np.maximum(sa, MIN_EXTENT_M), np.maximum(sb, MIN_EXTENT_M)
    lo = np.maximum(ca - ea/2, cb - eb/2)
    hi = np.minimum(ca + ea/2, cb + eb/2)
    intersection = np.maximum(0, hi - lo).prod()
    union = ea.prod() + eb.prod() - intersection
    return dict(aabb_iou=float(intersection / union), size_error=float(size_error.max()),
                godot_size_m=sa.tolist(), unity_size_m=sb.tolist(),
                center_delta_m=(ca - cb).tolist())


def _light(image, mask):
    y, x = np.nonzero(mask)
    weights = LINEAR[image[mask]] @ np.array([0.2126, 0.7152, 0.0722])
    energy = float(weights.sum())
    center = [float((weights * v).sum() / energy) for v in (x, y)]
    rgb = LINEAR[image[mask]]
    chroma = rgb.max(axis=1) - rgb.min(axis=1)
    angles = np.arctan2(np.sqrt(3.) * (rgb[:, 1] - rgb[:, 2]),
                        2 * rgb[:, 0] - rgb[:, 1] - rgb[:, 2])
    hue = np.histogram(angles, bins=12, range=(-np.pi, np.pi), weights=chroma)[0]
    if hue.sum() > 0:
        hue /= hue.sum()
    luma = np.histogram(weights, bins=16, range=(0, 1))[0] / weights.size
    return dict(coverage=float(mask.mean()), energy=energy, centroid_px=center,
                hue_histogram=hue.tolist(), luma_histogram=luma.tolist())


def _pixels(a, b):
    ma, mb = health.lit(a), health.lit(b)
    union = ma | mb
    g, u = _light(a, ma), _light(b, mb)
    # Compare paired sRGB channels only on the union, avoiding black-border dilution.
    channels = np.abs(a[union].astype(float) - b[union]).mean(axis=0) / 255
    delta = math.dist(g['centroid_px'], u['centroid_px']) / math.hypot(*ma.shape)
    result = dict(godot=g, unity=u, centroid_error=delta, rgb_mae=channels.tolist(),
                  color_error=float(channels.max()), mask_iou=float((ma & mb).sum() / union.sum()))
    for channel in ('hue', 'luma'):
        field = channel + '_histogram'
        result[channel + '_total_variation'] = float(np.abs(np.subtract(g[field], u[field])).sum() / 2)
    for field in ('coverage', 'energy'):
        result[field + '_ratio'] = g[field] / u[field]
        result[field + '_error'] = abs(g[field] - u[field]) / max(g[field], u[field])
    return result


def _scores(metrics):
    """Normalize errors to their allowances. Zero means identical and >1 fails."""
    scores = {}
    for key, value in metrics.items():
        if key + '_min' in THRESHOLDS:
            scores[key] = max(0., 1 - value) / (1 - THRESHOLDS[key + '_min'])
        elif key + '_max' in THRESHOLDS:
            limit = THRESHOLDS[key + '_max']
            scores[key] = abs(value) / limit if limit else abs(value) * 2
    return scores


def _compare(g, u, images):
    ms = g['ms']
    if ms not in health.ACTIVE:
        # Health has already required both live counts, geometry and pixels to clear.
        return dict(ms=ms, status='pass', aabb_iou=None, mask_iou=None, layers={},
                    count_delta=0, scores={}, issues=[])
    gl, ul = g['layers'], u['layers']
    missing = sorted(gl.keys() ^ ul.keys())
    layers = {k: _bounds(gl[k], ul[k]) for k in sorted(gl.keys() & ul.keys())}
    metrics = dict(**_bounds(g['aabb'], u['aabb']), **_pixels(images['godot'][ms], images['unity'][ms]),
                   count_delta=g['count'] - u['count'], missing_layers=len(missing))
    scores = _scores(metrics)
    for channel, error in zip('rgb', metrics['rgb_mae']):
        scores[f'color/{channel}'] = error / THRESHOLDS['color_error_max']
    for name, bounds in layers.items():
        if 'counts' in g and 'counts' in u:
            bounds['count_delta'] = g['counts'][name] - u['counts'][name]
        scores.update({f'layer/{name}/{key}': value for key, value in _scores(bounds).items()})
    issues = [k for k, value in scores.items() if value > 1 + 1e-9]
    return dict(ms=ms, status='fail' if issues else 'pass', layers=layers,
                unmatched_layers=missing, scores=scores, issues=issues, **metrics)


def _comparison(report, images, rows):
    if report['status'] != 'pass':
        reason = 'both_engine_captures_required' if report['status'] == 'blocked' else 'render_health_failed'
        return dict(status=report['status'], reason=reason, frames=[], worst_ms=None)
    frames = [_compare(g, u, images) for g, u in zip(rows['godot'], rows['unity'])]
    worst = {}
    for frame in frames:
        for key, score in frame['scores'].items():
            if key not in worst or score > worst[key]['score']:
                worst[key] = dict(ms=frame['ms'], score=score)
    metric = max(worst, key=lambda key: worst[key]['score'])
    return dict(status='fail' if any(r['issues'] for r in frames) else 'pass',
                frames=frames, worst_by_metric=worst, worst_metric=metric,
                worst_ms=worst[metric]['ms'], worst_score=worst[metric]['score'])


def run(ir, case_dir: Path) -> dict:
    report, images, rows = health.inspect(ir, case_dir)
    comparison = _comparison(report, images, rows)
    report['health_thresholds'] = report.pop('thresholds')
    report.update(status=comparison['status'], comparison=comparison,
                  thresholds=THRESHOLDS.copy(), min_extent_m=MIN_EXTENT_M,
                  worst_ms=comparison['worst_ms'], ir_digest=fingerprint(ir))
    for engine in images:
        if report[engine]['status'] != 'pass':
            continue
        for index, (row, stats) in enumerate(zip(rows[engine], report[engine]['frames'])):
            stats.update(count=row['count'], aabb=row['aabb'], layers=row['layers'])
            stats['centroid_px'] = None
            if row['ms'] in health.ACTIVE:
                if comparison['frames']:
                    stats.update(comparison['frames'][index][engine])
                else:
                    image = images[engine][row['ms']]
                    stats.update(_light(image, health.lit(image)))
        # Bind optimization trials to the same reference, including native pixels.
        report[engine]['digest'] = fingerprint([report[engine], [
            sha256(images[engine][ms].tobytes()).hexdigest() for ms in SAMPLES]])
    write_diagnosis(report, Path(case_dir))
    return report
