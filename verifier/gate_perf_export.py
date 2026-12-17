"""Gate 4. Measure the visible viewport and cold-load exported resources."""
import json
import re
import shutil
import tempfile
from pathlib import Path
from core.particles import compile_particles
from core.adapter_base import SAMPLES
from adapters.godot4.parser_emitter import launch, capture
import numpy as np
from PIL import Image


def particle_parity(scene, baseline, dest, timeout):
    """Render the same poses using a native particle process material, not a third engine."""
    receipt = capture(scene, dest, timeout, gpu_particles=True)
    data = json.loads(receipt.read_bytes())
    ref = json.loads((baseline/'capture.json').read_bytes())
    valid = (data['geometry'] == 'GPUParticles3D' and ref['geometry'] == 'MultiMeshInstance3D'
             and data['repeat_verified'] and data['shader_errors'] == 0
             and all(data[k] == ref[k] for k in ('ir_digest','camera','backend','seed','version','window_s')))
    measurements = []
    for ms, frame, other in zip(SAMPLES, ref['frames'], data['frames'], strict=True):
        with Image.open(baseline/f'{ms}.png') as first, Image.open(dest/f'{ms}.png') as second:
            d = np.abs(np.asarray(first.convert('RGB'), dtype=np.int16) - np.asarray(second.convert('RGB'), dtype=np.int16))
        same_pose = all(frame[k] == other[k] for k in ('ms','count','aabb','layers'))
        calls = other['draw_calls']
        valid &= bool(same_pose and ms == other['ms'] and d.max() <= 1 and
                      (0 < calls <= 16 if frame['count'] else calls == 0))
        measurements.append(dict(ms=ms, same_pose=same_pose, draw_calls=calls,
                                 max_channel_delta=int(d.max()), mean_channel_delta=float(d.mean())))
    return dict(status='pass' if valid else 'fail', geometry=data['geometry'],
                repeat_verified=data['repeat_verified'], frames=measurements)


def theoretical_peak(particles):
    events = []
    for p in particles:
        events.extend([(p['start'], 1), (p['start']+p['life'], -1)])
    peak = active = 0
    for _, diff in sorted(events):
        active += diff
        peak = max(peak,active)
    return peak


def consistent(receipt, ir, case_dir):
    """Cross-check a stored pass against its measured inputs, without claiming a new export."""
    if receipt.get('status') != 'pass':
        return False
    try:
        raw = json.loads((case_dir / 'evidence/godot/capture.json').read_bytes())
        frames = raw['frames']
        if 'source' in ir:
            from verifier.gate_render_health import valid_gpu_counters
            expected = sum(a['kind'] == 'texture' for a in ir['resources'])
            return (valid_gpu_counters(raw) and raw['repeat_verified'] is True and raw['geometry'] == 'GPUParticles3D'
                    and receipt['profile'] == raw['profile'] == 'unity_shuriken' and receipt['backend'] == 'godot'
                    and receipt['smoke'] == dict(status='pass', textures=expected, systems=len(ir['layers']))
                    and receipt['budget_passed'] is True and receipt['export_verified'] is True
                    and receipt['package_bytes'] > 0 and receipt['ctex_files'] == expected
                    and receipt['sampled_live_peak'] == max(row['count'] for row in frames)
                    and receipt['sampled_draw_calls_peak'] == max(row['draw_calls'] for row in frames)
                    and all(raw[k] == receipt[k] for k in ('tick_hz','ticks','slot_capacity','tick_peak_live','tick_peak_draw_calls'))
                    and receipt['slot_capacity'] <= receipt['max_particles'] == 128
                    and receipt['tick_peak_draw_calls'] <= receipt['max_draw_calls'] == 16)
        parity = receipt['particle_parity']
        peak = theoretical_peak(compile_particles(ir)['particles'])
        sampled = max(row['count'] for row in frames)
        calls = max(row['draw_calls'] for row in frames)
        smoke = next(row['count'] for row in frames if row['ms'] == 600)
        return (receipt['backend'] == 'godot' and receipt['budget_passed'] is True
                and receipt['export_verified'] is True and receipt['ctex_files'] == 1
                and receipt['package_bytes'] > 0 and receipt['smoke_count'] == smoke
                and 0 < sampled == receipt['sampled_live_peak'] <= peak == receipt['full_event_peak']
                and peak <= receipt['max_particles'] == 128
                and 0 < calls == receipt['sampled_draw_calls_peak'] <= receipt['max_draw_calls'] == 16
                and parity['status'] == 'pass' and parity['repeat_verified'] is True
                and parity['geometry'] == 'GPUParticles3D'
                and all(row['ms'] == ref['ms'] == ms and row['same_pose'] is True
                        and 0 <= row['mean_channel_delta'] <= row['max_channel_delta'] <= 1
                        and (0 < row['draw_calls'] <= 16 if ref['count'] else row['draw_calls'] == 0)
                        for ms, row, ref in zip(SAMPLES, parity['frames'], frames, strict=True)))
    except (OSError, ValueError, LookupError, StopIteration, TypeError):
        return False


def run(ir, case_dir: Path, timeout_s=120):
    path = case_dir/'evidence/godot/capture.json'
    if not path.is_file():
        return {'status':'blocked','reason':'missing_godot_capture'}
    frames = json.loads(path.read_bytes())['frames']
    if tuple(row['ms'] for row in frames) != SAMPLES:
        return {'status':'fail','reason':'incomplete_sampling'}
    if 'source' in ir:
        from adapters.godot4.native_capture import export_native
        receipt = export_native(case_dir/'godot', ir, json.loads(path.read_bytes()), timeout_s)
        if not consistent(receipt, ir, case_dir):
            receipt['status'] = 'fail'
        return receipt
    peak_calls = max(row['draw_calls'] for row in frames)
    sample_peak = max(row['count'] for row in frames)
    event_peak = theoretical_peak(compile_particles(ir)['particles'])
    with tempfile.TemporaryDirectory(prefix='pack-') as tmp:
        base = Path(tmp)
        scene = base/'source'
        # The consumer is deliberately outside the editor project, with no import cache.
        consumer = base/'consumer'
        consumer.mkdir()
        package = consumer/'example.pck'
        shutil.copytree(case_dir/'godot',scene,ignore=shutil.ignore_patterns('.godot','*.import','*.uid'))
        parity = particle_parity(scene, path.parent, base/'particles', timeout_s)
        launch(['--headless','--editor','--import'],scene,base/'import.log',timeout_s)
        textures = list((scene/'.godot/imported').glob('texture.png-*.ctex'))
        launch(['--headless','--export-pack','Desktop',package],scene,base/'export.log',timeout_s)
        log = launch(['--headless','--main-pack',package,'--','--smoke'],consumer,base/'load.log',timeout_s)
        signal = re.search(r'TEXTURE_OK CompressedTexture2D 32 LIVE (\d+)',log)
        ok = bool(len(textures)==1 and signal and int(signal[1])==next(r['count'] for r in frames if r['ms']==600))
        budget = 0 < sample_peak <= event_peak <= 128 and 0 < peak_calls <= 16
        passed = ok and budget and parity['status'] == 'pass'
        return dict(status='pass' if passed else 'fail',backend='godot', sampled_draw_calls_peak=peak_calls,
                    particle_parity=parity,
                    sampled_live_peak=sample_peak, full_event_peak=event_peak, max_draw_calls=16, max_particles=128,
                    package_bytes=package.stat().st_size, export_verified=ok, ctex_files=len(textures),
                    smoke_count=int(signal[1]) if signal else None, budget_passed=budget)
