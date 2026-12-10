"""Owned no-agent cron launcher. No plugin imports or absolute source paths."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

# Each Hermes CLI launch can take 20 s to start on Windows. The tick's source
# sync stops at the passed deadline, leaving the reserve for its flush, deadline
# evaluation and child cleanup before the timeout kills it.
LIST_TIMEOUT = 60
TICK_TIMEOUT = 180
TICK_RESERVE = 40


def cli_python():
    # Windows cron may run the script on base Python with the gateway venv
    # overlaid. Its CLI needs the actual venv, not the base interpreter.
    if sys.platform == 'win32' and sys.prefix == sys.base_prefix and (venv := os.environ.get('VIRTUAL_ENV')):
        root = Path(venv)
        python = root / 'Scripts' / 'python.exe'
        if str(root / 'Lib' / 'site-packages') in sys.path and python.is_file():
            return str(python)
    return sys.executable


def main():
    command = [cli_python(), '-m', 'hermes_cli.main']
    # A watchdog must use the committed dependencies, not finish an update.
    env = dict(os.environ, HERMES_DISABLE_LAZY_INSTALLS='1')
    phase = 'plugin listing'
    try:
        # Filter before catalog annotation; disabled rows can exhaust the list timeout.
        result = subprocess.run(command + ['plugins', 'list', '--enabled', '--json'], capture_output=True,
                                timeout=LIST_TIMEOUT, check=False, env=env)
        if result.returncode:
            phase += f' (exit {result.returncode})'
            raise ValueError('listing failed')
        # The host prints a friendly message rather than [] with zero plugins.
        if result.stdout.strip().startswith(b'No plugins installed.'):
            return 0
        plugins = json.loads(result.stdout)
        if not isinstance(plugins, list) or any(
            not isinstance(p, dict) or not isinstance(p.get('name'), str)
            or not isinstance(p.get('status'), str) for p in plugins
        ):
            raise ValueError('invalid listing')
        if not any(p.get('name') == 'hermes-urgency-engine' and p.get('status') == 'enabled' for p in plugins):
            return 0
        deadline = time.time() + TICK_TIMEOUT - TICK_RESERVE
        env = dict(env, URGENCY_ENGINE_TICK_DEADLINE=repr(deadline))
        phase = 'tick'
        return subprocess.run(command + ['urgency', 'watchdog', 'tick'], timeout=TICK_TIMEOUT,
                              check=False, env=env).returncode
    except (subprocess.TimeoutExpired, OSError, ValueError) as exc:
        print(f'Urgency watchdog launcher failed during {phase}: {type(exc).__name__}.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
