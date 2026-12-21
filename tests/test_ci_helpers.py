from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from scripts import ci_godot_smoke


class GodotSmokeHelperTests(unittest.TestCase):
    def test_output_checker_requires_clean_diagnostics_and_marker(self):
        completed = subprocess.CompletedProcess([], 0, stdout=b'NATIVE_PACK_OK TEXTURES 1 SYSTEMS 1', stderr=b'')
        self.assertIn('NATIVE_PACK_OK', ci_godot_smoke._check_output(completed, 'Demo', 'resource-load'))
        with self.assertRaises(SystemExit):
            ci_godot_smoke._check_output(
                subprocess.CompletedProcess([], 0, stdout=b'ERROR: shader failed', stderr=b''),
                'Demo', 'import')
        with self.assertRaises(SystemExit):
            ci_godot_smoke._check_output(
                subprocess.CompletedProcess([], 1, stdout=b'', stderr=b''), 'Demo', 'import')

    def test_resource_load_requires_native_marker_and_has_bounds(self):
        clean = subprocess.CompletedProcess([], 0, stdout=b'clean', stderr=b'')
        with patch.object(ci_godot_smoke.subprocess, 'run', return_value=clean) as process:
            with self.assertRaises(SystemExit):
                ci_godot_smoke.run(Path('godot'), Path('Demo'), 'resource-load', ('--smoke',))
        command = process.call_args.args[0]
        self.assertIn('--quit-after', command)
        self.assertEqual(process.call_args.kwargs['timeout'], ci_godot_smoke.PROCESS_TIMEOUT_SECONDS)

    def test_process_timeout_is_reported_as_a_smoke_failure(self):
        timeout = subprocess.TimeoutExpired(['godot'], ci_godot_smoke.PROCESS_TIMEOUT_SECONDS)
        with patch.object(ci_godot_smoke.subprocess, 'run', side_effect=timeout):
            with self.assertRaisesRegex(SystemExit, 'timed out'):
                ci_godot_smoke.run(Path('godot'), Path('Demo'), 'resource-load', ('--smoke',))
