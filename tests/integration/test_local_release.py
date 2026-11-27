"""Local release acceptance check with two independent Uvicorn processes."""

import json
import multiprocessing
import secrets
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

import uvicorn

ROOT = Path(__file__).resolve().parents[2]


def serve(port):
    uvicorn.run("app.main:app", host="127.0.0.1", port=port, log_level="warning")


@contextmanager
def running_instance(port, request_json):
    process = multiprocessing.get_context("spawn").Process(target=serve, args=(port,))
    process.start()
    try:
        deadline = time.monotonic() + 30
        while process.is_alive() and time.monotonic() < deadline:
            try:
                if request_json("/ready", timeout=1) == {"status": "ready"}:
                    break
            except (URLError, OSError):
                pass
            time.sleep(0.1)
        else:
            raise RuntimeError(f"Release instance failed readiness (exit code {process.exitcode})")
        print(f"Instance {process.pid}: GET /ready -> 200 ready")
        yield
    finally:
        if process.is_alive():
            process.terminate()
        process.join(10)
        if process.is_alive():
            process.kill()
            process.join()
        process.close()


def test_local_release(tmp_path, monkeypatch):
    database = tmp_path / "release.db"
    key = secrets.token_urlsafe(32)
    for name, value in {
        "APP_ENV": "local", "LLM_PROVIDER": "fake", "DATABASE_URL": f"sqlite:///{database.as_posix()}",
        "REVIEWER_ID": "release-dispatcher", "REVIEWER_API_KEY": key,
    }.items():
        monkeypatch.setenv(name, value)

    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT))
    print(f"Local release base {commit}, working tree {'modified' if dirty else 'clean'}")

    def task(*args):
        subprocess.run([sys.executable, "-m", *args], cwd=ROOT, check=True, timeout=60)

    task("alembic", "upgrade", "head")
    with closing(sqlite3.connect(database)) as connection:
        revision, = connection.execute("select version_num from alembic_version").fetchone()
    snapshot = database.read_bytes()
    task("alembic", "upgrade", "head")
    assert database.read_bytes() == snapshot
    print(f"Migration {revision}: exit 0 twice, database identical after repeat")
    task("app.cli", "seed-demo")
    print("Seed task: exit 0")

    client = build_opener(ProxyHandler({}))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    base = f"http://127.0.0.1:{port}"

    def request_json(path, method="GET", body=None, timeout=30):
        headers = {"X-API-Key": key} if method == "POST" else {}
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = Request(base + path, method=method, headers=headers,
                      data=json.dumps(body).encode() if body is not None else None)
        with client.open(req, timeout=timeout) as response:
            assert response.status == (201 if path == "/shipments" else 200)
            return json.load(response)

    with running_instance(port, request_json):
        now = datetime.now(UTC)
        # Sort before the seed IDs so one scan page isolates this release case.
        shipment = {
            "id": f"ACCEPT-{uuid4().hex}", "origin": "BLR", "destination": "DEL",
            "carrier_id": "DEMO-ROAD", "warehouse_id": "DEMO-DEL-FULL", "mode": "road",
            "status": "IN_TRANSIT", "eta": (now + timedelta(days=2)).isoformat(),
            "sla_deadline": (now - timedelta(hours=1)).isoformat(),
            "last_tracking_update": now.isoformat(),
        }
        created = request_json("/shipments", "POST", shipment)
        assert created["id"] == shipment["id"]
        print(f"POST /shipments -> 201 {created['id']}")
        page = request_json("/shipments/scan-delays?limit=1", "POST")
        exception_id, = page["created_exception_ids"]
        path = f"/exceptions/{exception_id}"
        pending = request_json(path)
        assert pending["shipment_id"] == shipment["id"]
        assert pending["status"] == "PENDING_REVIEW" and pending["reasons"] == ["ETA_BREACH"]
        assert pending["provider"] == "fake"
        assert pending["recommendation"]["alternate_carrier_id"] == "DEMO-EXPRESS"
        print(f"Scanned and inspected {exception_id}: ETA_BREACH, fake provider, DEMO-EXPRESS")
        approved = request_json(path + "/approve", "POST")
        assert approved["status"] == "APPROVED" and approved["reviewed_by"] == "release-dispatcher"
        assert datetime.fromisoformat(approved["reviewed_at"]).utcoffset() == timedelta(0)
        print(f"Approved by {approved['reviewed_by']} at {approved['reviewed_at']}")

    with running_instance(port, request_json):
        assert request_json(path) == approved
        print(f"GET {path} -> 200 after restart, complete approved record identical")
