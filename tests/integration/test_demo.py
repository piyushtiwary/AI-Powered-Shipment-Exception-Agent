import io
from urllib.parse import urlsplit

from app.demo import walkthrough


def test_walkthrough_prompts_then_approves_once(demo, monkeypatch, capsys):
    client, _ = demo
    posts = []

    class LocalService:
        def open(self, request, timeout):
            url = urlsplit(request.full_url)
            assert url.netloc == "127.0.0.1:8000"
            path = url.path + ("?" + url.query if url.query else "")
            if request.method == "POST":
                posts.append(path)
            response = client.request(request.method, path, headers=request.headers)
            response.raise_for_status()
            return io.BytesIO(response.content)

    monkeypatch.setattr("app.demo.build_opener", lambda *_: LocalService())
    monkeypatch.setattr("builtins.input", lambda _: "")
    walkthrough(False)
    output = capsys.readouterr().out
    assert "DEMO-HEALTHY skipped" in output
    assert "DEMO-STALE flagged" in output
    assert "DEMO-EXPRESS" in output
    assert "Left pending" in output
    assert all(path.startswith("/shipments/scan-delays") for path in posts)

    walkthrough(True)
    walkthrough(True)
    assert sum(path.endswith("/approve") for path in posts) == 1
    assert "Already reviewed: APPROVED by dispatcher" in capsys.readouterr().out
