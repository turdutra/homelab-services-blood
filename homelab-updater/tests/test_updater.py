"""End-to-end tests of the updater service with fake SSH hosts and a fake TrueNAS."""

import importlib.machinery
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BINARY = os.environ.get("BINARY", str(ROOT.parent / "build/homelab-updater"))
sys.path.insert(0, str(HERE))

from fake_truenas import API_KEY, FakeTrueNAS  # noqa: E402

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class Client:
    """Starts the program and talks to it over HTTP."""

    def __init__(self, env):
        self.env = env
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.start()

    def start(self):
        self.process = subprocess.Popen([BINARY], env={**self.env, "PORT": str(self.port)})
        for _ in range(100):
            try:
                self.get("/health")
                return
            except httpx.ConnectError:
                time.sleep(0.05)
        raise AssertionError("the service did not start")

    def stop(self):
        self.process.terminate()
        assert self.process.wait(5) == 0

    def restart(self, **env):
        self.stop()
        self.env = {**self.env, **env}
        self.start()

    def request(self, method, path, **kw):
        return httpx.request(method, f"http://127.0.0.1:{self.port}{path}", timeout=30, **kw)

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, **kw):
        return self.request("POST", path, **kw)


@pytest.fixture(scope="module")
def truenas(tmp_path_factory):
    d = tmp_path_factory.mktemp("tls")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
                    # Like TrueNAS's own default certificate: self-signed, but not a CA.
                    "-addext", "basicConstraints=critical,CA:FALSE", "-addext", "extendedKeyUsage=serverAuth",
                    "-keyout", d / "key.pem", "-out", d / "cert.pem"], check=True, capture_output=True)
    server = FakeTrueNAS(str(d / "cert.pem"), str(d / "key.pem")).start()
    server.cert = str(d / "cert.pem")
    yield server
    server.stop()


@pytest.fixture()
def client(tmp_path, truenas):
    truenas.reset()
    (tmp_path / "targets.yml").write_text(f"""
check_interval: 6h
targets:
  - id: truenas
    name: TrueNAS apps
    type: truenas
    url: https://127.0.0.1:{truenas.port}
    tls_ca_file: {truenas.cert}
  - id: pi
    name: Raspberry Pi
    type: ssh
    host: pi
  - id: pikvm
    name: PiKVM
    type: ssh
    host: kvm
    user: root
    allow_reboot: false
  - id: offline
    type: ssh
    host: down
""")
    (tmp_path / "id_ed25519").write_text("fake")
    c = Client({
        "PATH": os.environ["PATH"],
        "CONFIG_FILE": str(tmp_path / "targets.yml"),
        "DATA_DIR": str(tmp_path / "data"),
        "SSH_KEY_FILE": str(tmp_path / "id_ed25519"),
        "SSH_BINARY": str(HERE / "fake_ssh.py"),
        "FAKE_SSH_STATE": str(tmp_path / "ssh-state.json"),
        "BRIDGE_TOKEN": TOKEN,
        "TRUENAS_API_KEY": API_KEY,
        "DISABLE_SCHEDULER": "1",
    })
    yield c
    c.stop()


def wait(client, job):
    for _ in range(600):  # up to 60 s: TrueNAS connects retry with backoff
        j = client.get(f"/jobs/{job['id']}", headers=AUTH).json()
        if j["state"] != "running":
            return j
        time.sleep(0.1)
    raise AssertionError(f"job did not finish: {j}")


def targets(client):
    return {t["id"]: t for t in client.get("/targets", headers=AUTH).json()["targets"]}


def check_all(client):
    for tid in ("truenas", "pi", "pikvm", "offline"):
        wait(client, client.post(f"/targets/{tid}/check", headers=AUTH).json())


