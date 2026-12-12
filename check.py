"""Black-box compatibility checks for Metalinear Studio Backend Protocol draft 2."""
import argparse
import hashlib
import http.client
import json
import os
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import yaml
from jsonschema import Draft202012Validator, FormatChecker

DOC = yaml.safe_load(Path(__file__).with_name("openapi.yaml").read_text())
VERSION = DOC["info"]["version"]
ECHO = "org.metalinear.conformance.echo"
PAYLOAD = "Studio fixture · 24 fps\n".encode()
TERMINAL = {"succeeded", "cancelled", "failed"}


def origin_parts(origin):
    url = urlsplit(origin)
    local = url.hostname in {"127.0.0.1", "localhost", "::1"}
    if (not url.hostname or url.username is not None or url.password is not None
            or url.path not in ("", "/") or url.query or url.fragment
            or not (url.scheme == "https" or local and url.scheme == "http")):
        raise ValueError("Use an HTTPS origin or loopback HTTP, without a path, userinfo, query or fragment.")
    return url


def request(origin, method, path, token=None, data=None, media=None, key=None):
    url = origin_parts(origin)
    connection = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = connection(url.hostname, url.port, timeout=15)
    headers = {}
    if token:
        headers["Authorization"] = "Bearer " + token
    if key:
        headers["Idempotency-Key"] = key
    if isinstance(data, dict):
        data, media = json.dumps(data).encode(), "application/json"
    if media:
        headers["Content-Type"] = media
    try:
        conn.request(method, path, data, headers)
        res = conn.getresponse()
        body = res.read(4 * 1024 * 1024 + 1)
        if len(body) > 4 * 1024 * 1024:
            raise ValueError("Test response exceeds the runner's 4 MiB limit")
        return res.status, res.getheader("Content-Type", "").split(";")[0].lower(), body
    finally:
        conn.close()


def validate(data, schema):
    validator = Draft202012Validator({**schema, "components": DOC["components"]}, format_checker=FormatChecker())
    error = next(validator.iter_errors(data), None)
    if error:
        raise AssertionError(f"Response violates schema at {error.json_path} ({error.validator})")


def schema_ref(name):
    return {"$ref": "#/components/schemas/" + name}


def json_result(reply, status, schema):
    actual, media, raw = reply
    if actual != status or media != "application/json":
        raise AssertionError(f"Expected {status} application/json, received {actual} {media}")
    value = json.loads(raw)
    validate(value, schema)
    return value


