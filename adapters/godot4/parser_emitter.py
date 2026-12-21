"""Portable Godot scene profile, clean re-import and GPU capture."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import tempfile
import zlib
from PIL import Image
from adapters._output import capture_destination, output_file, publish_capture, write_files
from adapters.unity_urp.unity_assets import safe_path
from core.adapter_base import SAMPLES, fingerprint, run_case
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
    # Unity's default white texture has the same value. Force real import/remap in the package.
    texture = BytesIO()
    Image.new('RGB', (32, 32), 'white').save(texture, format='PNG')
    write_files({
        d/'project.godot': PROJECT.format(size=ir['camera']['pixels']),
        d/'effect.tscn': SCENE, d/'export_presets.cfg': EXPORT,
        **{d/asset: (HERE/asset).read_bytes() for asset in RUNTIME},
        d/'texture.png': texture.getvalue(), d/'particles.json': data, d/'recipe.json': ir,
    })
    return d


def _check_texture(path):
    # Accept different zlib encodings, but only the emitted PNG layout. Pillow
    # alone tolerates bytes after IEND and after the compressed image stream.
    path = safe_path(path)
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError('Expected a regular texture.png')
    with path.open('rb') as stream:
        raw = stream.read(65537)
    ihdr = struct.pack('>I4sIIBBBBB', 13, b'IHDR', 32, 32, 8, 2, 0, 0, 0)
    if len(raw) > 65536 or not raw.startswith(b'\x89PNG\r\n\x1a\n' + ihdr):
        raise ValueError('Expected a 32x32 RGB texture.png')
    offset = 8 + len(ihdr) + 4
    compressed = bytearray()
    while raw[offset+4:offset+8] == b'IDAT':
        size = int.from_bytes(raw[offset:offset+4], 'big')
        compressed.extend(raw[offset+8:offset+8+size])
        offset += size + 12
    if raw[offset:] != b'\0\0\0\0IEND\xaeB`\x82':
        raise ValueError('Unexpected texture.png chunks or trailing bytes')
    try:
        decoder = zlib.decompressobj()
        length = (1 + 32 * 3) * 32  # One filter byte per scanline.
        if (len(decoder.decompress(compressed, length + 1)) != length
                or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail):
            raise ValueError('Unexpected texture.png payload')
        with Image.open(BytesIO(raw), formats=['PNG']) as image:
            image.verify()  # IHDR and IDAT CRCs
        with Image.open(BytesIO(raw), formats=['PNG']) as image:
            if image.tobytes() != b'\xff' * (32 * 32 * 3):
                raise ValueError('Expected white texture.png')
    except (OSError, SyntaxError, zlib.error) as exc:
        raise ValueError('Invalid texture.png') from exc


def parse(source):
    src = Path(source)
    _check_texture(src/'texture.png')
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
    log = output_file(log)
    diagnostic = output_file(str(log)+'.engine')
    run_case([binary,'--path',project,'--audio-driver','Dummy','--log-file',str(diagnostic),*args],
             cwd=project, log=log, timeout_s=timeout_s)
    text = log.read_text('utf8', errors='replace')
    messages = text + ('\n'+diagnostic.read_text('utf8', errors='replace') if diagnostic.is_file() else '')
    if re.search(r'(?im)^\s*(?:ERROR:|SCRIPT ERROR:|SHADER ERROR:|FATAL:|WARNING:.*(?:leaked|still in use))', messages):
        raise ValueError(f'Engine diagnostics in {Path(log).name}')
    return text


def _validate_project_tree(root):
    """Reject links and special files before copying a generated project."""
    root = safe_path(root)
    if not root.is_dir():
        raise ValueError('Expected a Godot project directory')
    pending = [root]
    while pending:
        directory = pending.pop()
        for child in directory.iterdir():
            child = safe_path(child)
            info = child.lstat()
            if stat.S_ISDIR(info.st_mode):
                pending.append(child)
            elif not stat.S_ISREG(info.st_mode):
                raise ValueError('Godot project contains a non-regular file')
    return root


def capture(project, destination, timeout_s=120, *, gpu_particles=False):
    project = safe_path(project)
    _validate_project_tree(project)
    out = capture_destination(destination)
    _check_texture(project/'texture.png')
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
        return publish_capture(work/'first', out, data)
