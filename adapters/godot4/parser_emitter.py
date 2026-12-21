"""Portable Godot scene profile, clean re-import and GPU capture."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from PIL import Image
from core.adapter_base import SAMPLES, fingerprint, save_json, run_case
from core.particles import compile_particles, particles_equal

name = 'godot'
HERE = Path(__file__).parent
RUNTIME = ('capture_godot_vfx.gd', 'light.gdshader', 'particle_process.tres', 'particle_state.gdshader')
PROJECT = '''config_version=5
[application]
config/name="BridgeDemo"
run/main_scene="res://effect.tscn"
config/features=PackedStringArray("4.4", "Forward Plus")
[display]
window/size/viewport_width={size}
window/size/viewport_height={size}
window/stretch/mode="viewport"
[rendering]
renderer/rendering_method="forward_plus"
'''
SCENE = '''[gd_scene load_steps=2 format=3]

[ext_resource type="Script" path="res://capture_godot_vfx.gd" id="1_main"]

[node name="Effect" type="Node3D"]
script = ExtResource("1_main")
'''
EXPORT = '''[preset.0]
name="Desktop"
platform="Windows Desktop"
runnable=true
export_filter="all_resources"
include_filter="*.json"
exclude_filter=""
export_path=""
[preset.0.options]
binary_format/architecture="x86_64"
'''


def emit(ir, destination):
    d = Path(destination)
    data = compile_particles(ir)
    d.mkdir(exist_ok=True, parents=True)
    for name, body in [('project.godot', PROJECT.format(size=ir['camera']['pixels'])),
                       ('effect.tscn', SCENE), ('export_presets.cfg', EXPORT)]:
        (d/name).write_text(body, encoding='utf8', newline='\n')
    for name in RUNTIME:
        shutil.copyfile(HERE/name,d/name)
    # Unity's default white texture has the same value. Force real import/remap in the package.
    Image.new('RGB',(32,32),'white').save(d/'texture.png')
    save_json(d/'particles.json',data)
    save_json(d/'recipe.json',ir)
    return d


def parse(source):
    src = Path(source)
    ir = json.loads((src/'recipe.json').read_bytes())
    if not particles_equal(compile_particles(ir), json.loads((src/'particles.json').read_bytes())):
        raise ValueError('Birth events diverged from the portable recipe')
    if (src/'effect.tscn').read_text('utf8') != SCENE:
        raise ValueError('Unsupported scene layout')
    for asset in RUNTIME:
        if (src/asset).read_text('utf8') != (HERE/asset).read_text('utf8'):
            raise ValueError('Runtime source diverged from the adapter')
    if ((src/'project.godot').read_text('utf8') != PROJECT.format(size=ir['camera']['pixels'])
            or (src/'export_presets.cfg').read_text('utf8') != EXPORT):
        raise ValueError('Unsupported project configuration')
    return ir


def launch(args, project, log, timeout_s):
    binary = os.environ.get('GODOT_BIN','godot')
    run_case([binary,'--path',project,'--audio-driver','Dummy','--log-file',str(log)+'.engine',*args],
             cwd=project, log=log, timeout_s=timeout_s)
    text = Path(log).read_text('utf8', errors='replace')
    diagnostic = Path(str(log)+'.engine')
    messages = text + ('\n'+diagnostic.read_text('utf8', errors='replace') if diagnostic.is_file() else '')
    if re.search(r'(?im)^\s*(?:ERROR:|SCRIPT ERROR:|SHADER ERROR:|FATAL:|WARNING:.*(?:leaked|still in use))', messages):
        raise ValueError(f'Engine diagnostics in {Path(log).name}')
    return text


def capture(project, destination, timeout_s=120, *, gpu_particles=False):
    project = Path(project).resolve()
    out = Path(destination).resolve()
    out.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(prefix='capture-') as tmp:
        work = Path(tmp)
        scene = work/'project'
        shutil.copytree(project,scene,ignore=shutil.ignore_patterns('.godot','*.import','*.uid'))
        launch(['--headless','--editor','--import'],scene,work/'import.log',timeout_s)
        hashes = []
        for tag in ('first','repeat'):
            run = work/tag
            run.mkdir()
            flags = ['--particle-probe'] if gpu_particles else []
            launch(['--rendering-method','forward_plus','--',*flags,'--capture',run],scene,work/(tag+'.log'),timeout_s)
            hashes.append([sha256((run/f'{ms}.png').read_bytes()).hexdigest() for ms in SAMPLES])
        data = json.loads((work/'first/capture.json').read_bytes())
        repeat = json.loads((work/'repeat/capture.json').read_bytes())
        # Check the full native metadata before adding any controller-generated fields.
        stable = hashes[0] == hashes[1] and fingerprint(data) == fingerprint(repeat)
        data['ir_digest'] = fingerprint(json.loads((scene/'recipe.json').read_bytes()))
        data['shader_errors'] = 0
        data['repeat_verified'] = stable
        data['image_sha256'] = dict(zip(map(str,SAMPLES),hashes[0]))
        for ms in SAMPLES:
            shutil.copyfile(work/f'first/{ms}.png',out/f'{ms}.png')
        save_json(out/'capture.json',data)
    return out/'capture.json'
