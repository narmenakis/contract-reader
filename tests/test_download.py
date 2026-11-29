import unittest
from unittest.mock import patch

import httpx

from contract_reader import app


class DownloadTest(unittest.TestCase):
    def simulate(self, last_event):
        observed = []
        class Events(httpx.SyncByteStream):
            def __iter__(self):
                yield b'{"status":"pulling layer","completed":50,"total":100}\n'
                observed.append(app.pull_status())
                yield last_event
        transport = httpx.MockTransport(lambda req: httpx.Response(200, stream=Events()))
        client = httpx.Client(base_url="http://localhost", transport=transport)
        with patch.object(app, "ensure_runtime"), patch.object(app.httpx, "Client", return_value=client), patch.object(app, "download_state", {}):
            app.download_model("test-model")
            self.assertEqual(observed[0]["completed"], 50)
            self.assertEqual(observed[0]["total"], 100)
            return app.pull_status()

    def test_completion(self):
        self.assertEqual(self.simulate(b'{"status":"success"}\n')["state"], "done")

    def test_interruption(self):
        self.assertEqual(self.simulate(b'')["state"], "error")

    def test_registry_error(self):
        self.assertEqual(self.simulate(b'{"error":"model unavailable"}\n')["label"], "model unavailable")

    def test_cancel_during_setup(self):
        def setup(progress):
            self.assertEqual(app.cancel_download()["state"], "cancelling")
            progress("Downloading local engine", 10, 100)
        with patch.object(app, "ensure_runtime", side_effect=setup), patch.object(app, "download_state", {"state": "running"}), patch.object(app, "cancel_requested", app.threading.Event()):
            app.download_model("example")
            self.assertEqual(app.pull_status()["state"], "cancelled")

    def test_remove_selected_model(self):
        def handle(request):
            self.assertEqual(request.method, "DELETE")
            self.assertEqual(request.url.path, "/api/delete")
            self.assertEqual(app.json.loads(request.content), {"model": "example"})
            return httpx.Response(200)
        client = httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(handle))
        with patch.object(app, "ensure_runtime"), patch.object(app.httpx, "Client", return_value=client), patch.object(app, "download_state", {"state": "done", "model": "example"}):
            self.assertEqual(app.remove_model("example"), {"removed": "example"})
            self.assertEqual(app.pull_status()["state"], "idle")
