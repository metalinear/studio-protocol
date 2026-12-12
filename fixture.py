"""Ephemeral, loopback-only test peer for the protocol suite. No paid providers."""
import hashlib
import json
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import UUID, uuid4

VERSION = "0.1.0-draft.2"
BASE = "/local/draft2"
ECHO = "org.metalinear.conformance.echo"


def port(name, kind, many=False):
    return {**({"mediaTypes": ["text/plain"]} if kind == "asset.text" else {}), "id": name, "title": name.capitalize(), "kind": kind, "many": many, "required": True}


NODE = {
    "id": ECHO, "revision": "1.0.0", "title": "Echo", "cost": "free", "generative": False,
    "inputs": [port("source", "asset.text")],
    "outputs": [port("label", "text"), port("copies", "asset.text", many=True)],
    "parameters": [{"id": "label", "title": "Label", "kind": "text", "required": False, "default": ""}],
}


def equivalent(left, right):
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(equivalent(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(equivalent(a, b) for a, b in zip(left, right))
    return isinstance(left, bool) == isinstance(right, bool) and left == right


class Problem(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data, media="application/json"):
        payload = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def lookup(self, store, key):
        try:
            return store[(self.principal, key)]
        except KeyError:
            raise Problem(404, "not_found")

    def dispatch(self):
        if self.path == "/.well-known/metalinear-studio" and self.command == "GET":
            return self.reply(200, {"protocol": "metalinear-studio", "versions": [{
                "version": VERSION, "basePath": BASE, "status": "draft",
                "capabilities": [], "auth": {"method": "bearer-key"},
            }]})
        self.principal = self.headers.get("Authorization")
        if self.principal == "Bearer fixture-a-rotated":
            self.principal = "Bearer fixture-a"
        if self.principal not in {"Bearer fixture-a", "Bearer fixture-b"}:
            raise Problem(401, "unauthorized")
        if not self.path.startswith(BASE + "/"):
            raise Problem(404, "not_found")
        route = self.path[len(BASE):]
        if self.command == "GET" and route == "/nodes":
            return self.reply(200, {"principalId": "account-" + self.principal[-1], "nodes": [NODE]})
        if self.command == "GET" and route.startswith("/assets/"):
            receipt, payload = self.lookup(self.server.assets, route.split("/")[-1])
            return self.reply(200, payload, receipt["mediaType"])
        if self.command == "POST" and route == "/assets":
            if self.headers.get_content_type() != "text/plain":
                raise Problem(415, "unsupported_media_type")
            try:
                self.body.decode("utf-8")
            except UnicodeDecodeError:
                raise Problem(422, "invalid_input")
            receipt = self.store_asset(self.body)
            return self.reply(201, receipt)
        if self.command == "POST" and route == "/jobs":
            status, job = self.submit()
            return self.reply(status, job)
        parts = route.strip("/").split("/")
        if parts[0] == "jobs" and (len(parts) == 2 and self.command == "GET" or
                                  len(parts) == 3 and parts[2] == "cancel" and self.command == "POST"):
            return self.reply(200, self.lookup(self.server.jobs, parts[1]))
        raise Problem(404, "not_found")

    def store_asset(self, payload):
        receipt = {
            "id": uuid4().hex, "mediaType": "text/plain", "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "expiresAt": (datetime.now(timezone.utc) + timedelta(days=2)).isoformat(),
        }
        self.server.assets[(self.principal, receipt["id"])] = (receipt, payload)
        return receipt

    def submit(self):
        try:
            key = UUID(self.headers.get("Idempotency-Key", ""))
            data = json.loads(self.body)
        except (ValueError, UnicodeError):
            raise Problem(400, "invalid_request")
        cache_key = (self.principal, key)
        replay = self.server.accepted.get(cache_key)
        if replay:
            prior, job = replay
            if not equivalent(prior, data):
                raise Problem(409, "idempotency_conflict")
            return 200, job
        if not isinstance(data, dict) or set(data) != {"nodeId", "revision", "inputs", "parameters", "maxCredits"}:
            raise Problem(422, "invalid_input")
        if (data["nodeId"], data["revision"]) != (ECHO, "1.0.0"):
            raise Problem(422, "node_unavailable")
        if type(data["maxCredits"]) not in (float, int) or not 0 <= data["maxCredits"] <= 999999999 or data["maxCredits"] % 1:
            raise Problem(422, "invalid_input")
        inputs, params = data["inputs"], data["parameters"]
        if not isinstance(inputs, dict) or set(inputs) != {"source"} or not isinstance(params, dict):
            raise Problem(422, "invalid_input")
        source = inputs["source"]
        if not isinstance(source, dict) or set(source) != {"assetId"} or not isinstance(source["assetId"], str):
            raise Problem(422, "invalid_input")
        _, payload = self.lookup(self.server.assets, source["assetId"])
        label = params.get("label", "")
        if not isinstance(label, str) or set(params) - {"label"}:
            raise Problem(422, "invalid_input")
        if label == "__studio_fail__":
            job = {"id": uuid4().hex, "state": "failed", "chargedCredits": 0,
                   "error": {"code": "fixture_failed", "message": "Simulated provider rejection."}}
        else:
            receipt = self.store_asset(payload)
            job = {"id": uuid4().hex, "state": "succeeded", "chargedCredits": 0,
                   "assets": [receipt], "outputs": {"copies": [{"assetId": receipt["id"]}] * 2, "label": label}}
        self.server.jobs[(self.principal, job["id"])] = job
        self.server.accepted[cache_key] = (data, job)
        return 201, job

    def handle_request(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
            if size < 0 or size > 1024 * 1024:
                raise Problem(413, "asset_too_large")
            self.body = self.rfile.read(size)
            with self.server.lock:
                self.dispatch()
        except Problem as error:
            self.reply(error.status, {"code": error.code, "message": error.code.replace("_", " ")})

    do_GET = do_POST = handle_request


@contextmanager
def local_peer():
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.jobs, server.assets, server.accepted = {}, {}, {}
        server.lock = threading.Lock()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()
