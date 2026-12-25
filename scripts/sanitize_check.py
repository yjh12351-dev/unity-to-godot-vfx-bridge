"""Scan a release tree. Reports contain counts only, never terms, policy hashes or paths."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import unicodedata
from urllib.parse import unquote

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
SAMPLES = 'examples/cc0-demo-vfx/'
MANIFEST = SAMPLES + 'provenance.json'
# These reports depend on the scan or contain mutable decisions. Scan their contents,
# but exclude them from the inventory hash. The case report is bound separately.
DEMOS = ('FlameCone_CC0', 'MagicRing_CC0', 'SmokeBurst_CC0', 'SparkFlipbook_CC0',
         'PlasmaRing_CC0', 'ArcaneDissolve_CC0')
DECISION_FILES = {SAMPLES + name for name in ('sanitize-report.json', 'review-index.json',
                  *(effect + '/evidence/report.json' for effect in DEMOS))}
DEMO = SAMPLES + '(?:' + '|'.join(DEMOS) + ')/'
NATIVE = SAMPLES + r'(?:SmokeBurst_CC0|SparkFlipbook_CC0|PlasmaRing_CC0|ArcaneDissolve_CC0)/'
IMAGE = re.compile(NATIVE + r'(?:godot/assets/[0-9a-f]{64}|unity/Assets/Bridge/(?:smoke|spark_flipbook|pulse_ring|streak_bolt|arcane_orb|noise_tile|radial_mask|swirl_flow))\.png|'
                   + DEMO + r'(?:godot/texture|preview/(?:godot-strip|godot/(?:100|300|600|1000|1600|2800|5000))|'
                   r'evidence/(?:comparison|godot-strip|'
                   r'(?:godot|unity)/(?:100|300|600|1000|1600|2800|5000)))\.png')
ASSET = re.compile(
    r'adapters/godot4/(?:slot_probe|vfx_uber|vfx_uberfxsg|vfx_refract|vfx_ground_crack_parallax)\.gdshader|' + NATIVE +
    r'(?:godot/(?:preview\.tscn|slot_probe\.gdshader|vfx_(?:uberfxsg_)?(?:add|alpha)_[01]_srgb\.gdshader)|'
    r'unity/Assets/Bridge/(?:(?:SmokeMaterial\.mat|SparkMaterial\.mat|PulseMaterial\.mat|StreakMaterial\.mat|'
    r'ArcaneDissolveMaterial\.mat|ArcaneMoteMaterial\.mat|ParticlesUnlit\.shader|UberFXSG\.shadergraph)(?:\.meta)?|'
    r'(?:smoke|spark_flipbook|pulse_ring|streak_bolt|arcane_orb|noise_tile|radial_mask|swirl_flow)\.png\.meta|'
    r'Editor/Native(?:Capture|CaseCapture|LayerProbe|ProbePolicy|SetupURP|ShurikenCapture)\.cs\.meta))|' +
    r'adapters/(?:unity_urp/Light\.shader|godot4/(?:light\.gdshader|particle_process\.tres|particle_state\.gdshader))|' + DEMO +
    r'(?:godot/(?:light\.gdshader|effect\.tscn|particle_process\.tres|particle_state\.gdshader)|unity/(?:ProjectSettings/ProjectSettings\.asset|'
    r'Assets/Bridge/(?:Effect\.prefab|Light\.shader|(?:Effect\.prefab|Light\.shader|'
    r'NativePlayback\.cs|particles\.json)\.meta)))')
TEXT = set('py md rst txt json toml yaml yml ini cfg cs gd gdshader shader shadergraph godot tscn tres '
           'meta mat prefab asset asmdef sh ps1 bat cmd csv tsv xml html css js lock'.split())
NAMES = {'license', 'notice', 'makefile', '.gitignore', '.gitattributes', '.editorconfig'}
ABSOLUTE = re.compile(r'(?i)(?<![\w:])(?:[a-z]:[/\\]|file:[/]|\\\\[\w.-]+\\|'
                      r'/(?:users|home|root|mnt|volumes|private|var|tmp|opt|media|srv|workspaces?)/|'
                      r'~[/\\]|//[\w.-]+/[\w.-]+|%(?:userprofile|appdata|localappdata)%[/\\])')
SENSITIVE = re.compile(
    r'(?i)(?:-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|'
    r'\b(?:gh[pousr]_|github_pat_|glpat-|sk-|xox[baprs]-|AIza|AKID)[\w-]{16,}|'
    r'\beyJ[\w-]+\.[\w-]+\.[\w-]+|\bbearer\s+[\w.+/=-]{8,}|'
    r'(?:api[_-]?key|access[_-]?key(?:[_-]?id)?|secret(?:[_-]?(?:key|id))?|token|password|passwd|webhook)'
    r'''["']?\s*[:=]\s*["']?[^\s"',;{}]{4,}|https?://[^\s/]+:[^\s/]+@|'''
    r'https?://[^\s/]*(?:hooks?\.|/[^\s]*?(?:webhook|hooks/))|data:image/[a-z]+;|<s[v]g\b|'
    r'\biVBORw0KGgo[A-Za-z0-9+/]{12,}|/9j/4[A-Za-z0-9+/]{15,})')


def _fold(text):
    return re.sub(r'[\s_.\-/\\\u200b-\u200d\ufeff]+', '', unicodedata.normalize('NFKC', text).casefold())


def _linked(info):
    return (stat.S_ISLNK(info.st_mode) or
            getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _directory(path):
    # Inspect the original spelling, including components before any '..'.
    path = path.absolute()
    if os.name == 'nt' and (path.drive.startswith('\\\\') or any(
            ':' in part or part.endswith((' ', '.')) and part != '..' for part in path.parts[1:])):
        raise ValueError('Unsafe directory')
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if _linked(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError('Unsafe directory')
    return info


def _external_parent(path, root):
    if not path.name or path.name == '..' or (os.name == 'nt' and (
            ':' in path.name or path.name.endswith((' ', '.')) or
            (os.path.isreserved(path) if hasattr(os.path, 'isreserved') else path.is_reserved()))):
        raise ValueError('Unsafe filename')
    parent = _directory(path.parent)
    # Compare physical directory identities as well as spellings (e.g. short names).
    protected = (ROOT.stat(), _directory(root))
    directory = path.parent.resolve(strict=True)
    for ancestor in (directory, *directory.parents):
        info = ancestor.lstat()
        if _linked(info) or any(os.path.samestat(info, item) for item in protected):
            raise ValueError('Expected external file')
    if not os.path.samestat(parent, directory.stat()):
        raise ValueError('Directory changed')
    return parent


def _stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns, getattr(info, 'st_file_attributes', 0))


def _read_regular(path, info):
    if _linked(info) or not stat.S_ISREG(info.st_mode):
        raise ValueError('Expected regular file')
    flags = getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with open(path, 'rb', opener=lambda name, mode: os.open(name, mode | flags)) as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(info, opened):
            raise ValueError('File replaced')
        raw = stream.read()
        if len(raw) != info.st_size or _stamp(opened) != _stamp(os.fstat(stream.fileno())):
            raise ValueError('File changed')
    if _stamp(info) != _stamp(path.lstat()):
        raise ValueError('File changed')
    return raw


class _Rules:
    """Index literal private terms by prefix to avoid one full scan per catalog entry."""
    def __init__(self, raw):
        self.index = defaultdict(list)
        self.short = set()
        self.hashes = set()
        self.policy = b'public'
        if raw is None:
            return
        if b'\x00' in raw:
            raise ValueError('Invalid rules')
        self.policy = b'private:' + sha256(raw).digest()
        for line in raw.decode('utf-8-sig').splitlines():
            term = _fold(line)
            if not term or line.lstrip().startswith('#'):
                continue
            if len(term) < 5:
                self.short.add(term)
            else:
                self.index[term[:5]].append(term)
            if re.fullmatch('[0-9a-f]{64}', term):
                self.hashes.add(term)
        if not self.index and not self.short:
            raise ValueError('Empty rules')
        self.index = {prefix: tuple(words) for prefix, words in self.index.items()}

    def matches(self, text):
        if not (self.short or self.index):
            return False
        text = _fold(text)
        if any(word in text for word in self.short):
            return True
        for i in range(len(text) - 4):
            bucket = self.index.get(text[i:i+5])
            if bucket and text.startswith(bucket, i):
                return True
        return False


def _check(text, rules, *, bundle=False):
    original = text
    text = unicodedata.normalize('NFKC', text.replace('\x00', ''))
    text = re.sub(r'\\u([a-fA-F0-9]{4})', lambda m: chr(int(m[1], 16)), text)
    text = unquote(unquote(text)).replace('\\/', '/')
    if not bundle:
        if ABSOLUTE.search(text):
            yield 'absolute_path'
        if SENSITIVE.search(text):
            yield 'credential_or_embedded_content'
    if rules.matches(text) or (original != text and rules.matches(original)):
        yield 'private_identifier'


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Duplicate manifest entry')
    return obj


def _manifest(raw):
    files = json.loads(raw, object_pairs_hook=_unique)['files']
    if not isinstance(files, dict) or not all(
            IMAGE.fullmatch(name) and re.fullmatch('[0-9a-f]{64}', digest)
            for name, digest in files.items()):
        raise ValueError('Invalid provenance')
    return files


def _png(raw, texture):
    # Reject arbitrary payloads, metadata, animation, and bytes after IEND.
    offset = 8
    while offset + 12 <= len(raw):
        kind = raw[offset+4:offset+8]
        length = int.from_bytes(raw[offset:offset+4], 'big')
        fixed = {b'IHDR': 13, b'IEND': 0, b'gAMA': 4, b'sRGB': 1, b'pHYs': 9, b'cHRM': 32}
        if kind != b'IDAT' and fixed.get(kind) != length:
            return False
        offset += 12 + length
        if kind == b'IEND':
            break
    if offset != len(raw) or not raw.endswith(b'\0\0\0\0IEND\xaeB`\x82'):
        return False
    with Image.open(BytesIO(raw), formats=['PNG']) as image:
        if image.mode not in ('RGB', 'RGBA') or image.width * image.height > 16777216:
            return False
        image.verify()
    with Image.open(BytesIO(raw), formats=['PNG']) as image:
        image.load()
        return not texture or (image.size == (32, 32) and all(
            bounds == (255, 255) for bounds in image.getextrema()))


def _is_git_worktree_pointer(path, info, root):
    if path != root / '.git' or not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
        return False
    try:
        lines = _read_regular(path, info).decode('utf-8', 'strict').splitlines()
    except (OSError, ValueError, UnicodeDecodeError):
        return False
    if len(lines) != 1 or not lines[0].startswith('gitdir: '):
        return False
    target = Path(lines[0][8:].strip())
    if not target.is_absolute():
        target = (root / target).resolve()
    return (target / 'HEAD').is_file()


def _scan(root, private_terms, snapshot=None):
    # Bundle closure and asset policy belong to verify_bundle. Only export the
    # exact bytes checked here into its fresh, private working directory.
    bundle = snapshot is not None
    issues = Counter()
    images = {}
    expected = {}
    count = 0
    rules = _Rules(None)
    observed = {}
    try:
        if private_terms is not None:
            _external_parent(private_terms, root)
            info = private_terms.lstat()
            if info.st_nlink != 1:
                raise ValueError('Linked rules')
            rules = _Rules(_read_regular(private_terms, info))
            observed[private_terms] = _stamp(info)
        elif bundle:
            raise ValueError('Missing rules')
    except (ValueError, OSError, RuntimeError):
        issues['invalid_private_rules'] += 1

    pending = []
    try:
        _directory(root.parent)
        if bundle:
            _external_parent(snapshot, root)
        if not issues:
            pending.append(root)
    except (ValueError, OSError, RuntimeError):
        issues['invalid_entry'] += 1
    inventory = {}
    while pending:
        path = pending.pop()
        name = path.relative_to(root).as_posix()
        found = set(_check(name, rules, bundle=bundle))
        try:
            if path != root and _stamp(path.parent.lstat()) != observed[path.parent]:
                raise ValueError('Directory changed')
            info = path.lstat()
            observed[path] = _stamp(info)
            if _linked(info):
                found.add('link')
            elif stat.S_ISDIR(info.st_mode):
                if not bundle and path == root / '.git' and (path / 'HEAD').is_file():
                    continue
                if bundle:
                    (snapshot / name).mkdir()
                pending.extend(path.iterdir())
            elif not stat.S_ISREG(info.st_mode) or path == root:
                found.add('invalid_entry')
            elif not bundle and _is_git_worktree_pointer(path, info, root):
                continue
            else:
                count += 1
                raw = _read_regular(path, info)
                digest = sha256(raw).hexdigest()
                if name not in DECISION_FILES:
                    inventory[name] = digest
                if digest in rules.hashes:
                    found.add('private_asset')
                if bundle:
                    found.update(_check(raw.decode('utf-8-sig', 'replace'), rules, bundle=True))
                    if path.suffix.lower() in {'.png', '.jpg'}:
                        images[name] = digest
                    if not found:
                        with (snapshot / name).open('xb') as stream:
                            stream.write(raw)
                elif path.suffix.lower() == '.png':
                    images[name] = digest
                    # IDAT is a compressed binary stream. A random two-byte path
                    # prefix in it is not a file path. Metadata, trailing bytes and
                    # invalid images are rejected outright and scanned as text.
                    valid = IMAGE.fullmatch(name) and _png(raw, name.endswith('/texture.png'))
                    decoded = raw.replace(b'\x00', b'').decode('utf-8', 'replace')
                    strings = re.findall(r'[^\x00-\x1f\x7f\ufffd]{6,}', decoded)
                    for finding in _check('\n'.join(strings), rules):
                        if not valid or finding != 'absolute_path':
                            found.add(finding)
                    if not valid:
                        found.add('invalid_image')
                else:
                    text = raw.decode('utf-8-sig', errors='replace')
                    found.update(_check(text, rules))
                    if path.suffix.lower() in {'.shader', '.gdshader', '.shadergraph', '.asset', '.prefab', '.meta', '.tscn', '.tres', '.mat'}:
                        if not ASSET.fullmatch(name):
                            found.add('unexpected_asset')
                    if (path.suffix.lower()[1:] not in TEXT and path.name.lower() not in NAMES
                            or raw.startswith((b'GIF87a', b'GIF89a', b'RIFF', b'8BPS'))
                            or re.search(r'[\x00-\x08\x0b-\x1f\x7f\ufffd]', text)):
                        found.add('unsupported_file')
                    if name == MANIFEST:
                        try:
                            expected = _manifest(raw)
                        except (ValueError, TypeError, KeyError, RecursionError):
                            found.add('invalid_manifest')
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            found.add('unreadable_entry')
        issues.update(found)
    try:
        _directory(root.parent)
        if private_terms in observed:
            _external_parent(private_terms, root)
        if any(_stamp(path.lstat()) != stamp for path, stamp in observed.items()):
            issues['changed_entry'] += 1
    except (ValueError, OSError, RuntimeError):
        issues['changed_entry'] += 1
    if not count:
        issues['empty_tree'] += 1
    if not bundle and images != expected:
        issues['provenance_mismatch'] += sum(images.get(k) != expected.get(k) for k in images.keys() | expected.keys())
    scope = sha256(rules.policy + b'\0' + json.dumps(inventory, sort_keys=True).encode()).hexdigest()
    receipt = {'status': 'fail' if issues else 'pass', 'files_scanned': count, 'images': len(images),
               'private_rules': private_terms is not None and 'invalid_private_rules' not in issues,
               'hits': sum(issues.values()), 'findings': dict(sorted(issues.items()))}
    return receipt, scope


def scan_bundle(root: Path, private_terms: Path, snapshot: Path) -> dict:
    """Apply private policy and stage a new bundle for verification on success."""
    return _scan(root, private_terms, snapshot)[0]


def scoped_scan(root: Path, private_terms: Path | None = None) -> tuple[dict, str]:
    """Return a public receipt and an in-memory binding to the policy and input files."""
    return _scan(root, private_terms)


def scan(root: Path, private_terms: Path | None = None) -> dict:
    """Only aggregate counts, categories and policy mode leave the scanner."""
    return scoped_scan(root, private_terms)[0]


def _report_parent(args):
    parent = _external_parent(args.report, args.root)
    if args.private_terms is not None and args.report.resolve() == args.private_terms.resolve():
        raise ValueError('Reserved destination')
    try:
        args.report.lstat()
    except FileNotFoundError:
        return parent
    raise FileExistsError('Report exists')


def _remove_owned(path, owned):
    try:
        if os.path.samestat(owned, path.lstat()):
            path.unlink()
    except FileNotFoundError:
        pass


def _write_report(args, parent, report):
    # Stage beside the destination. Publishing a hard link is atomic and cannot
    # replace an entry created by another process after the checks.
    if not os.path.samestat(parent, _report_parent(args)):
        raise ValueError('Directory changed')
    fd, name = tempfile.mkstemp(dir=args.report.parent)
    staged = Path(name)
    owned = os.fstat(fd)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(report.encode('utf-8'))
        if (not os.path.samestat(parent, _report_parent(args)) or
                not os.path.samestat(owned, staged.lstat())):
            raise ValueError('Destination changed')
        try:
            os.link(staged, args.report)
            if (not os.path.samestat(parent, _external_parent(args.report, args.root)) or
                    not os.path.samestat(owned, args.report.lstat())):
                raise ValueError('Destination changed')
        except FileExistsError:
            raise
        except BaseException:
            _remove_owned(args.report, owned)
            raise
    finally:
        _remove_owned(staged, owned)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--private-terms', type=Path, default=os.environ.get('VFX_PRIVATE_TERMS'),
                        help='External UTF-8 file, one literal per line')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.report:
            parent = _report_parent(args)
        result = scan(args.root, args.private_terms)
        report = json.dumps(result, indent=2) + '\n'
        if args.report:
            _write_report(args, parent, report)
    except (ValueError, OSError, RuntimeError):
        parser.exit(2, 'Cannot scan or write report.\n')
    except KeyboardInterrupt:
        parser.exit(130, 'Interrupted.\n')
    print(report, end='')
    return int(result['status'] != 'pass')


if __name__ == '__main__':
    raise SystemExit(main())
