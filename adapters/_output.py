"""Checked writes for procedural projects and capture receipts."""
from pathlib import Path
import stat
import tempfile

from adapters.unity_urp.unity_assets import safe_path
from core.adapter_base import SAMPLES, save_json


def output_file(path):
    path = safe_path(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('Expected a regular output file')
    return path


def write_files(files: dict[Path, str | bytes | dict]):
    # Check the entire set before changing any existing project files.
    for path in files:
        output_file(path)
    for path, body in files.items():
        path = output_file(path)
        if isinstance(body, dict):
            save_json(path, body)
            continue
        # Like save_json, replace the directory entry without truncating its inode.
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        tmp = Path(stream.name)
        try:
            with stream:
                stream.write(body.encode('utf8') if isinstance(body, str) else body)
            tmp.replace(output_file(path))
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise


def capture_destination(destination):
    dest = safe_path(destination)
    for ms in SAMPLES:
        output_file(dest / f'{ms}.png')
    output_file(dest / 'capture.json')
    return dest


def publish_capture(source, dest, data):
    frames = {dest / f'{ms}.png': (source / f'{ms}.png').read_bytes() for ms in SAMPLES}
    receipt = dest / 'capture.json'
    write_files({**frames, receipt: data})
    return receipt
