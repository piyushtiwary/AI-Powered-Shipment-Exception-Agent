"""Prepare the interview demo using the Python 3.12 standard library."""

import os
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def main() -> None:
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("Run bootstrap.py with Python 3.12.")
    if not PYTHON.is_file():
        venv.EnvBuilder(with_pip=True).create(VENV)
    subprocess.run([PYTHON, "-c", "import sys; sys.exit(sys.version_info[:2] != (3, 12))"],
                   check=True)
    for args in (
        ["pip", "install", "-r", "requirements.txt", "-c", "requirements-ci.txt"],
        ["app.cli", "init-demo-settings"],
        ["alembic", "upgrade", "head"],
        ["app.cli", "seed-demo"],
    ):
        subprocess.run([PYTHON, "-m", *args], cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