def test_auth_required(client):
    assert client.get("/targets").status_code == 401
    assert client.get("/targets", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/health").json()["ok"] is True


def test_checks(client):
    assert targets(client)["pi"]["status"] == "unknown"
    check_all(client)
    t = targets(client)
    assert t["truenas"]["updateCount"] == 2 and t["truenas"]["os"] == "TrueNAS-25.10.4"
    jf = next(i for i in t["truenas"]["items"] if i["name"] == "jellyfin")
    assert jf == {"name": "jellyfin", "current": "10.10.3_1.2.0", "available": "10.11.0_1.3.0", "type": "upgrade"}
    assert t["pi"]["status"] == "updates" and t["pi"]["statusLabel"] == "2 updates" and t["pi"]["canUpdate"]
    assert t["pikvm"]["status"] == "ok" and t["pikvm"]["rebootRequired"] and not t["pikvm"]["canReboot"]
    assert t["offline"]["status"] == "error" and "Connection refused" in t["offline"]["error"]
    summary = client.get("/targets", headers=AUTH).json()
    assert summary["updates"] == 4 and summary["machinesWithUpdates"] == 2


def test_ssh_update_and_reboot(client):
    check_all(client)
    job = wait(client, client.post("/targets/pi/update", headers=AUTH, json={}).json())
    assert job["state"] == "succeeded", job["log"]
    assert "Setting up openssl" in job["log"]
    t = targets(client)["pi"]
    assert t["updateCount"] == 0 and t["rebootRequired"] and t["status"] == "ok"
    assert wait(client, client.post("/targets/pi/reboot", headers=AUTH).json())["state"] == "succeeded"


def test_truenas_single_app_then_all(client, truenas):
    check_all(client)
    job = wait(client, client.post("/targets/truenas/update", headers=AUTH, json={"item": "jellyfin"}).json())
    assert job["state"] == "succeeded", job["log"]
    assert "Upgrading jellyfin" in job["log"] and "100% done" in job["log"]
    assert [i["name"] for i in targets(client)["truenas"]["items"]] == ["my-compose"]
    job = wait(client, client.post("/targets/truenas/update", headers=AUTH, json={"item": ""}).json())
    assert job["state"] == "succeeded" and "Pulling new images for my-compose" in job["log"]
    assert targets(client)["truenas"]["updateCount"] == 0


def test_permissions_and_conflicts(client):
    assert client.post("/targets/pikvm/reboot", headers=AUTH).status_code == 403
    assert client.post("/targets/truenas/reboot", headers=AUTH).status_code == 403
    assert client.post("/targets/pi/update", headers=AUTH, json={"item": "openssl"}).status_code == 422
    assert client.post("/targets/nope/check", headers=AUTH).status_code == 404
    first = client.post("/targets/truenas/check", headers=AUTH).json()
    second = client.post("/targets/truenas/check", headers=AUTH)
    assert second.status_code in (200, 409)  # 409 if the first is still running
    wait(client, first)


def test_bad_truenas_key(client):
    client.restart(TRUENAS_API_KEY="wrong")
    job = wait(client, client.post("/targets/truenas/check", headers=AUTH).json())
    assert job["state"] == "failed" and "rejected" in job["log"]


def load_agent():
    path = str(ROOT / "agent" / "homelab-agent")
    loader = importlib.machinery.SourceFileLoader("homelab_agent", path)
    spec = importlib.util.spec_from_loader("homelab_agent", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_agent_parsers():
    agent = load_agent()
    apt = """NOTE: This is only a simulation!
Inst openssl [3.0.15-1~deb12u1] (3.0.16-1~deb12u1 Debian-Security:12/stable-security [arm64])
Inst libnew (1.0-1 Debian:12/stable [arm64])
Conf openssl (3.0.16-1~deb12u1 Debian-Security:12/stable-security [arm64])"""
    assert agent.parse_apt_simulation(apt) == [
        {"name": "openssl", "current": "3.0.15-1~deb12u1", "available": "3.0.16-1~deb12u1"},
        {"name": "libnew", "current": "", "available": "1.0-1"},
    ]
    assert agent.parse_pacman_qu("kvmd 4.20-1 -> 4.21-1\nlinux-rpi-pikvm 6.6.1-1 -> 6.6.2-1 [ignored]\n") == [
        {"name": "kvmd", "current": "4.20-1", "available": "4.21-1"},
        {"name": "linux-rpi-pikvm", "current": "6.6.1-1", "available": "6.6.2-1"},
    ]


def test_ssh_wrapper_rejects_other_commands(tmp_path):
    wrapper = ROOT / "agent" / "homelab-agent-ssh"
    for cmd in ("bash", "check; id", "update && rm -rf /", ""):
        r = subprocess.run(["sh", str(wrapper)], env={"SSH_ORIGINAL_COMMAND": cmd, "PATH": "/usr/bin:/bin"},
                           capture_output=True, text=True)
        assert r.returncode == 2 and "not allowed" in r.stderr
    # Allowed verb, but /etc/homelab-agent.allowed does not list it on this machine.
    r = subprocess.run(["sh", str(wrapper)], env={"SSH_ORIGINAL_COMMAND": "reboot", "PATH": "/usr/bin:/bin"},
                       capture_output=True, text=True)
    assert r.returncode == 3


def reconfigure(client, tmp_path, yml):
    (tmp_path / "targets.yml").write_text(yml)
    return client.post("/reload", headers=AUTH)


def test_truenas_key_files(client, tmp_path, truenas):
    client.restart(TRUENAS_API_KEY="")
    (tmp_path / "main.key").write_text(API_KEY + "\n")
    url = f"https://127.0.0.1:{truenas.port}"
    r = reconfigure(client, tmp_path, f"""
targets:
  - {{id: nas-main, type: truenas, url: "{url}", tls_ca_file: "{truenas.cert}", api_key_file: "{tmp_path / 'main.key'}"}}
  - {{id: nas-missing, type: truenas, url: "{url}", tls_ca_file: "{truenas.cert}", api_key_file: "{tmp_path / 'nope.key'}"}}
  - {{id: nas-env, type: truenas, url: "{url}", tls_ca_file: "{truenas.cert}", api_key_env: NAS_ENV_KEY}}
""")
    assert r.status_code == 200 and r.json()["targets"] == 3
    assert wait(client, client.post("/targets/nas-main/check", headers=AUTH).json())["state"] == "succeeded"
    job = wait(client, client.post("/targets/nas-missing/check", headers=AUTH).json())
    assert job["state"] == "failed" and "cannot read api_key_file" in job["log"]
    job = wait(client, client.post("/targets/nas-env/check", headers=AUTH).json())
    assert job["state"] == "failed" and "NAS_ENV_KEY" in job["log"]
    client.restart(NAS_ENV_KEY=API_KEY)
    assert wait(client, client.post("/targets/nas-env/check", headers=AUTH).json())["state"] == "succeeded"


def test_inline_secrets_rejected(client, tmp_path):
    r = reconfigure(client, tmp_path, "targets:\n  - {id: nas, type: truenas, url: 'https://x', api_key: '1-abc'}\n")
    assert r.status_code == 422 and "do not put 'api_key'" in r.json()["detail"]
    assert client.get("/health").json()["ok"] is False
    r = reconfigure(client, tmp_path,
                    "targets:\n  - {id: nas, type: truenas, url: 'https://x', api_key_file: /a, api_key_env: B}\n")
    assert r.status_code == 422 and "not both" in r.json()["detail"]


def test_tls_is_always_checked(client, tmp_path, truenas):
    url = f"https://127.0.0.1:{truenas.port}"
    r = reconfigure(client, tmp_path, f"""
targets:
  - {{id: untrusted, type: truenas, url: "{url}"}}
  - {{id: unverified, type: truenas, url: "{url}", verify_tls: false}}
  - {{id: renamed, type: truenas, url: "{url}", tls_ca_file: "{truenas.cert}", tls_server_name: other.example}}
  - {{id: named, type: truenas, url: "{url}", tls_ca_file: "{truenas.cert}", tls_server_name: localhost}}
  - {{id: plain, type: truenas, url: "http://127.0.0.1:{truenas.port}"}}
""")
    assert r.status_code == 200
    logs = {i: wait(client, client.post(f"/targets/{i}/check", headers=AUTH).json()) for i in
            ("untrusted", "unverified", "renamed", "named", "plain")}
    assert logs["named"]["state"] == "succeeded", logs["named"]["log"]
    assert all(logs[i]["state"] == "failed" for i in ("untrusted", "unverified", "renamed", "plain"))
    assert "certificate" in logs["untrusted"]["log"] and "certificate" in logs["renamed"]["log"]
    assert "tls_ca_file" in logs["unverified"]["log"] and "https" in logs["plain"]["log"]
    assert truenas.logins == 1  # the key was only ever sent to the verified server


def test_malformed_update_body_updates_nothing(client, truenas):
    for body in ("{", "[]", '{"item": 5}', '"x"'):
        assert client.post("/targets/truenas/update", headers=AUTH, content=body).status_code == 422
    assert "app.upgrade" not in truenas.calls


def test_state_survives_restart(client, tmp_path):
    copies = set(Path("/tmp").glob("ssh-key-*"))
    wait(client, client.post("/targets/pi/check", headers=AUTH).json())
    before = targets(client)["pi"]
    client.restart()
    after = targets(client)["pi"]
    assert after["items"] == before["items"] and after["checkedAt"] == before["checkedAt"]
    assert set(Path("/tmp").glob("ssh-key-*")) == copies  # the private key copy is gone


def test_python_state_file_is_read(client, tmp_path):
    client.stop()
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data/state.json").write_text(json.dumps({
        "pi": {"kind": "apt", "os": "Debian", "items": [{"name": "a", "current": "1", "available": "2"}], "rebootRequired": True,
               "error": "", "checkedAt": "2026-11-06T10:00:00.123456+00:00"},
        "offline": {"error": "down", "checkedAt": "2026-11-06T10:00:00+00:00"}}))
    client.start()
    t = targets(client)
    assert t["pi"]["statusLabel"] == "1 update" and t["pi"]["rebootRequired"] and t["pi"]["checkedLabel"].endswith(" d ago")
    assert t["offline"]["status"] == "error" and t["offline"]["error"] == "down"


