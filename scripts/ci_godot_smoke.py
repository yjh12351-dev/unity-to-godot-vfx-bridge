"""Download the pinned official Godot build and smoke-test four native demos."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import urllib.request
import zipfile


ROOT = Path(__file__).resolve().parents[1]
VERSION = "4.4.1-stable"
RELEASE = f"https://github.com/godotengine/godot/releases/download/{VERSION}"
DEMOS = (
    "SmokeBurst_CC0",
    "SparkFlipbook_CC0",
    "PlasmaRing_CC0",
    "ArcaneDissolve_CC0",
)
PROCESS_TIMEOUT_SECONDS = 120


def artifact() -> tuple[str, str]:
    if platform.system() == "Windows":
        return f"Godot_v{VERSION}_win64.exe.zip", f"Godot_v{VERSION}_win64.exe"
    if platform.system() == "Linux":
        return f"Godot_v{VERSION}_linux.x86_64.zip", f"Godot_v{VERSION}_linux.x86_64"
    raise SystemExit("This CI smoke test supports Windows and Linux runners only")


def download(url: str, destination: Path) -> None:
    with urllib.request.urlopen(url, timeout=120) as response, destination.open("wb") as output:
        shutil.copyfileobj(response, output, length=1024 * 1024)


def official_digest(archive: str) -> str:
    sums = urllib.request.urlopen(f"{RELEASE}/SHA512-SUMS.txt", timeout=120).read().decode("ascii")
    for line in sums.splitlines():
        fields = line.split()
        if len(fields) >= 2 and Path(fields[-1].lstrip("*")).name == archive:
            digest = fields[0].lower()
            if re.fullmatch(r"[0-9a-f]{128}", digest):
                return digest
    raise SystemExit("The pinned official release has no matching SHA512 entry")


def verify_digest(path: Path, wanted: str) -> None:
    digest = hashlib.sha512()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != wanted:
        raise SystemExit("Godot archive SHA512 verification failed")


def safe_extract(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    base = destination.resolve()
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            target = (destination / member.filename).resolve()
            if target != base and base not in target.parents:
                raise SystemExit("Godot archive contains an unsafe path")
        bundle.extractall(destination)


def godot_binary(install: Path, executable: str, archive: Path) -> Path:
    binary = install / executable
    if not binary.is_file():
        safe_extract(archive, install)
    if not binary.is_file():
        raise SystemExit("Pinned Godot archive did not contain its expected executable")
    if platform.system() == "Linux":
        binary.chmod(binary.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return binary


def _check_output(completed: subprocess.CompletedProcess[bytes], name: str, phase: str) -> str:
    text = (completed.stdout + b'\n' + completed.stderr).decode('utf8', errors='replace')
    if completed.returncode:
        raise SystemExit(f'Godot headless {phase} failed for {name}')
    if re.search(r'(?im)^\s*(?:ERROR:|SCRIPT ERROR:|SHADER ERROR:|FATAL:|WARNING:.*(?:leaked|still in use))', text):
        raise SystemExit(f'Godot headless {phase} reported diagnostics for {name}')
    return text


def run(binary: Path, project: Path, phase: str, user_args: tuple[str, ...] = ()) -> str:
    command = [str(binary), "--headless", "--path", str(project)]
    if phase == "import":
        command[1:1] = ["--editor"]
        command.append("--quit")
    else:
        command.extend(("--quit-after", "20", "--", *user_args))
    try:
        completed = subprocess.run(command, cwd=project, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   timeout=PROCESS_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as exc:
        raise SystemExit(f'Godot headless {phase} timed out for {project.name}') from exc
    text = _check_output(completed, project.name, phase)
    if phase == 'resource-load' and 'NATIVE_PACK_OK' not in text:
        raise SystemExit(f'Godot headless {phase} did not produce the native smoke marker for {project.name}')
    return text


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--install-dir", type=Path, required=True)
    args = parser.parse_args()
    archive_name, executable = artifact()
    install = args.install_dir
    install.mkdir(parents=True, exist_ok=True)
    archive = install / archive_name
    if not archive.is_file():
        download(f"{RELEASE}/{archive_name}", archive)
    verify_digest(archive, official_digest(archive_name))
    binary = godot_binary(install, executable, archive)
    for name in DEMOS:
        project = ROOT / "examples" / "cc0-demo-vfx" / name / "godot"
        if not (project / "project.godot").is_file():
            raise SystemExit(f"Native demo project is missing for {name}")
        run(binary, project, "import")
        print(f"HEADLESS_IMPORT_OK {name}")
        run(binary, project, "resource-load", ("--smoke",))
        print(f"HEADLESS_RESOURCE_LOAD_OK {name}")
    print("Godot headless import and resource-load checks completed. GPU validation was not run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
