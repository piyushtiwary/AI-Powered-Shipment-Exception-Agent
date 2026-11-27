"""Launch the native service from its prepared environment."""

import subprocess

from bootstrap import PYTHON, ROOT

if __name__ == "__main__":
    if not PYTHON.is_file():
        raise SystemExit("Run scripts/bootstrap.py with Python 3.12 first.")
    try:
        raise SystemExit(subprocess.call(
            [PYTHON, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
            cwd=ROOT,
        ))
    except KeyboardInterrupt:
        pass
