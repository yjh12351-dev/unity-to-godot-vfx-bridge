"""Portable bridge interfaces, dependencies, per-case watchdog and review index."""
from __future__ import annotations

from contextlib import contextmanager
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


def effective_layer_end_times(ir):
    """Return worst-case visible end times, including sub-emitter event offsets."""
    layers = {layer['id']: layer for layer in ir.get('layers', [])}
    active = set()
    finished = {}

    def end(name):
        if name in finished:
            return finished[name]
        if name in active:
            raise ValueError('Cyclic graph')
        active.add(name)
        layer = layers[name]
        emission = layer['emission']
        if emission.get('loop'):
            value = math.inf
        else:
            birth_end = emission['start_s'] + emission['span_s']
            if emission.get('bursts'):
                birth_end = max(birth_end, emission.get('delay_s', 0.0)
                                 + max(burst['time_s'] for burst in emission['bursts']))
            value = birth_end + emission['lifetime_s']
            for event in layer.get('sub_emitters', []):
                child = event.get('layer')
                if child not in layers:
                    continue
                trigger = birth_end
                if event.get('event') == 'death':
                    trigger += emission['lifetime_s']
                elif event.get('event') in ('collision', 'trigger'):
                    trigger = math.inf
                value = max(value, trigger + end(child))
        active.remove(name)
        finished[name] = value
        return value

    return {name: end(name) for name in layers}


def active_samples(ir, times=SAMPLES):
    """Return sample times where at least one possible emission is alive."""
    layers = {layer['id']: layer for layer in ir.get('layers', [])}
    parents = {name: [] for name in layers}
    for parent, layer in layers.items():
        for event in layer.get('sub_emitters', []):
            child = event.get('layer')
            if child in parents:
                parents[child].append((parent, event.get('event')))

    def local_birth_windows(emission):
        delay = emission.get('delay_s', 0.0)
        start = emission.get('start_s', 0.0)
        span = emission.get('span_s', 0.0)
        bursts = emission.get('bursts') or []
        windows = []
        # Rate/continuous emission and burst emission can coexist. Keep the
        # interval whenever it is present, then add each discrete burst.
        if not bursts or emission.get('rate_per_s', 0.0) or span:
            windows.append((start, math.inf if emission.get('loop') else start + span))
        windows.extend((delay + burst['time_s'], delay + burst['time_s']) for burst in bursts)
        return windows

    cached = {}

    def birth_windows(name, active=None):
        if name in cached:
            return cached[name]
        active = set() if active is None else active
        if name in active:
            raise ValueError('Cyclic graph')
        active.add(name)
        emission = layers[name].get('emission', {})
        if not parents[name]:
            result = local_birth_windows(emission)
        else:
            result = []
            for parent, event in parents[name]:
                parent_emission = layers[parent].get('emission', {})
                for parent_start, parent_end in birth_windows(parent, active):
                    if event == 'death':
                        offset = parent_emission.get('lifetime_s', 0.0)
                    elif event in ('collision', 'trigger'):
                        result.append((math.inf, math.inf))
                        continue
                    else:
                        offset = 0.0
                    for child_start, child_end in local_birth_windows(emission):
                        result.append((parent_start + offset + child_start,
                                       parent_end + offset + child_end))
        active.remove(name)
        cached[name] = result
        return result

    effective_layer_end_times(ir)  # Validate graph and preserve the shared timing contract.
    active = set()
    for name, layer in layers.items():
        emission = layer.get('emission', {})
        if not emission.get('play_on_awake', True) and not parents[name]:
            continue
        windows = birth_windows(name)
        lifetime = emission.get('lifetime_s', 0.0)
        for ms in times:
            second = ms / 1000
            if any(start <= second < end + lifetime for start, end in windows):
                active.add(ms)
    return active


@contextmanager
def _exclusive_lock(path):
    """Create a fail-closed single-writer lock and remove only our own lock."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        yield path
    finally:
        os.close(descriptor)
        path.unlink(missing_ok=True)


def assert_sample_window(ir, times=SAMPLES):
    if any(ms < 0 or ms > ir['window_s']*1000 for ms in times):
        raise ValueError('A sample is outside the simulated window')
    ends = effective_layer_end_times(ir)
    if any(not math.isfinite(end) or end > times[-1]/1000 for end in ends.values()):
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
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            tmp = Path(f.name)
            f.write(encoded.encode('utf8'))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None:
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
        with _exclusive_lock(self.path.with_suffix('.lock')):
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
