"""L2: verify native capture receipts and their associated display PNGs."""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from core.adapter_base import SAMPLES, active_samples, assert_sample_window


ACTIVE = set(SAMPLES[:-2])
THRESHOLDS = dict(black_level=3, min_active_pixels=50, min_peak=12,
                  pink_rb_min=200, pink_g_max=45, max_pink_pixels=0,
                  max_tail_pixels=0, aabb_tolerance_m=1e-5)


def _number(x):
    return type(x) in (float, int) and math.isfinite(x)


def _box(box):
    return (isinstance(box, list) and len(box) == 6 and all(_number(x) for x in box)
            and all(box[i] <= box[i+3] for i in range(3)))


def _geometry(row, known, *, native=False, unity=False):
    count = row.get('count')
    measured = 'active_renderers' if native and unity else 'draw_calls'
    calls = row.get(measured)
    if native:
        counts = row.get('counts')
        if (not isinstance(counts, dict) or counts.keys() != known or
                any(type(n) is not int or n < 0 for n in counts.values()) or sum(counts.values()) != count or
                not isinstance(row.get('layers'), dict) or row['layers'].keys() != {k for k,v in counts.items() if v}):
            return 'invalid_layer_counts'
        if unity and ('draw_calls' in row or calls != len(row['layers'])):
            return 'invalid_renderer_metrics'
    if any(type(x) is not int or x < 0 for x in (count, calls)):
        return 'invalid_counters'
    if (row['ms'] in ACTIVE) != (count > 0):
        return 'unexpected_lifetime_window'
    layers = row.get('layers')
    if not count:
        if row.get('aabb', False) is not None or layers != {}:
            return 'late_geometry'
        return None
    if not _box(row.get('aabb')) or not isinstance(layers, dict) or not layers:
        return 'invalid_aabb'
    if len(layers) > count or not layers.keys() <= known or not all(map(_box, layers.values())):
        return 'invalid_layer_aabb'
    boxes = np.asarray(list(layers.values()), dtype=float)
    union = np.r_[boxes[:, :3].min(axis=0), boxes[:, 3:].max(axis=0)]
    if not np.allclose(union, row['aabb'], atol=THRESHOLDS['aabb_tolerance_m'], rtol=0):
        return 'inconsistent_layer_bounds'
    return None


def lit(rgb):
    return rgb.max(axis=2) > THRESHOLDS['black_level']


def _measure(rgb, ms):
    t = THRESHOLDS
    red, green, blue = rgb.transpose(2, 0, 1)
    pink = (np.minimum(red, blue) >= t['pink_rb_min']) & (green <= t['pink_g_max'])
    bright = int(lit(rgb).sum())
    peak = int(rgb.max())
    problems = []
    if ms in ACTIVE:
        if bright < t['min_active_pixels'] or peak < t['min_peak']:
            problems.append('black_frame')
    elif bright > t['max_tail_pixels']:
        problems.append('late_residue')
    if pink.sum() > t['max_pink_pixels']:
        problems.append('pink_output')
    return dict(ms=ms, bright_pixels=bright, coverage=bright / pink.size, peak=peak,
                magenta_pixels=int(pink.sum()), issues=problems)


def valid_gpu_counters(data):
    try:
        return (data['counter_method'] == 'gpu_slot_diagnostic' and data['tick_hz'] == 60 and data['ticks'] == 300
                and all(type(data[k]) is int for k in ('slot_capacity', 'tick_peak_live', 'tick_peak_draw_calls'))
                and 0 < max(row['count'] for row in data['frames']) <= data['tick_peak_live'] <= data['slot_capacity']
                and 0 < max(row['draw_calls'] for row in data['frames']) <= data['tick_peak_draw_calls'])
    except (KeyError, TypeError, ValueError):
        return False


