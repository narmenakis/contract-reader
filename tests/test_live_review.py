"""Run explicitly with CONTRACT_READER_TEST_MODEL set to a locally installed model."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from contract_reader import app


@unittest.skipUnless(os.environ.get("CONTRACT_READER_TEST_MODEL"), "Requires an installed local model")
class LiveReviewTest(unittest.TestCase):
    def test_english_and_greek_appendix(self):
        # Resolve the engine before isolating the document database.
        binary = app.local_engine()
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(app, "root", Path(folder)))
        self.enterContext(patch.object(app, "origin", "http://localhost"))
        self.enterContext(patch.object(app, "local_engine", return_value=binary))
        self.addCleanup(self.stop_runtime)
        client = self.enterContext(TestClient(app.app, base_url=app.origin, headers={"x-session": app.token}))
        app.initialize_library()
        samples = [
            ("Greek", "Customer may close the account anytime. Appendix A governs closure fees.",
             "Appendix A. If Customer closes early, all remaining monthly fees become due within 7 days."),
            ("English", "Ο πελάτης μπορεί να κλείσει τον λογαριασμό οποτεδήποτε. Ισχύει το Παράρτημα Α.",
             "Παράρτημα Α. Όλες οι υπόλοιπες μηνιαίες χρεώσεις καταβάλλονται εντός 7 ημερών από το κλείσιμο."),
        ]
        for language, clause, appendix in samples:
            with self.subTest(language=language):
                key = client.post("/library", data={"pasted":clause + "\n" + appendix}).json()
                path = f"/library/{key}"
                params = {"model":os.environ["CONTRACT_READER_TEST_MODEL"], "language":language, "party":"customer"}
                response = client.post(path + "/review", data=params)
                self.assertEqual(response.status_code, 200, response.text)
                report = response.json()
                self.assertTrue(report["overview"])
                self.assertTrue(any("7" in f["quote"] for f in report["findings"]), report)
                self.assertTrue(report["cards"])
                response = client.post(path + "/chat", data={
                    **params, "question":"What happens to the remaining fees when I close?",
                })
                self.assertEqual(response.status_code, 200, response.text)
                events = [json.loads(line) for line in response.text.splitlines()]
                self.assertTrue(events[-1].get("done"), events[-1])
                saved = client.get(path).json()["chat"]
                self.assertEqual(len(saved), 1)
                self.assertTrue(any("7" in f["quote"] for f in saved[0][1]["findings"]), saved)
                client.delete(path).raise_for_status()

    def stop_runtime(self):
        if app.runtime:
            app.runtime.terminate()
            app.runtime.wait(timeout=30)
            app.runtime = None
