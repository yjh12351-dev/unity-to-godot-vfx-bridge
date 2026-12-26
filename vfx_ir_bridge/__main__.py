"""Convert one Unity prefab, check a clean bundle, or measure the bundled effects."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from jsonschema import ValidationError
from yaml import YAMLError
from .converter import convert, verify_bundle


def _verify(folder, args):
    result = verify_bundle(folder)
    if args.godot and result['status'] == 'pass':
        from adapters.godot4.native_capture import smoke_bundle
        result['godot'] = smoke_bundle(folder, args.timeout)
        result['status'] = result['godot']['status']
    return result


def _private_verify(args):
    from scripts.sanitize_check import scan_bundle
    summary = {'status': 'fail'}
    try:
        with tempfile.TemporaryDirectory(prefix='verify-private-') as tmp:
            snapshot = Path(tmp) / 'bundle'
            summary['scan'] = scan_bundle(args.bundle, args.private_terms, snapshot)
            if summary['scan']['status'] == 'pass':
                result = _verify(snapshot, args)
                summary['status'] = result['status']
                if 'godot' in result:
                    summary['godot'] = {'status': result['godot']['status']}
    except Exception:
        # Verifier errors, effect IDs and runtime diagnostics can contain input data.
        summary['status'] = 'fail'
    code = {'pass': 0, 'blocked': 2, 'fail': 1}[summary['status']]
    print(json.dumps(summary, indent=2), file=sys.stderr if code == 1 else sys.stdout)
    return code


def main(argv=None):
    parser = argparse.ArgumentParser(prog='vfx_ir_bridge', description=__doc__)
    cmds = parser.add_subparsers(dest='command', required=True)
    tool = cmds.add_parser('convert', help='Write an editable scene into a new directory')
    tool.add_argument('prefab', type=Path)
    tool.add_argument('--unity-root', required=True, type=Path, help='Unity Assets directory')
    tool.add_argument('--urp-root', type=Path, help='Optional local URP 14 package directory for unlit shader GUIDs')
    tool.add_argument('--to', choices=['godot'], default='godot')
    tool.add_argument('--name', help='Optional public effect ID; no original name is required')
    tool.add_argument('--strict', action='store_true',
                      help='Fail closed (exit 2, omit effect.tscn) when unresolved runtime contracts remain')
    tool.add_argument('-o', '--output', type=Path, required=True)
    verify = cmds.add_parser('verify', help='Check a converted bundle, or rerender --case demos')
    verify.add_argument('bundle', type=Path, nargs='?')
    verify.add_argument('--case', help='An authored example name or all; updates evidence')
    verify.add_argument('--godot', action='store_true', help='Additionally import and load the bundle in a fresh project')
    verify.add_argument('--timeout', type=float, default=300, help='Seconds per engine invocation')
    verify.add_argument('--private-terms', type=Path, default=os.environ.get('VFX_PRIVATE_TERMS'))
    args = parser.parse_args(argv)
    try:
        if args.command == 'convert':
            data = convert(args.prefab, args.unity_root, args.output, name=args.name, urp_root=args.urp_root,
                           strict=args.strict)
            result = dict(status=data['status'], scene=data['scene'], report='conversion_report.json',
                          layers=len(data['nodes']), approximations=len(data['approximations']),
                          warnings=len(data.get('warnings', [])), runtime_contracts=data['runtime_contracts'])
        else:
            if not math.isfinite(args.timeout) or args.timeout <= 0:
                parser.error('Use a finite positive timeout')
            if bool(args.case) == bool(args.bundle):
                parser.error('Supply a bundle path or --case, not both')
            if args.case:
                from verifier.run_all import CASES, run
                if args.godot or args.case not in (*CASES, 'all'):
                    parser.error('Use --case all or one of: '+', '.join(CASES))
                return run(CASES if args.case == 'all' else [args.case], timeout=args.timeout,
                           refine=0, private=args.private_terms)
            if args.private_terms is not None:
                return _private_verify(args)
            result = _verify(args.bundle, args)
        print(json.dumps(result, indent=2))
        return {'blocked': 2, 'pass': 0, 'converted': 0, 'ok': 0, 'ok_with_warnings': 0}[result['status']]
    except (OSError, RuntimeError, ValueError, ArithmeticError, LookupError, TypeError, AttributeError, AssertionError,
            ValidationError, YAMLError, subprocess.SubprocessError) as exc:
        detail = (exc.message if isinstance(exc, ValidationError) else str(exc))
        print(json.dumps(dict(status='fail', error=type(exc).__name__, detail=detail[:400])), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