def _engine(root, engine, ir):
    path = root / engine / 'capture.json'
    if not path.is_file():
        return dict(status='blocked', reason='missing_capture'), {}, []
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError('Invalid capture')
    issues = []
    if data.get('engine') != engine or not all(isinstance(data.get(k), str) and data[k].strip()
                                               for k in ('backend', 'version')):
        issues.append('invalid_engine_metadata')
    if not _number(data.get('seed')) or data['seed'] != ir['seed']:
        issues.append('seed_mismatch')
    if data.get('camera') != ir['camera']:
        issues.append('camera_mismatch')
    if not _number(data.get('window_s')) or data['window_s'] != ir['window_s']:
        issues.append('window_mismatch')
    try:
        assert_sample_window(ir)
    except ValueError:
        issues.append('invalid_sample_window')
    errors = data.get('shader_errors')
    if type(errors) is not int or errors != 0:
        issues.append('shader_errors')
    repeat = data.get('repeat_verified')
    if repeat is not True:
        issues.append('repeat_unverified' if repeat is None else 'nondeterministic_repeat')
    if engine == 'unity' and (type(data.get('self_check_lit')) is not int or data['self_check_lit'] < 50):
        issues.append('urp_self_check')
    if str(data.get('backend', '')).strip().casefold() in ('null', 'dummy', 'headless'):
        issues.append('no_graphics_device')
    rows = data.get('frames')
    if (not isinstance(rows, list) or len(rows) != len(SAMPLES) or
            any(not isinstance(r, dict) or type(r.get('ms')) is not int or r['ms'] != ms
                for r, ms in zip(rows, SAMPLES))):
        return dict(status='fail', issues=issues + ['incomplete_sampling']), {}, []

    native = ir.get('source', {}).get('profile') == 'unity_shuriken'
    if 'version' in ir:
        from core.adapter_base import fingerprint
        from adapters.unity_urp.parser_emitter import is_urp14
        if (data.get('ir_digest') != fingerprint(ir) or not isinstance(data.get('image_sha256'), dict)
                or set(data['image_sha256']) != set(map(str, SAMPLES))):
            issues.append('missing_or_stale_receipt')
        if engine == 'unity':
            if not str(data.get('version')).startswith('2022.3.'):
                issues.append('unexpected_editor_version')
            if not is_urp14(data.get('urp_version')):
                issues.append('unexpected_urp_version')
        if engine == 'godot' and (not str(data.get('version')).startswith('4.') or
                                  data.get('backend') != 'forward_plus' or
                                  data.get('geometry') != ('GPUParticles3D' if native else 'MultiMeshInstance3D')):
            issues.append('unexpected_godot_profile')
        if native:
            if data.get('profile') != 'unity_shuriken' or data.get('bounds_method') != 'particle_centers':
                issues.append('unexpected_bounds_profile')
            if engine == 'godot' and not valid_gpu_counters(data):
                issues.append('invalid_gpu_diagnostic')
            active = {k for row in rows if isinstance(row.get('layers'), dict) for k in row['layers']}
            if active != {layer['id'] for layer in ir['layers']}:
                issues.append('unobserved_layer')
        else:
            from core.particles import compile_particles
            births = compile_particles(ir)['particles']
            for row in rows:
                t = row['ms'] / 1000
                live = [p for p in births if 0 <= t - p['start'] < p['life']]
                if row.get('count') != len(live) or set(row.get('layers', {})) != {p['layer'] for p in live}:
                    issues.append('birth_schedule_mismatch_' + str(row['ms']))
    # A complete image sequence still needs a valid identity and sample domain.
    comparable = not issues
    known = {layer['id'] for layer in ir['layers']}
    size = ir['camera']['pixels']
    images, stats = {}, []
    for row in rows:
        ms = row['ms']
        if row.get('ms') in ACTIVE and row.get('draw_calls') == 0:
            issues.append(f'missing_draws_{ms}')
        if not native and row.get('ms') not in ACTIVE and row.get('draw_calls') != 0:
            issues.append(f'late_draws_{ms}')
        if not native and engine == 'unity' and 'version' in ir and row.get('draw_calls') != row.get('count'):
            issues.append(f'incomplete_light_pass_{ms}')
        geometry = _geometry(row, known, native=native, unity=engine == 'unity')
        if geometry:
            issues.append(f'{geometry}_{ms}')
        try:
            raw = (path.parent / f'{ms}.png').read_bytes()
            if 'image_sha256' in data and data['image_sha256'].get(str(ms)) != sha256(raw).hexdigest():
                issues.append(f'hash_mismatch_{ms}')
                continue
            with Image.open(BytesIO(raw), formats=['PNG']) as image:
                if image.size != (size, size) or image.n_frames != 1:
                    issues.append(f'invalid_dimensions_{ms}')
                    continue
                rgb = np.asarray(image.convert('RGB'))
        except FileNotFoundError:
            issues.append(f'missing_image_{ms}')
            continue
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            issues.append(f'invalid_image_{ms}')
            continue
        images[ms] = rgb
        frame = _measure(rgb, ms)
        if geometry:
            frame['issues'].append(geometry)
        issues.extend(f'{code}_{ms}' for code in frame['issues'] if code != geometry)
        stats.append(frame)
    report = dict(status='fail' if issues else 'pass', backend=data.get('backend'),
                  version=data.get('version'), shader_errors=errors, repeat_verified=repeat,
                  camera=data.get('camera'), seed=data.get('seed'), window_s=data.get('window_s'),
                  comparable=comparable and len(images) == len(SAMPLES),
                  stability='repeat' if repeat is True else 'unverified', frames=stats,
                  self_check_lit=data.get('self_check_lit'),
                  live_counts=[r.get('count') for r in rows], issues=issues)
    if engine == 'unity':
        report['urp_version'] = data.get('urp_version')
    if native:
        report.update(profile=data.get('profile'), bounds_method=data.get('bounds_method'))
        by_time = {r['ms']: r for r in rows}
        for frame in stats:
            frame['counts'] = by_time[frame['ms']].get('counts')
    # Reject non-finite JSON values even in fields carried through for diagnostics.
    json.dumps(report, allow_nan=False)
    if data.get('engine') != engine:
        images.clear()
    return report, images, rows


