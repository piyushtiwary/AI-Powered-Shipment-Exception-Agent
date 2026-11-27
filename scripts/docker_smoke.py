"""Smoke-test a locally built shipment image from any Docker CLI host."""

import argparse
import json
import os
import secrets
import subprocess
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener


def smoke(image: str) -> None:
    env = {**os.environ, "REVIEWER_API_KEY": secrets.token_urlsafe(32)}

    def docker(*args: str) -> str:
        return subprocess.check_output(["docker", *args], env=env, text=True).strip()

    inventory = docker("run", "--rm", image, "python", "-c", """
import os
from pathlib import Path
assert os.getuid() != 0
assert os.access('data', os.W_OK) and not list(Path('data').iterdir())
assert set(os.listdir()) == {'app', 'alembic', 'alembic.ini', 'requirements.txt',
                             'requirements-ci.txt', 'data'}
files = [p for p in Path('.').rglob('*') if p.is_file()]
assert all(p.suffix in {'.py', '.mako', '.ini', '.txt'} for p in files), files
print(f'Inspected {len(files)} application files as UID {os.getuid()}')
""")
    print(inventory)
    client = build_opener(ProxyHandler({}))
    volume = docker("volume", "create")
    container = ""
    try:
        mount = f"type=volume,src={volume},dst=/app/data"
        runtime = ["--mount", mount, "-e", "LLM_PROVIDER=fake",
                   "-e", "DATABASE_URL=sqlite:////app/data/shipments.db"]
        for command in (["alembic", "upgrade", "head"], ["app.cli", "seed-demo"]):
            docker("run", "--rm", *runtime, image, "python", "-m", *command)
        container = docker("run", "-d", *runtime, "-e", "REVIEWER_API_KEY",
                           "-e", "REVIEWER_ID=smoke-dispatcher", "-p", "127.0.0.1::8000", image)
        address = docker("port", container, "8000/tcp")
        base = f"http://{address}"

        def get(path: str):
            with client.open(base + path, timeout=3) as response:
                return json.load(response)

        deadline = time.monotonic() + 45
        while True:
            try:
                if get("/ready") == {"status": "ready"}:
                    break
            except (URLError, TimeoutError, ConnectionError):
                pass
            if time.monotonic() >= deadline:
                raise RuntimeError("Container readiness timed out")
            time.sleep(0.5)
        assert get("/health") == {"status": "ok"}
        print(docker("exec", container, "python", "-m", "app.cli", "demo", "--approve"))
        records = {row["shipment_id"]: row for row in get("/exceptions")}
        assert set(records) == {"DEMO-LATE", "DEMO-STALE"}
        late = records["DEMO-LATE"]
        assert late["reviewed_by"] == "smoke-dispatcher" and late["status"] == "APPROVED"
        assert late["recommendation"]["alternate_carrier_id"] == "DEMO-EXPRESS"
    finally:
        if container:
            docker("rm", "-f", container)
        docker("volume", "rm", volume)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", help="Local image tag to test")
    smoke(parser.parse_args().image)
