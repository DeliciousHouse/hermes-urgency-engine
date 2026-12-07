"""Standalone launcher contracts, without touching a real scheduler."""
from contextlib import redirect_stderr
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'urgency_launcher', Path(__file__).resolve().parents[1] / 'scripts' / 'watchdog.py')
assert spec is not None and spec.loader is not None
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)
ENABLED = b'{"name":"hermes-urgency-engine","status":"enabled"}'


class LauncherTests(unittest.TestCase):
    def invoke(self, *results):
        stderr = io.StringIO()
        with patch.object(launcher.subprocess, 'run', side_effect=results) as run, redirect_stderr(stderr):
            status = launcher.main()
        return status, stderr.getvalue(), run.call_args_list

    def test_selects_interpreter_only_for_verified_windows_overlay(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch) / 'venv'
            site = str(root / 'Lib' / 'site-packages')
            executable = root / 'Scripts' / 'python.exe'
            executable.parent.mkdir(parents=True)
            executable.touch()
            for label, platform, prefix, paths, expected in (
                ('active', 'win32', str(root), [site], 'current-python'),
                ('overlaid', 'win32', 'base', [site], str(executable)),
                ('wrong overlay', 'win32', 'base', [str(root.parent / 'other')], 'current-python'),
                ('POSIX', 'linux', 'base', [site], 'current-python'),
                ('missing interpreter', 'win32', 'base', [site], 'current-python'),
            ):
                with self.subTest(label=label):
                    if label == 'missing interpreter':
                        executable.unlink()
                    with patch.multiple(launcher.sys, platform=platform, prefix=prefix,
                                        base_prefix='base', path=paths, executable='current-python'), \
                            patch.dict(os.environ, VIRTUAL_ENV=str(root)):
                        _, _, calls = self.invoke(subprocess.CompletedProcess([], 0, b'[]'))
                    self.assertEqual(calls[0].args[0][0], expected)

    def test_utf8_listing_starts_tick_with_unchanged_budget(self):
        payload = b'[{"name":"caf\xc3\xa9","status":"enabled"},' + ENABLED + b']'
        with patch.dict(os.environ, HERMES_DISABLE_LAZY_INSTALLS='0', LAUNCHER_FIXTURE='keep'), \
                patch.object(launcher.time, 'time', return_value=1000):
            status, stderr, calls = self.invoke(subprocess.CompletedProcess([], 0, payload),
                                                subprocess.CompletedProcess([], 0))
            self.assertEqual(os.environ['HERMES_DISABLE_LAZY_INSTALLS'], '0')
        self.assertEqual((status, stderr), (0, ''))
        before, tick = calls
        self.assertEqual(before.args[0][-4:], ['plugins', 'list', '--enabled', '--json'])
        self.assertFalse(before.kwargs.get('text'))
        self.assertEqual(tick.args[0][-3:], ['urgency', 'watchdog', 'tick'])
        self.assertEqual(before.kwargs['timeout'], 60)
        self.assertEqual(tick.kwargs['timeout'], 180)
        self.assertEqual(tick.kwargs['env']['URGENCY_ENGINE_TICK_DEADLINE'], '1140')
        for call in calls:
            self.assertEqual(call.kwargs['env']['HERMES_DISABLE_LAZY_INSTALLS'], '1')
            self.assertEqual(call.kwargs['env']['LAUNCHER_FIXTURE'], 'keep')

    def test_no_tick_without_valid_enabled_listing(self):
        for code, payload, expected in (
            (0, b'[' + ENABLED.replace(b'enabled', b'disabled') + b']', 0),
            (0, b'[' + ENABLED.replace(b'hermes-urgency-engine', b'other') + b']', 0),
            (0, b'[]', 0),
            (0, b' No plugins installed.\r\n', 0),
            (0, b'private invalid JSON', 1),
            (0, b'\xff', 1),
            (0, b'{}', 1),
            (0, b'[' + ENABLED + b',null]', 1),
            (0, b'[null,' + ENABLED + b']', 1),
            (7, b'[' + ENABLED + b']', 1),
        ):
            with self.subTest(code=code, payload=payload):
                status, stderr, calls = self.invoke(subprocess.CompletedProcess([], code, payload, b'private output'),
                                                    subprocess.CompletedProcess([], 0))
                self.assertEqual((status, len(calls)), (expected, 1))
                if expected:
                    self.assertIn('plugin listing', stderr)
                    self.assertNotIn('private', stderr)
                else:
                    self.assertEqual(stderr, '')

    def test_timeout_names_failed_phase_without_raw_details(self):
        timeout = subprocess.TimeoutExpired(['private command'], 1, b'private output', b'private error')
        status, stderr, calls = self.invoke(timeout)
        self.assertEqual((status, len(calls)), (1, 1))
        self.assertEqual(stderr, 'Urgency watchdog launcher failed during plugin listing: TimeoutExpired.\n')
        status, stderr, calls = self.invoke(subprocess.CompletedProcess([], 0, b'[' + ENABLED + b']'), timeout)
        self.assertEqual((status, len(calls)), (1, 2))
        self.assertEqual(stderr, 'Urgency watchdog launcher failed during tick: TimeoutExpired.\n')