def test_scheduler_and_notifications(client):
    seen = []

    class Ntfy(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.headers["Title"], self.headers["Authorization"],
                         self.rfile.read(int(self.headers["Content-Length"])).decode()))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Ntfy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client.restart(DISABLE_SCHEDULER="0", FIRST_CHECK_DELAY="0", NTFY_URL=f"http://127.0.0.1:{server.server_port}/topic", NTFY_TOKEN="tk")
    for _ in range(100):
        if len(seen) >= 2 and all(t["status"] not in ("unknown", "running") for t in targets(client).values()):
            break
        time.sleep(0.1)
    server.shutdown()
    assert sorted(seen) == [("Raspberry Pi: 2 update(s)", "Bearer tk", "New: openssl, raspi-firmware"),
                            ("TrueNAS apps: 2 update(s)", "Bearer tk", "New: jellyfin, my-compose")]


def test_stops_at_once_during_a_job(client, tmp_path):
    slow = tmp_path / "slow-ssh"
    slow.write_text("#!/bin/sh\nprintf 'step 1\\rstep 2\\r\\nlast'\nsleep 30\n")
    slow.chmod(0o755)
    client.restart(SSH_BINARY=str(slow))
    job = client.post("/targets/pi/update", headers=AUTH).json()
    assert client.post("/targets/pi/check", headers=AUTH).status_code == 409
    time.sleep(0.5)
    assert client.get(f"/jobs/{job['id']}", headers=AUTH).json()["log"] == "step 1\nstep 2"
    start = time.time()
    client.restart()
    assert time.time() - start < 3
