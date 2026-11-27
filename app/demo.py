"""Operator walkthrough against the local HTTP service."""

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from app.config import load_settings

SEED_IDS = {"DEMO-HEALTHY", "DEMO-LATE", "DEMO-STALE"}


def walkthrough(auto_approve: bool) -> None:
    key = load_settings().reviewer_api_key.get_secret_value()
    client = build_opener(ProxyHandler({}))

    def request(path: str, method: str = "GET"):
        req = Request("http://127.0.0.1:8000" + path, method=method,
                      headers={"X-API-Key": key} if method == "POST" else {})
        try:
            with client.open(req, timeout=40) as response:
                return json.load(response)
        except HTTPError as exc:
            raise SystemExit(f"{method} {path} returned HTTP {exc.code}: {exc.reason}") from None
        except (URLError, TimeoutError) as exc:
            raise SystemExit(f"Local service unavailable: {exc}. Check scripts/serve.py.") from None

    shipments = {row["id"] for row in request("/shipments")}
    if missing := SEED_IDS - shipments:
        raise SystemExit(f"Run bootstrap first. Missing seed shipments: {sorted(missing)}")

    records = {}
    query = ""
    while True:
        page = request("/shipments/scan-delays" + query, "POST")
        if page["skipped_stale_revisions"]:
            raise SystemExit("Shipment changed during the scan. Run the walkthrough again.")
        for exception_id in page["created_exception_ids"] + page["existing_exception_ids"]:
            record = request(f"/exceptions/{exception_id}")
            if record["status"] == "SUPERSEDED":
                raise SystemExit("Shipment changed during the scan. Run the walkthrough again.")
            if record["shipment_id"] in SEED_IDS:
                records[record["shipment_id"]] = record
        if page["next_cursor"] is None:
            break
        query = "?" + urlencode({"cursor": page["next_cursor"]})

    for shipment_id in sorted(SEED_IDS):
        if shipment_id not in records:
            print(f"{shipment_id} skipped (no delay).")
            continue
        row = records[shipment_id]
        print(f"{shipment_id} flagged: {', '.join(row['reasons'])}; exception {row['id']}")
        if row["status"] != "PENDING_REVIEW":
            print(f"Already reviewed: {row['status']} by {row['reviewed_by']} at {row['reviewed_at']}")

    late = records.get("DEMO-LATE")
    if late is None:
        raise SystemExit("DEMO-LATE has no current proposal.")
    print(f"Provider: {late['provider']} ({late['model']})")
    if late["fallback_code"]:
        print(f"Fallback: {late['fallback_code']}")
    print("Eligible targets:", json.dumps(late["evidence"]["candidates"]))
    print("Proposal:", json.dumps(late["recommendation"], indent=2))
    if late["status"] == "PENDING_REVIEW":
        if not auto_approve:
            try:
                answer = input("Approve this DEMO-LATE proposal? [y/N] ")
            except EOFError:
                answer = ""
            if answer.strip().lower() not in {"y", "yes"}:
                print("Left pending for review.")
                return
        decision = request(f"/exceptions/{late['id']}/approve", "POST")
        print(f"{decision['status']} by {decision['reviewed_by']} at {decision['reviewed_at']}")