def _font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow 10.0
        return ImageFont.load_default()


def _sheet(path, title, images, engines, report):
    if (any(len(images[e]) != len(SAMPLES) or report[e]['status'] != 'pass' for e in engines) or
            (len(engines) > 1 and not all(report[e]['comparable'] for e in engines))):
        path.unlink(missing_ok=True)  # Never leave stale comparisons after a blocked run.
        return
    tile, gap, margin = 206, 10, 26
    width = 2 * margin + len(SAMPLES) * (tile + gap) - gap
    canvas = Image.new('RGB', (width, 82 + 290 * len(engines)), '#0c111b')
    draw = ImageDraw.Draw(canvas)
    draw.text((margin, 18), title, font=_font(24), fill='#f1f6ff')
    draw.text((width-margin, 25), 'NATIVE CAPTURE   /   ORTHOGRAPHIC   /   sRGB',
              font=_font(14), fill='#9baec8', anchor='ra')
    draw.line((margin, 60, width-margin, 60), '#334359')
    for i, engine in enumerate(engines):
        y = 76 + i * 290
        info = report[engine]
        draw.text((margin, y), f"{engine.title()}   /   {info['version']}   /   {info['backend']}",
                  font=_font(17), fill='#d7e6fa')
        for j, ms in enumerate(SAMPLES):
            x = margin + j * (tile + gap)
            accent = '#58dfcd' if ms in ACTIVE else '#a8bafa'
            draw.rounded_rectangle((x, y+30, x+tile, y+tile+68), radius=6, fill='#182335')
            thumb = Image.fromarray(images[engine][ms]).resize((tile-4, tile-4), Image.Resampling.LANCZOS)
            canvas.paste(thumb, (x+2, y+32))
            draw.text((x+10, y+tile+41), f'{ms/1000:.2f} s', font=_font(16), fill='#f2f6fc')
            draw.text((x+tile-10, y+tile+43), f"{info['live_counts'][j]} LIVE",
                      font=_font(13), fill=accent, anchor='ra')
    canvas.save(path)


def inspect(ir, case_dir: Path):
    """Read each PNG once so measurements and review sheets use the same bytes."""
    global ACTIVE
    try:
        ACTIVE = active_samples(ir)
    except (KeyError, TypeError, ValueError):
        ACTIVE = set(SAMPLES[:-2])
    root = Path(case_dir) / 'evidence'
    report = dict(thresholds=THRESHOLDS.copy(), samples_ms=list(SAMPLES))
    images, rows = {}, {}
    for engine in ('godot', 'unity'):
        try:
            report[engine], images[engine], rows[engine] = _engine(root, engine, ir)
        except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
            report[engine] = dict(status='fail', issues=['invalid_capture'])
            images[engine], rows[engine] = {}, []
    states = {report[e]['status'] for e in images}
    report['status'] = 'fail' if 'fail' in states else 'blocked' if 'blocked' in states else 'pass'
    title = ir['id'].replace('_', ' ')
    _sheet(root / 'godot-strip.png', title, images, ('godot',), report)
    _sheet(root / 'comparison.png', title, images, ('godot', 'unity'), report)
    if (root / 'godot-strip.png').is_file():
        report['godot']['strip'] = 'evidence/godot-strip.png'
    if (root / 'comparison.png').is_file():
        report['comparison_image'] = 'evidence/comparison.png'
    return report, images, rows


def run(ir, case_dir: Path) -> dict:
    return inspect(ir, case_dir)[0]
