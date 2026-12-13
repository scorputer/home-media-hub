"""Test that ``python -m home_media_hub`` runs the CLI."""

import subprocess
import sys

from home_media_hub import __version__


def test_python_dash_m_runs_cli():
    # Run in a separate process, exactly as a user would from a terminal.
    result = subprocess.run(
        [sys.executable, "-m", "home_media_hub", "--version"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0
    assert __version__ in result.stdout