class Core(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        reply = request(cls.origin, "GET", "/.well-known/metalinear-studio")
        discovery = json_result(reply, 200, schema_ref("Discovery"))
        offers = discovery["versions"]
        for field in ("basePath", "version"):
            if len({o[field] for o in offers}) != len(offers):
                raise AssertionError("Duplicate discovery " + field)
        selected = next((o for o in offers if o["version"] == VERSION), None)
        if selected is None:
            raise AssertionError(f"Selected backend does not advertise exact version {VERSION}")
        if selected["status"] not in {"draft", "deprecated"}:
            raise AssertionError("Prerelease advertised as stable")
        cls.base, cls.capabilities = selected["basePath"], selected["capabilities"]

    def call(self, method, path, **kwargs):
        kwargs.setdefault("token", self.token)
        return request(self.origin, method, self.base + path, **kwargs)

    def error(self, reply, status, code):
        self.assertEqual(json_result(reply, status, schema_ref("Error"))["code"], code)

    def asset(self):
        reply = self.call("POST", "/assets", data=PAYLOAD, media="text/plain")
        receipt = json_result(reply, 201, schema_ref("Asset"))
        self.check_bytes(receipt)
        return receipt["id"]

    def check_bytes(self, receipt):
        self.assertEqual(receipt["sha256"], hashlib.sha256(PAYLOAD).hexdigest())
        self.assertEqual(receipt["bytes"], len(PAYLOAD))
        self.assertEqual(receipt["mediaType"], "text/plain")
        self.assertGreater(datetime.fromisoformat(receipt["expiresAt"].replace("Z", "+00:00")), datetime.now(timezone.utc))
        self.assertEqual(self.call("GET", "/assets/" + receipt["id"]), (200, "text/plain", PAYLOAD))

    def submission(self):
        return {"nodeId": ECHO, "revision": "1.0.0", "inputs": {"source": {"assetId": self.asset()}},
                "parameters": {}, "maxCredits": 0}

    def post(self, body, key, status):
        return json_result(self.call("POST", "/jobs", data=body, key=key), status, schema_ref("Job"))

    def terminal(self, job, state="succeeded"):
        deadline = time.monotonic() + 30
        while job["state"] not in TERMINAL:
            if time.monotonic() >= deadline:
                self.fail("Echo job did not finish within the 30-second fixture timeout")
            time.sleep(0.2)
            latest = json_result(self.call("GET", "/jobs/" + job["id"]), 200, schema_ref("Job"))
            self.assertEqual(job["id"], latest["id"])
            job = latest
        self.assertEqual(job["state"], state)
        self.assertEqual(job["chargedCredits"], 0)
        return job

    def catalogue(self, token):
        schema = DOC["paths"]["/nodes"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        return json_result(self.call("GET", "/nodes", token=token), 200, schema)

    def test_catalogue(self):
        nodes = self.catalogue(self.token)["nodes"]
        self.assertEqual(len(nodes), len({(n["id"], n["revision"]) for n in nodes}))
        for node in nodes:
            for group in ("inputs", "outputs", "parameters"):
                names = [p["id"] for p in node[group]]
                self.assertEqual(len(names), len(set(names)), f"Repeated ID in {node['id']} {group}")
            for param in node["parameters"]:
                scalar = {"text": {"type": "string"}, "boolean": {"type": "boolean"},
                          "number": {"type": "number"}, "integer": {"type": "integer",
                          "minimum": -(2**53 - 1), "maximum": 2**53 - 1}}[param["kind"]]
                for choice in param.get("choices", []):
                    validate(choice, scalar)
                if "default" in param:
                    validate(param["default"], scalar)
                    if "choices" in param:
                        self.assertIn(param["default"], param["choices"])
            if node["cost"] == "metered":
                self.assertIn("credits-v1", self.capabilities)
        echo = next((n for n in nodes if (n["id"], n["revision"]) == (ECHO, "1.0.0")), None)
        self.assertIsNotNone(echo, "Enable the free test echo node on this deployment")
        self.assertEqual((echo["cost"], echo["generative"]), ("free", False))
        for group, expected in [("inputs", {("source", "asset.text", False, True)}),
                                ("outputs", {("copies", "asset.text", True, True), ("label", "text", False, True)})]:
            self.assertEqual({(p["id"], p["kind"], p["many"], p["required"]) for p in echo[group]}, expected)
        self.assertEqual([(p["id"], p["kind"], p["required"], p.get("default")) for p in echo["parameters"]],
                         [("label", "text", False, "")])

    def test_authentication_and_missing_resources(self):
        self.error(self.call("GET", "/nodes", token=uuid4().hex), 401, "unauthorized")
        for method, path in [("GET", "/nodes"), ("POST", "/assets"), ("GET", "/assets/absent"),
                             ("POST", "/jobs"), ("GET", "/jobs/absent"), ("POST", "/jobs/absent/cancel")]:
            with self.subTest(method=method, path=path):
                self.error(self.call(method, path, token=None), 401, "unauthorized")
        for path in ("/assets/", "/jobs/"):
            self.error(self.call("GET", path + uuid4().hex), 404, "not_found")

    def test_submission_recovery_results_and_cancel(self):
        body, key = self.submission(), str(uuid4())
        job = self.post(body, key, 201)
        # Model a lost acceptance reply: recover using only the original key and payload.
        recovered = self.post(dict(reversed(list(body.items()))), key, 200)
        self.assertEqual(recovered["id"], job["id"])
        self.error(self.call("POST", "/jobs", key=key, data={**body, "parameters": {"label": "changed"}}),
                   409, "idempotency_conflict")
        final = self.terminal(recovered)
        self.assertEqual(final["outputs"]["label"], "")
        refs = final["outputs"]["copies"]
        self.assertIsInstance(refs, list)
        self.assertEqual(len(refs), 2)
        for ref in refs:
            validate(ref, schema_ref("AssetRef"))
        assets = {a["id"]: a for a in final["assets"]}
        self.assertEqual(len(assets), len(final["assets"]))
        self.assertEqual(set(assets), {r["assetId"] for r in refs})
        for receipt in assets.values():
            self.check_bytes(receipt)
        for method, suffix in [("GET", ""), ("POST", "/cancel"), ("POST", "/cancel")]:
            self.assertEqual(json_result(self.call(method, "/jobs/" + final["id"] + suffix),
                                         200, schema_ref("Job")), final)

    def test_retry_payload_identity(self):
        body, key = self.submission(), str(uuid4())
        accepted = self.post(body, key, 201)
        self.assertEqual(self.post({**body, "maxCredits": 0.0}, key, 200)["id"], accepted["id"])
        for change in ({"parameters": {"label": ""}}, {"maxCredits": False}):
            self.error(self.call("POST", "/jobs", key=key, data={**body, **change}), 409, "idempotency_conflict")

    def test_failed_job_and_final_charge(self):
        body, key = self.submission(), str(uuid4())
        body["parameters"]["label"] = "__studio_fail__"
        failed = self.terminal(self.post(body, key, 201), "failed")
        self.assertEqual(failed["error"]["code"], "fixture_failed")
        self.assertEqual(self.post(body, key, 200), failed)
        for method, extra in (("GET", ""), ("POST", "/cancel")):
            self.assertEqual(json_result(self.call(method, "/jobs/" + failed["id"] + extra),
                                         200, schema_ref("Job")), failed)

    def test_key_rotation(self):
        if not self.rotated:
            self.skipTest("Set STUDIO_TEST_ROTATED_TOKEN for same-account recovery checks")
        if self.token == self.rotated:
            self.fail("Supply distinct test credentials for recovery")
        body, key = self.submission(), str(uuid4())
        original = self.post(body, key, 201)
        self.assertEqual(self.catalogue(self.token)["principalId"], self.catalogue(self.rotated)["principalId"])
        replay = json_result(self.call("POST", "/jobs", token=self.rotated, data=body, key=key), 200, schema_ref("Job"))
        self.assertEqual(replay["id"], original["id"])
        final = self.terminal(replay)
        self.assertEqual(json_result(self.call("GET", "/jobs/" + final["id"], token=self.rotated),
                                     200, schema_ref("Job")), final)
        for asset in final["assets"]:
            self.assertEqual(self.call("GET", "/assets/" + asset["id"], token=self.rotated), (200, "text/plain", PAYLOAD))

    def test_rejection_before_acceptance(self):
        self.error(self.call("POST", "/assets", data=b"\xff", media="text/plain"), 422, "invalid_input")
        body, key = self.submission(), str(uuid4())
        self.error(self.call("POST", "/jobs", data=body, key="bad-key"), 400, "invalid_request")
        missing = {"source": {"assetId": uuid4().hex}}
        self.error(self.call("POST", "/jobs", key=key, data={**body, "inputs": missing}), 404, "not_found")
        self.terminal(self.post(body, key, 201))

    def test_concurrent_retries(self):
        body, key = self.submission(), str(uuid4())
        body["parameters"]["label"] = "concurrent"
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: self.call("POST", "/jobs", data=body, key=key), range(2)))
        self.assertEqual(sorted(reply[0] for reply in replies), [200, 201])
        jobs = [json_result(r, r[0], schema_ref("Job")) for r in replies]
        self.assertEqual(jobs[0]["id"], jobs[1]["id"])
        self.assertEqual(self.terminal(jobs[0])["outputs"]["label"], "concurrent")

    def test_invalid_requests(self):
        body = self.submission()
        self.error(self.call("POST", "/jobs", data=body), 400, "invalid_request")
        self.error(self.call("POST", "/jobs", key=str(uuid4()), data=b"{", media="application/json"), 400, "invalid_request")
        for changes, code in [({"revision": "999.0.0"}, "node_unavailable"), ({"inputs": {}}, "invalid_input"),
                              ({"maxCredits": -1}, "invalid_input"), ({"maxCredits": False}, "invalid_input"),
                              ({"maxCredits": 0.5}, "invalid_input"), ({"extra": True}, "invalid_input"), ({"parameters": {"label": 42}}, "invalid_input"),
                              ({"inputs": {"source": [body["inputs"]["source"]]}}, "invalid_input")]:
            with self.subTest(changes=changes):
                self.error(self.call("POST", "/jobs", data={**body, **changes}, key=str(uuid4())), 422, code)

    def test_two_principal_ownership(self):
        if not self.other:
            self.skipTest("Set STUDIO_TEST_OTHER_TOKEN for independent ownership checks")
        self.assertNotEqual(self.catalogue(self.token)["principalId"], self.catalogue(self.other)["principalId"])
        body, key = self.submission(), str(uuid4())
        job = self.post(body, key, 201)
        self.error(self.call("POST", "/jobs", data=body, key=key, token=self.other), 404, "not_found")
        for method, path in [("GET", "/assets/" + body["inputs"]["source"]["assetId"]),
                             ("GET", "/jobs/" + job["id"]), ("POST", "/jobs/" + job["id"] + "/cancel")]:
            self.error(self.call(method, path, token=self.other), 404, "not_found")


