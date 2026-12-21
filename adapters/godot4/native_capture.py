"""Disposable Godot host for editable Shuriken conversions; no reference player."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from core.adapter_base import SAMPLES, fingerprint
from adapters._output import capture_destination, publish_capture
from .parser_emitter import EXPORT, HERE, PROJECT, _validate_project_tree, launch

HOST = '''[gd_scene load_steps=2 format=3]

[ext_resource type="Script" path="res://native_probe.gd" id="1_probe"]

[node name="Preview" type="Node3D"]
script = ExtResource("1_probe")
'''


def host_files():
    project = PROJECT.format(size=512).replace('effect.tscn', 'preview.tscn')
    project = project.replace('[display]', '[display]\nwindow/vsync/vsync_mode=0')
    return {'project.godot': project.encode(), 'preview.tscn': HOST.encode(),
            'export_presets.cfg': EXPORT.encode(),
            **{key:(HERE / key).read_bytes() for key in ('native_probe.gd', 'slot_probe.gdshader')}}


def attach_host(scene):
    for key, body in host_files().items():
        with (scene / key).open('xb') as out:
            out.write(body)


def _smoke(text, folder):
    ir = json.loads((folder / 'ir.json').read_bytes())
    expected = (sum(asset['kind'] == 'texture' for asset in ir['resources']), len(ir['layers']))
    match = re.search(r'NATIVE_PACK_OK TEXTURES (\d+) SYSTEMS (\d+)', text)
    if not match or tuple(map(int, match.groups())) != expected:
        raise ValueError('Imported resources or particle layers did not load')
    return dict(status='pass', textures=expected[0], systems=expected[1])


def smoke_bundle(folder, timeout):
    """Import under a subdirectory and check engine-side bindings, not image quality."""
    from vfx_ir_bridge.converter import verify_bundle
    folder = _validate_project_tree(folder)
    with tempfile.TemporaryDirectory(prefix='scene-import-') as tmp:
        root = Path(tmp)
        scene = root / 'project'
        dest = scene / 'addons_local' / 'effect'
        shutil.copytree(folder, dest, symlinks=True)
        if verify_bundle(dest)['status'] != 'pass':
            raise ValueError('Only a verified, clean conversion may launch the editor')
        attach_host(scene)
        host_path = scene / 'native_probe.gd'
        host = host_path.read_text('utf8')
        for key in ('ir.json', 'conversion_report.json', 'effect.tscn'):
            host = host.replace('res://'+key, 'res://addons_local/effect/'+key)
        host = host.replace('"res://" + str(asset.uri)', '"res://addons_local/effect/" + str(asset.uri)')
        host_path.write_text(host, encoding='utf8', newline='\n')
        launch(['--headless','--editor','--import'], scene, root/'import.log', timeout)
        log = launch(['--headless','--quit-after','20','--','--smoke'], scene, root/'load.log', timeout)
        return _smoke(log, folder)


def _native_paths(project, destination):
    project = _validate_project_tree(project)
    destination = capture_destination(destination)
    project_real = project.resolve(strict=True)
    destination_real = destination.resolve(strict=False)
    if destination_real == project_real or project_real in destination_real.parents:
        raise ValueError('Capture output must be outside the source project')
    return project, destination


def capture_native(project, destination, timeout_s):
    project, destination = _native_paths(project, destination)
    with tempfile.TemporaryDirectory(prefix='shuriken-native-') as tmp:
        base = Path(tmp)
        scene = base / 'source'
        shutil.copytree(project, scene)
        ir = json.loads((scene / 'ir.json').read_bytes())
        launch(['--headless', '--editor', '--import'], scene, base/'import.log', timeout_s)
        measurements = []
        for tag in ('first', 'repeat'):
            out = base / tag
            out.mkdir()
            launch(['--rendering-method', 'forward_plus', '--fixed-fps', '60', '--quit-after', '330',
                    '--', '--capture', out], scene, base/(tag+'.log'), timeout_s)
            measured = json.loads((out/'capture.json').read_bytes())
            measured['image_sha256'] = {str(ms):sha256((out/f'{ms}.png').read_bytes()).hexdigest() for ms in SAMPLES}
            measurements.append(measured)
        receipt = measurements[0]
        stable = fingerprint(receipt) == fingerprint(measurements[1])
        receipt.update(ir_digest=fingerprint(ir), shader_errors=0, repeat_verified=stable)
        return publish_capture(base/'first', destination, receipt)


def export_native(project, ir, capture, timeout):
    project = _validate_project_tree(project)
    with tempfile.TemporaryDirectory(prefix='shuriken-export-') as tmp:
        root = Path(tmp)
        scene = root / 'project'
        consumer = root / 'empty'
        consumer.mkdir()
        package = consumer / 'effect.pck'
        shutil.copytree(project, scene)
        launch(['--headless', '--editor', '--import'], scene, root/'import.log', timeout)
        textures = list((scene/'.godot/imported').glob('*.ctex'))
        launch(['--headless', '--export-pack', 'Desktop', package], scene, root/'export.log', timeout)
        text = launch(['--headless','--main-pack',package,'--quit-after','20','--','--smoke'],
                      consumer, root/'load.log',timeout)
        smoke = _smoke(text, scene)
        ok = (len(textures) == smoke['textures'] and smoke['systems'] == len(ir['layers'])
              and package.stat().st_size > 0)
        budget = (0 < capture['tick_peak_live'] <= capture['slot_capacity'] <= 128 and
                  0 < capture['tick_peak_draw_calls'] <= 16)
        return dict(status='pass' if ok and budget else 'fail', backend='godot', profile='unity_shuriken',
                    sampled_draw_calls_peak=max(row['draw_calls'] for row in capture['frames']),
                    sampled_live_peak=max(row['count'] for row in capture['frames']),
                    tick_peak_live=capture['tick_peak_live'], tick_peak_draw_calls=capture['tick_peak_draw_calls'],
                    tick_hz=capture['tick_hz'], ticks=capture['ticks'], slot_capacity=capture['slot_capacity'],
                    max_draw_calls=16, max_particles=128, budget_passed=budget, package_bytes=package.stat().st_size,
                    export_verified=ok, ctex_files=len(textures), smoke=smoke)
