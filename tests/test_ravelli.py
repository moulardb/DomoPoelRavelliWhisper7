from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from app.ravelli import ModuleResponseError, RavelliClient


class ModuleServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), ModuleHandler)
        self.responses: list[dict] = []
        self.requests: list[dict] = []


class ModuleHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        self.server.requests.append(
            {
                "path": self.path,
                "body": body.decode("utf-8"),
                "content_type": self.headers.get("Content-Type"),
            }
        )
        response = self.server.responses.pop(0)
        raw = json.dumps(response.get("payload", {})).encode("utf-8")
        self.send_response(response.get("status", 200))
        for key, value in response.get("headers", {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args) -> None:
        return


class RavelliClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = ModuleServer()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client = RavelliClient(f"127.0.0.1:{self.server.server_port}", timeout=1)

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_register_read_uses_expected_form_fields(self) -> None:
        self.server.responses.append({"payload": {"model": 8, "params": []}})
        payload = self.client.get_registers(2)
        self.assertEqual(payload["model"], 8)
        request = self.server.requests[0]
        self.assertEqual(request["path"], "/ajax/get-registers")
        self.assertEqual(request["content_type"], "application/json; charset=utf-8")
        self.assertEqual(
            parse_qs(request["body"]),
            {"key": ["020"], "category": ["2"]},
        )

    def test_set_register_uses_confirmed_write(self) -> None:
        self.server.responses.append({"payload": {"result": True}})
        self.client.set_register(50, 21)
        request = self.server.requests[0]
        self.assertEqual(request["path"], "/ajax/set-register")
        self.assertEqual(
            parse_qs(request["body"]),
            {
                "key": ["002"],
                "memory": ["1"],
                "regId": ["50"],
                "value": ["21"],
                "result": ["false"],
            },
        )

    def test_set_power_uses_documented_key_022(self) -> None:
        for on in (True, False):
            with self.subTest(on=on):
                self.server.responses.append({"payload": {"result": True}})
                self.client.set_power(on)
                request = self.server.requests[-1]
                self.assertEqual(request["path"], "/ajax/get-registers")
                self.assertEqual(
                    parse_qs(request["body"]),
                    {"key": ["022"], "status": [str(int(on))]},
                )
        with self.assertRaises(ValueError):
            self.client.set_power(1)

    def test_unsafe_writes_are_rejected_before_http(self) -> None:
        for register, value in ((49, 21), (50, 0), (50, 29), (50, 40)):
            with self.subTest(register=register, value=value):
                with self.assertRaises(ValueError):
                    self.client.set_register(register, value)
        self.assertEqual(self.server.requests, [])

    def test_refused_write_raises(self) -> None:
        self.server.responses.append({"payload": {"result": False}})
        with self.assertRaises(ModuleResponseError):
            self.client.set_register(50, 21)

    def test_redirect_is_rejected(self) -> None:
        self.server.responses.append(
            {
                "status": 302,
                "payload": {},
                "headers": {"Location": "http://example.com"},
            }
        )
        with self.assertRaises(ModuleResponseError):
            self.client.get_status()


if __name__ == "__main__":
    unittest.main()
