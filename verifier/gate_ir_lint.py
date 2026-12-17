"""Gate 1. Schema, resource closure, time domain and motion reproducibility."""
import json
from pathlib import Path
from core.adapter_base import assert_sample_window, fingerprint
from core.particles import compile_particles
from core.validation import validate
from jsonschema.exceptions import ValidationError


def run(ir, case_dir: Path):
    try:
        native = 'source' in ir
        validate(ir, case_dir / 'godot' if native else case_dir)
        assert_sample_window(ir)
        if native:
            from vfx_ir_bridge.converter import verify_bundle
            check = verify_bundle(case_dir / 'godot', preview=True)
            if check['status'] != 'pass' or json.loads((case_dir / 'godot/ir.json').read_bytes()) != ir:
                raise ValueError('Converted scene and IR differ')
            return dict(status='pass', ir_digest=fingerprint(ir), profile='unity_shuriken',
                        layers=len(ir['layers']), resources=len(ir['resources']), contracts=0,
                        approximations=check['approximations'], dependencies=check['dependencies'])
        births = compile_particles(ir)
        if fingerprint(births) != fingerprint(compile_particles(ir)):
            raise ValueError('Non-reproducible spawn events')
        return dict(status='pass',ir_digest=fingerprint(ir),birth_digest=fingerprint(births),
                    layers=len(ir['layers']), particles=len(births['particles']),
                    resources=len(ir['resources']), contracts=len(ir['runtime_contracts']))
    except (ValidationError, ValueError, KeyError, TypeError, OSError, OverflowError) as exc:
        return dict(status='fail', error=type(exc).__name__,
                    field=list(exc.absolute_path) if isinstance(exc,ValidationError) else [],
                    detail=str(exc) if type(exc) is ValueError else 'Invalid input')