class SchemaExamples(unittest.TestCase):
    """Offline checks of published examples and constraints. Never post metered jobs."""

    def test_limits_formats_and_failures(self):
        from fixture import NODE, port
        image = {**port("frames", "asset.image", True), "mediaTypes": ["image/png", "image/jpeg"]}
        node = {**NODE, "cost": "metered", "creditCeiling": 7, "outputs": [image]}
        validate(node, schema_ref("Node"))
        for change in ({"creditCeiling": 0}, {"creditCeiling": 1000000000}, {"cost": "free"},
                       {"outputs": [{**image, "mediaTypes": ["video/mp4"]}]},
                       {"outputs": [{**image, "kind": "text"}]}):
            with self.assertRaises(AssertionError):
                validate({**node, **change}, schema_ref("Node"))
        failed = {"id": "job", "chargedCredits": 0, "state": "failed"}
        for extra in ({}, {"error": {"code": "bad", "message": " "}},
                      {"error": {"code": "bad", "message": "Failed"}, "outputs": {}}):
            with self.assertRaises(AssertionError):
                validate({**failed, **extra}, schema_ref("Job"))

    def test_worked_example(self):
        examples = Path(__file__).with_name("EXAMPLE.md").read_text().split("```json\n")[1:]
        names = ("Discovery", None, "Asset", "Submit", "Job", "Job", "Job", "Error")
        self.assertEqual(len(examples), len(names))
        for block, name in zip(examples, names):
            schema = schema_ref(name) if name else DOC["paths"]["/nodes"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
            validate(json.loads(block.split("```")[0]), schema)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--origin", help="Selected server origin, without an API version path")
    mode.add_argument("--self-test", action="store_true", help="Start a temporary loopback test peer")
    args = parser.parse_args()
    with ExitStack() as stack:
        if args.self_test:
            from fixture import local_peer
            Core.origin = stack.enter_context(local_peer())
            Core.token, Core.other, Core.rotated = "fixture-a", "fixture-b", "fixture-a-rotated"
        else:
            Core.origin = args.origin
            try:
                origin_parts(Core.origin)
            except ValueError as exc:
                parser.error(str(exc))
            Core.token, Core.other = os.getenv("STUDIO_TEST_TOKEN"), os.getenv("STUDIO_TEST_OTHER_TOKEN")
            Core.rotated = os.getenv("STUDIO_TEST_ROTATED_TOKEN")
            if not Core.token:
                parser.error("Set STUDIO_TEST_TOKEN to a test credential for this backend")
        tests = unittest.defaultTestLoader.loadTestsFromTestCase(Core)
        if args.self_test:
            tests.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(SchemaExamples))
        result = unittest.TextTestRunner(verbosity=2).run(tests)
        return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
