"""End-to-end HTTP checks on disposable localhost servers."""
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from wsgiref.simple_server import WSGIRequestHandler, make_server

from app import create_app
from foundry_wsgi import application

PREFIX = "/ai-foundry/crm-foundry"


class QuietHandler(WSGIRequestHandler):
    def log_message(self, format, *args):
        pass


class HTTPTests(unittest.TestCase):
    def server(self, app):
        server = make_server("127.0.0.1", 0, app, handler_class=QuietHandler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def call(self, base, route, fields=None, **headers):
        body = None if fields is None else urlencode(fields).encode()
        request = Request(base + route, data=body, headers=headers)
        try:
            response = urlopen(request, timeout=4)
        except HTTPError as error:
            response = error
        with response:
            return response.code, response.headers, response.read().decode()

    def submit(self, base, route, **fields):
        status, _, body = self.call(base, route)
        self.assertEqual(status, 200)
        token = re.search(r'name="csrf" value="([^"]+)"', body)[1]
        return self.call(base, route, {"csrf": token, **fields}, Origin=base)

    def test_local_account_contact_and_closed_won_workflow(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        origin = self.server(create_app(Path(temporary.name) / "lab.sqlite3", writable=True))
        status, _, created = self.submit(origin, "/accounts/new", name="Lab Summit Clinic", industry="Healthcare", country="Canada", size="Mid-market", description="Clinic patient scheduling")
        self.assertEqual(status, 200)
        self.assertIn("<h1>Lab Summit Clinic</h1>", created)
        self.assertIn("Lab Analyst", self.submit(origin, "/contacts/new?account_id=9", account_id="9", name="Lab Analyst", role="Analyst", email="analyst@example.com")[2])
        self.assertIn("Lab Rollout", self.submit(origin, "/opportunities/new?account_id=9", account_id="9", name="Lab Rollout", stage="Discovery", value="15000")[2])
        self.assertIn("CAD $149,000", self.call(origin, "/")[2])
        status, _, moved = self.submit(origin, "/opportunities/5/stage", stage="Closed Won")
        self.assertEqual(status, 200)
        self.assertIn("Lab Rollout", moved)
        self.assertIn("CAD $54,000", self.call(origin, "/")[2])
        self.assertEqual(self.call(origin, "/", Host="example.com")[0], 403)

    def test_public_mount_and_source_denial(self):
        def mount(env, start_response):
            if not env["PATH_INFO"].startswith(PREFIX + "/"):
                start_response("404 Not Found", [("Content-Type","text/plain")])
                return [b"Unknown mount"]
            env["SCRIPT_NAME"] = PREFIX
            env["PATH_INFO"] = env["PATH_INFO"][len(PREFIX):]
            return application(env,start_response)

        origin = self.server(mount)
        status, _, overview = self.call(origin, PREFIX + "/")
        self.assertEqual(status, 200)
        self.assertIn(PREFIX + "/styles.css", overview)
        self.assertIn(PREFIX + "/contacts", overview)
        self.assertIn("Read-only demo", overview)
        self.assertEqual(json.loads(self.call(origin, PREFIX + "/healthz")[2]), {"status":"ok"})
        status, headers, css = self.call(origin, PREFIX + "/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", headers["Content-Type"])
        self.assertIn(".hero",css)
        self.assertIn("84.3 / 100", self.call(origin, PREFIX + "/match?account_id=1")[2])
        self.assertEqual(self.call(origin, PREFIX + "/contacts/new", {"name":"Unexpected"})[0],405)
        for filename in ("app.py", "crm.py", "passenger_wsgi.py", "instance/crm.sqlite3", ".git/config"):
            self.assertEqual(self.call(origin, PREFIX + "/" + filename)[0],404)
        self.assertEqual(self.call(origin, "/unrelated-path/")[0],404)
