"""Portable bridge interfaces, dependencies, per-case watchdog and review index."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import tempfile
from typing import Protocol

SAMPLES = (100, 300, 600, 1000, 1600, 2800, 5000)


class SourceAdapter(Protocol):
    def parse(self, source: Path) -> dict: ...


class TargetAdapter(Protocol):
    def emit(self, ir: dict, destination: Path) -> Path: ...


class Probe(Protocol):
    def capture(self, project: Path, destination: Path, timeout_s: float) -> Path: ...


class EngineAdapter(SourceAdapter, TargetAdapter, Probe, Protocol):
    name: str


def fingerprint(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def resolve_contracts(ir, bindings=None):
    """A declaration alone cannot satisfy a runtime requirement."""
    bindings = bindings or {}
    missing = []
    for item in ir['runtime_contracts']:
        bound = bindings.get(item.get('binding'))
        if item['status'] == 'bound' and bound and bound.get('kind') == item['kind'] and bound.get('verified') is True:
            continue
        missing.append({k: item[k] for k in ('layer', 'kind', 'on_missing', 'detail')})
    return missing


def assert_sample_window(ir, times=SAMPLES):
    if any(ms < 0 or ms > ir['window_s']*1000 for ms in times):
        raise ValueError('A sample is outside the simulated window')
    for layer in ir['layers']:
        e = layer['emission']
        if e.get('loop') or e['start_s']+e['span_s']+e['lifetime_s'] > times[-1]/1000:
            raise ValueError('Finite decay requires a non-looping system and a complete observation window')


def run_case(command, *, timeout_s, cwd, log, env=None):
    """One child per case. Save logs even on timeout or nonzero exit."""
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError('Positive timeout required')
    windows = os.name == 'nt'
    with Path(log).open('wb') as output:
        p = subprocess.Popen(list(map(str, command)), cwd=cwd, env=env,
                             stdout=output, stderr=subprocess.STDOUT, start_new_session=not windows)
        try:
            code = p.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            if windows:
                subprocess.run(['taskkill', '/T', '/PID', str(p.pid), '/F'],
                               stdout=output, stderr=subprocess.STDOUT, check=False)
            else:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if p.poll() is None:
                p.kill()
            p.wait()
            raise TimeoutError('Case exceeded its time budget') from None
        if code:
            raise subprocess.CalledProcessError(code, command)


def save_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + '\n'
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(encoded.encode('utf8'))
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@dataclass(frozen=True)
class Evidence:
    playable: bool = False
    approximate: bool = False
    visual_accepted: bool = False
    native_verified: bool = False


class ReviewIndex:
    """Single-writer index. Every decision is scoped to a version and its evidence."""
    def __init__(self, path):
        self.path = Path(path)

    def read(self):
        return json.loads(self.path.read_bytes()) if self.path.exists() else {}

    def invalidate(self, key):
        """Retire an unmeasured snapshot when its shared inputs no longer match."""
        gates = {f'L{i}': 'blocked' for i in range(1, 6)}
        return self.record(dict(id=key, runtime_contracts=[]), gates, playable=False, approximate=False)

    def record(self, ir, gates, *, playable, approximate, reviewer=None, decision=None,
               bindings=None, evidence_hash=None, expected_version=None, private_rules=False):
        if decision is not None and (type(decision) is not bool or not isinstance(reviewer, str) or not reviewer.strip()):
            raise ValueError('A named reviewer and an explicit boolean decision are required')
        if decision is not None and (not playable or not evidence_hash or not expected_version):
            raise ValueError('Visual decisions require a previously recorded playback version')
        if decision is not None and any(gates.get(k) not in ('pass', 'blocked', 'fail')
                                        for k in ('L1', 'L2', 'L3', 'L4', 'L5')):
            raise ValueError('A decision requires all five gate outcomes')
        if decision is True and any(gates[k] != 'pass' for k in ('L1', 'L4', 'L5')):
            raise ValueError('Do not accept a version with failed or blocked input or delivery checks')
        if type(playable) is not bool or type(approximate) is not bool or type(private_rules) is not bool:
            raise ValueError('Evidence and scan flags must be booleans')
        if approximate and not playable:
            raise ValueError('An approximation requires playback evidence')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix('.lock').open('x') as lock:
            try:
                book = self.read()
                key = ir['id']
                version = fingerprint([ir, evidence_hash, bindings, gates, playable, approximate, private_rules])
                old = book.get(key, {})
                if expected_version is not None and (version != expected_version or old.get('version') != version):
                    raise ValueError('Evidence version changed before review')
                if old.get('version') != version:
                    old = {}
                missing = resolve_contracts(ir, bindings)
                audit = list(old.get('reviews', []))
                if any(not isinstance(row, dict) or row.get('version') != version
                       or type(row.get('accepted')) is not bool or not isinstance(row.get('reviewer'), str)
                       or not row['reviewer'].strip() for row in audit):
                    raise ValueError('Invalid review history; do not reuse a stale decision')
                if decision is not None:
                    audit.append(dict(reviewer=reviewer, accepted=decision, version=version))
                approved = bool(evidence_hash and audit and audit[-1]['accepted']
                                and all(gates.get(k) == 'pass' for k in ('L1', 'L4', 'L5')))
                native = playable and bool(evidence_hash) and all(gates.get(k) == 'pass' for k in ('L1', 'L2', 'L3'))
                if native:
                    assert_sample_window(ir)
                flags = Evidence(bool(playable), bool(approximate),
                                 bool(playable and approved and not missing), bool(native and not missing))
                # This is a snapshot for a later human release review, NOT authorization to publish.
                eligible = (flags.native_verified and flags.visual_accepted and not approximate
                            and private_rules and all(gates.get(k) == 'pass' for k in ('L4','L5')))
                book[key] = dict(version=version, evidence=evidence_hash, reviews=audit,
                                 gates=gates, missing=missing, private_rules=private_rules,
                                 eligible_for_release_review=eligible, **asdict(flags))
                save_json(self.path, book)
                return book[key]
            finally:
                lock.close()
                Path(lock.name).unlink(missing_ok=True)
