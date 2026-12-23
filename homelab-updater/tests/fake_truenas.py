"""Minimal fake of the TrueNAS 25.x JSON-RPC 2.0 WebSocket API (/api/current) for tests."""

import asyncio
import json
import ssl
import threading

from websockets.asyncio.server import serve

API_KEY = "1-goodkey"


class FakeTrueNAS:
    def __init__(self, certfile: str, keyfile: str):
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(certfile, keyfile)
        self.ctx.minimum_version = ssl.TLSVersion.TLSv1_3  # all the Blood client speaks
        self.port = None
        self.reset()

    def reset(self):
        self.apps = {
            "jellyfin": {"version": "1.2.0", "human_version": "10.10.3_1.2.0", "upgrade_available": True,
                         "image_updates_available": False},
            "my-compose": {"version": "1.0.0", "human_version": "custom", "upgrade_available": False,
                           "image_updates_available": True},
            "immich": {"version": "1.5.0", "human_version": "1.130.0_1.5.0", "upgrade_available": False,
                       "image_updates_available": False},
        }
        self.jobs = {}
        self.calls = []
        self.logins = 0

    def handle(self, method, params, session):
        self.calls.append(method)
        if method == "auth.login_with_api_key":
            self.logins += 1
            session["auth"] = params[0] == API_KEY
            return session["auth"]
        if not session.get("auth"):
            raise PermissionError("Not authenticated")
        if method == "system.version":
            return "TrueNAS-25.10.4"
        if method == "app.query":
            return [{"name": n, "id": n, **a} for n, a in self.apps.items()]
        if method == "app.upgrade_summary":
            return {"latest_human_version": "10.11.0_1.3.0", "upgrade_human_version": "10.11.0_1.3.0"}
        if method in ("app.upgrade", "app.pull_images"):
            job_id = len(self.jobs) + 1
            self.jobs[job_id] = {"app": params[0], "polls": 0}
            return job_id
        if method == "core.get_jobs":
            job_id = params[0][0][2]
            job = self.jobs[job_id]
            job["polls"] += 1
            done = job["polls"] >= 2
            if done:
                self.apps[job["app"]].update(upgrade_available=False, image_updates_available=False)
            return [{"id": job_id, "state": "SUCCESS" if done else "RUNNING", "error": None,
                     "progress": {"percent": 100 if done else 40, "description": "done" if done else "Pulling"}}]
        raise KeyError(method)

    async def _conn(self, ws):
        session = {}
        async for raw in ws:
            msg = json.loads(raw)
            try:
                reply = {"jsonrpc": "2.0", "id": msg["id"], "result": self.handle(msg["method"], msg["params"], session)}
            except Exception as e:
                reply = {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32000, "message": str(e)}}
            # An unrelated notification first, like the real server can send.
            await ws.send(json.dumps({"jsonrpc": "2.0", "method": "collection_update", "params": {}}))
            await ws.send(json.dumps(reply))

    def start(self):
        ready = threading.Event()

        async def main():
            self.loop = asyncio.get_running_loop()
            self.stopped = asyncio.Event()
            async with serve(self._conn, "127.0.0.1", 0, ssl=self.ctx) as server:
                self.port = server.sockets[0].getsockname()[1]
                ready.set()
                await self.stopped.wait()

        self.thread = threading.Thread(target=lambda: asyncio.run(main()), daemon=True)
        self.thread.start()
        ready.wait(10)
        return self

    def stop(self):
        # Shut the event loop down cleanly before interpreter exit.
        self.loop.call_soon_threadsafe(self.stopped.set)
        self.thread.join(10)
