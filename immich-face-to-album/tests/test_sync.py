"""End-to-end tests: run the command against a fake Immich.

COMMAND is the program under test, so the same tests also run against the original Python tool
(COMMAND="python -m immich_face_to_album") to check that both behave the same.
"""

import json
import os
import shlex
import signal
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
COMMAND = shlex.split(os.environ.get("COMMAND", str(ROOT / "build/immich-face-to-album")))
KEY = "good-key"


class Immich:
    """Search answers `personIds` with AND logic, two assets per page, like the real server."""

    def __init__(self):
        self.assets = {}
        self.album = []
        self.searches = []
        self.fail_add = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def reply(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def body(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.headers.get("x-api-key") != KEY:
                    self.reply(401, {"message": "Invalid API key"})
                    return None
                return json.loads(raw)

            def do_POST(self):
                q = self.body()
                if q is None:
                    return
                assert self.path == "/api/search/metadata"
                outer.searches.append(q)
                if "albumIds" in q:
                    rows = [{"id": i} for i in outer.album]
                else:
                    rows = [{"id": i, "people": [{"id": p, "name": "Zoë"} for p in a["people"]], "extra": None}
                            for i, a in outer.assets.items()
                            if set(q["personIds"]) <= set(a["people"]) and q.get("type") in (None, a["type"])]
                at = (q["page"] - 1) * 2
                more = str(q["page"] + 1) if at + 2 < len(rows) else None
                self.reply(200, {"albums": {}, "assets": {"items": rows[at:at + 2], "nextPage": more}})

            def do_PUT(self):
                q = self.body()
                if q is None:
                    return
                if outer.fail_add:
                    self.reply(500, {"error": "database is down"})
                    return
                outer.album += [i for i in q["ids"] if i not in outer.album]
                self.reply(200, [{"id": i, "success": True} for i in q["ids"]])

            def do_DELETE(self):
                q = self.body()
                if q is None:
                    return
                outer.album = [i for i in outer.album if i not in q["ids"]]
                self.reply(200, [])

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"


@pytest.fixture()
def immich():
    im = Immich()
    for name, people, kind in [("a1", ["p1"], "IMAGE"), ("a2", ["p1", "p2"], "IMAGE"), ("a3", ["p2"], "VIDEO"),
                               ("a4", ["p1", "p3"], "IMAGE"), ("a5", ["p3"], "IMAGE"), ("a6", ["p1", "p2", "p3"], "VIDEO"),
                               ("a7", ["p1"], "VIDEO")]:
        im.assets[name] = {"people": people, "type": kind}
    yield im
    im.server.shutdown()


@pytest.fixture()
def sync(immich, tmp_path):
    def run(*args, key=KEY):
        return subprocess.run([*COMMAND, "--key", key, "--server", immich.url, "--album", "alb",
                               "--state-file", str(tmp_path / "deep/state.json"), *args],
                              capture_output=True, text=True, timeout=60)
    return run


@pytest.mark.parametrize("args,expected", [
    (["--face", "p1"], "a1 a2 a4 a6 a7"),
    (["--face=p1", "--face", "p2"], "a1 a2 a3 a4 a6 a7"),
    (["--face", "p1", "--face", "p2", "--require-all-faces"], "a2 a6"),
    (["--face", "p1", "--no-other-faces"], "a1 a7"),
    (["--face", "p1", "--face", "p2", "--no-other-faces"], "a1 a2 a3 a7"),
    (["--face", "p1", "--face", "p2", "--require-all-faces", "--no-other-faces"], "a2"),
    (["--face", "p1", "--skip-face", "p2", "--skip-face", "p3"], "a1 a7"),
    (["--face", "p1", "--asset-type", "VIDEO"], "a6 a7"),
])
def test_selection(immich, sync, args, expected):
    r = sync(*args)
    assert r.returncode == 0, r.stdout + r.stderr
    assert sorted(immich.album) == expected.split()


def test_incremental_then_config_change(immich, sync, tmp_path):
    assert "first run or config changed" in sync("--face", "p1").stdout
    saved = json.loads((tmp_path / "deep/state.json").read_text())["alb"]
    assert saved["last_run_at"].endswith("+00:00")
    r = sync("--face", "p1")
    assert f"created after {saved['last_run_at']}" in r.stdout
    assert immich.searches[-1]["createdAfter"] == saved["last_run_at"]
    assert "first run or config changed" in sync("--face", "p2").stdout
    assert "createdAfter" not in immich.searches[-1]
    assert "--full-scan" in sync("--face", "p2", "--full-scan").stdout


def test_config_hash_is_the_python_one(sync, tmp_path):
    """State written by the Python tool must keep working: this hash comes from it."""
    sync("--face", "p2", "--face", "p1", "--skip-face", "p3", "--asset-type", "IMAGE", "--no-other-faces")
    assert json.loads((tmp_path / "deep/state.json").read_text())["alb"]["config_hash"] == "e5b386ed02b52af0"


def test_remove_non_matching(immich, sync):
    immich.album = ["a5", "old", "a1"]
    r = sync("--face", "p1", "--remove-non-matching")
    assert r.returncode == 0 and "Total assets to remove: 2" in r.stdout
    assert sorted(immich.album) == "a1 a2 a4 a6 a7".split()


def test_corrupt_state_means_full_scan(sync, tmp_path):
    (tmp_path / "deep").mkdir()
    (tmp_path / "deep/state.json").write_text("{not json")
    r = sync("--face", "p1")
    assert r.returncode == 0 and "first run" in r.stdout


def test_bad_key_changes_nothing(immich, sync, tmp_path):
    r = sync("--face", "p1", "--remove-non-matching", key="wrong")
    assert r.returncode == 1 and "401" in r.stdout + r.stderr
    assert not (tmp_path / "deep/state.json").exists()


def test_usage_errors(immich, sync):
    assert sync().returncode == 2
    assert sync("--face", "p1", "--asset-type", "GIF").returncode == 2
    assert not immich.searches


@pytest.mark.skipif("COMMAND" in os.environ, reason="deliberate fix over the Python tool")
def test_failed_add_is_retried_in_full(immich, sync, tmp_path):
    immich.fail_add = True
    assert sync("--face", "p1").returncode == 1
    assert not (tmp_path / "deep/state.json").exists()
    immich.fail_add = False
    assert "first run" in sync("--face", "p1").stdout and len(immich.album) == 5


@pytest.mark.skipif("COMMAND" in os.environ, reason="the Python tool ignores SIGTERM as PID 1")
def test_repeats_until_sigterm(immich, tmp_path):
    p = subprocess.Popen([*COMMAND, "--key", KEY, "--server", immich.url, "--album", "alb", "--face", "p1",
                          "--state-file", str(tmp_path / "s.json"), "--run-every-seconds", "1"])
    time.sleep(2.5)
    p.send_signal(signal.SIGTERM)
    assert p.wait(5) == 0
    assert len([q for q in immich.searches if q["page"] == 1]) >= 2
