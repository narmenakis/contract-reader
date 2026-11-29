import asyncio
import io
import threading
import tempfile
import unittest
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
from unittest.mock import patch

from docx import Document
from fastapi.testclient import TestClient
from contract_reader import app


class LibraryTest(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        folder = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.object(app, "root", Path(folder)))
        stack.enter_context(patch.object(app, "port", return_value=12345))
        stack.enter_context(patch.object(app.threading.Timer, "start"))
        stack.enter_context(patch.object(app.uvicorn, "run"))
        app.main()
        self.client = TestClient(app.app, base_url=app.origin)
        self.assertEqual(self.client.get("/library").status_code, 403)
        self.client.headers.update({"x-session": app.token})

    def test_home_serves_assets_loaded_with_the_running_app(self):
        with patch.object(Path, "read_text", side_effect=AssertionError("Reread assets")):
            response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn('id="clearChat"', response.text)

    def test_clear_chat_preserves_contract_and_rejects_pre_clear_answers(self):
        key = self.client.post("/library", data={"pasted": "Payment is EUR 25."}).json()
        other = self.client.post("/library", data={"pasted": "A separate agreement."}).json()
        path = f"/library/{key}"
        snapshot = app.record(key)[2]
        revision = app.record(key)[5]
        report = {"summary": ["Existing review"]}
        answer = {"overview": [["EUR 25.", []]]}
        app.save_result(key, snapshot, "", report)
        app.save_result(key, snapshot, "Original question", answer, revision)
        app.save_result(other, app.record(other)[2], "Other question", answer)

        self.client.delete(path + "/chat").raise_for_status()
        self.client.delete(path + "/chat").raise_for_status()
        detail = self.client.get(path).json()
        self.assertEqual(detail["chat"], [])
        self.assertEqual(detail["report"], report)
        self.assertEqual(detail["pages"], [["Payment is EUR 25.", "text"]])
        self.assertEqual(len(self.client.get(f"/library/{other}").json()["chat"]), 1)
        with self.assertRaises(app.HTTPException) as error:
            app.save_result(key, snapshot, "Started before clearing", answer, revision)
        self.assertEqual(error.exception.status_code, 409)
        app.save_result(key, snapshot, "New question", answer, app.record(key)[5])
        self.assertEqual(self.client.get(path).json()["chat"], [["New question", answer]])

    def test_reopen_report_recovers_missing_or_empty_summary(self):
        quote = "Employment begins on 1 March."
        key = self.client.post("/library", data={"pasted":quote}).json()
        snapshot = app.record(key)[2]
        report = {"findings":[{"quote":quote, "page":1}], "cards":[], "overview":[]}
        for saved in (report, {**report, "summary":{"lines":[], "risks":[]}}):
            app.save_result(key, snapshot, "", saved)
            loaded = self.client.get(f"/library/{key}").json()["report"]
            self.assertEqual(loaded["summary"]["lines"], [[quote, [1]]])
            self.assertTrue(loaded["summary"]["source_excerpts"])
            self.assertEqual(app.json.loads(app.record(key)[3]), saved)

    def test_word_table_review_and_correction(self):
        document = Document()
        document.add_table(rows=1, cols=1).cell(0, 0).text = "Τιμή 50 ευρώ"
        buffer = io.BytesIO()
        document.save(buffer)
        key = self.client.post("/library", files={"file": ("fees.docx", buffer.getvalue())}).json()
        path = f"/library/{key}"
        outputs = [ {"lines": [
            {"text": "Price is 50 euros", "refs": [1]},
            {"text": "Unsupported", "refs": [2]},
        ]}, {"status":"supported", "refs":[1]}, {"lines":[{"text":"Price is 50 euros","refs":[1]}]}, {"lines":[]}, {"supported":[1]}]
        with patch.object(app, "model_api", return_value={"capabilities":["completion"]}), patch.object(app, "generate", side_effect=outputs):
            result = self.client.post(path+"/review", data={"model":"local","language":"English"}).json()
        self.assertEqual(result["model"], "local")
        self.assertEqual(self.client.get(path).json()["report"]["model"], "local")
        self.assertEqual(len(result["findings"]), 1)
        self.assertEqual(result["gaps"], [1])
        self.client.post(path+"/page/0", data={"value":"Τιμή 60 ευρώ"})
        self.assertEqual(self.client.get(path).json()["report"], [])
        self.client.delete(path)
        self.assertEqual(self.client.get("/library").json(), [])

    def test_review_saves_cited_cross_clause_summary(self):
        body = ("1. Closure ends access. Section 2 governs renewal.\n"
                "2. Provider must receive notice 60 days before renewal. A postmark is insufficient.")
        key = self.client.post("/library", data={"pasted": body}).json()
        line = "Closure ends access. To prevent renewal, the provider must receive notice 60 days beforehand."
        def generate(model, instruction, data, schema):
            if "sections" in data:
                return {"clauses": []}
            if "statements" in data:
                return {"supported": [1, 2]}
            if "Present the deal" in instruction:
                return {"lines":[{"text":"The agreement provides account access.", "refs":[1]}]}
            self.assertEqual(data["entries"][0]["related"], [2])
            return {"lines": [
                {"text": "Send notice 60 days before renewal.", "refs": [2]},
                {"text": "Notice takes 90 days.", "refs": [2]},
                {"text": "Invalid reference", "refs": [3]},
                {"text": line, "refs": [1, 2]},
            ]}
        path = f"/library/{key}"
        with patch.object(app, "model_api", return_value={"capabilities":["completion"]}), patch.object(app, "generate", side_effect=generate):
            report = self.client.post(path+"/review", data={"model":"local","language":"English"}).json()
        self.assertEqual(report["summary"], {"lines":[["The agreement provides account access.",[1]]], "risks":[[line,[1,2]]], "limited":False})
        self.assertEqual(report["summary"], self.client.get(path).json()["report"]["summary"])
        self.assertEqual(len(report["coverage"]), 2)

    def test_cancel_interrupts_model_request_and_preserves_saved_report(self):
        key = self.client.post("/library", data={"pasted":"Employment agreement"}).json()
        snapshot = app.record(key)[2]
        app.save_result(key, snapshot, "", {"previous": True})
        entered, stopped = threading.Event(), threading.Event()
        @asynccontextmanager
        async def wait_for_cancel(client, method, path, json):
            self.assertEqual(path, "/api/chat")
            self.assertTrue(json["stream"])
            entered.set()
            try:
                await asyncio.sleep(10)
                yield
            finally:
                stopped.set()

        path = f"/library/{key}/review-stream"
        events = []
        def run_review():
            response = self.client.post(path, data={"model":"local","language":"English"})
            events.extend(app.json.loads(line) for line in response.text.splitlines())

        with patch.object(app, "ensure_runtime"), patch.object(
            app.httpx.AsyncClient, "post", return_value=app.httpx.Response(200, json={"capabilities":["completion"]})
        ), patch.object(app.httpx.AsyncClient, "stream", wait_for_cancel):
            worker = threading.Thread(target=run_review)
            worker.start()
            try:
                self.assertTrue(entered.wait(3))
                job_id = next(job_id for doc, job_id in app.review_jobs if doc == key)
                self.assertTrue(self.client.post(path+"/"+job_id+"/cancel").json()["cancelled"])
                self.assertTrue(stopped.wait(3))
            finally:
                worker.join(12)
        self.assertEqual(events[-1], {"cancelled": True})
        self.assertEqual(self.client.get(f"/library/{key}").json()["report"], {"previous": True})
        self.assertFalse(app.review_jobs)

    def test_chat_is_scoped_to_current_contract(self):
        keys = [self.client.post("/library", data={"pasted": text}).json()
                for text in ("Secret provision A", "Independent provision B")]
        for key, text in zip(keys, ("Secret provision A", "Independent provision B")):
            generated = [
                         {"lines": [{"text": text, "refs": [1]}]}]
            with patch.object(app, "model_api", return_value={"capabilities":["completion"]}), patch.object(app, "generate", side_effect=generated) as generate:
                response = self.client.post(f"/library/{key}/review", data={
                    "model":"local", "language":"English", "question":"What does it say?"})
            self.assertEqual(response.status_code, 200)
            if key == keys[1]:
                self.assertNotIn("Secret provision A", str(generate.call_args_list))
            self.assertEqual(self.client.get(f"/library/{key}").json()["chat"][0][1]["model"], "local")

    def test_long_chat_keeps_appendix_answer_when_summary_omits_it(self):
        body = "Section 1. The customer can cancel anytime.\n" + "Background.\n" * 400
        appendix = "Appendix A. All remaining charges are payable within seven days."
        key = self.client.post("/library", data={"pasted": body + appendix}).json()

        def generate(model, instruction, data, schema):
            if "ready" in instruction:
                return {"ready": True}
            if "entries" in data:
                return {"lines": [{"text": "You can cancel anytime.", "refs": [1]}]}
            contract = data["contract"]
            if "Appendix A" in contract:
                return {"lines": [{"text": "Remaining charges are payable within seven days.", "refs": [1]}]}
            if "Section 1" in contract:
                return {"lines": [{"text": "You can cancel anytime.", "refs": [1]}]}
            return {"lines": []}

        with patch.object(app, "model_api", return_value={"capabilities": ["completion"]}), patch.object(app, "generate", side_effect=generate):
            response = self.client.post(f"/library/{key}/review", data={
                "model": "local", "language": "English", "question": "Do I still owe money if I cancel?",
            })
        self.assertEqual(response.status_code, 200, response.text)
        report = response.json()
        _, refs = next(item for item in report["overview"] if "seven days" in item[0])
        self.assertEqual(report["findings"][refs[0] - 1]["quote"], appendix)

    def test_candidate_preserves_attachment_uncertainty_when_model_omits_it(self):
        pages = [["4. Colour tolerances are in Appendix D.", "digital"], ["", "Incomplete OCR"]]
        with patch.object(app, "read_pdf", return_value=pages):
            key = self.client.post("/library", files={"file": ("example.pdf", b"fixture")}).json()
        with patch.object(app, "CHAT_VERIFICATION", True), patch.object(
            app, "model_api", return_value={"capabilities": ["completion"]}
        ), patch.object(app, "stream_tokens", return_value=iter(["Check the source text."])):
            reply = self.client.post(f"/library/{key}/chat", data={"model": "local", "language": "English",
                                                                  "question": "What does Appendix D say?"})
        result = app.json.loads(reply.text.splitlines()[-1])["result"]
        warning = next(card for card in result["cards"] if "could not confirm" in card["reason"])
        self.assertEqual(result["findings"][warning["refs"][0]-1]["label"], "4")
        self.assertFalse(result["verification_called"])

    def test_candidate_verification_times_out_after_streaming(self):
        key = self.client.post("/library", data={"pasted": "1. Payment is EUR 25."}).json()
        with patch.object(app, "CHAT_VERIFICATION", True), patch.object(
            app, "model_api", return_value={"capabilities": ["completion"]}
        ), patch.object(app, "stream_tokens", return_value=iter(["4. Payment is EUR 25 [1]."])), patch.object(
            app.ReviewJob, "request", side_effect=TimeoutError
        ) as request:
            reply = self.client.post(f"/library/{key}/chat", data={"model": "local", "language": "English",
                                                                  "question": "What is the payment?"})
        events = [app.json.loads(line) for line in reply.text.splitlines()]
        self.assertLess(next(i for i, event in enumerate(events) if "delta" in event),
                        events.index({"status": "Checking key claims…"}))
        request.assert_called_once()
        self.assertEqual(request.call_args.kwargs["deadline"], 12)
        card, = events[-1]["result"]["cards"]
        self.assertEqual(card["reason"], "The cited wording could not be verified.")
        self.assertTrue(events[-1]["result"]["verification_called"])

    def test_stop_chat_during_verification_does_not_save(self):
        key = self.client.post("/library", data={"pasted": "1. Payment is EUR 25."}).json()
        route = f"/library/{key}/chat"
        waiting, closed = threading.Event(), threading.Event()
        events = []

        @asynccontextmanager
        async def upstream(*args, **kwargs):
            waiting.set()
            try:
                await asyncio.sleep(20)
                yield
            finally:
                closed.set()

        def ask():
            reply = self.client.post(route, data={"model": "local", "language": "English",
                                                 "question": "What is the payment?"})
            events.extend(app.json.loads(line) for line in reply.text.splitlines())

        with patch.object(app, "CHAT_VERIFICATION", True), patch.object(
            app, "model_api", return_value={"capabilities": ["completion"]}
        ), patch.object(app, "stream_tokens", return_value=iter(["Payment is EUR 25 [1]."])), patch.object(
            app.httpx.AsyncClient, "stream", upstream
        ):
            worker = threading.Thread(target=ask)
            worker.start()
            try:
                self.assertTrue(waiting.wait(3))
                job_id = next(job for document, job in app.review_jobs if document == key)
                self.assertTrue(self.client.post(f"{route}/{job_id}/cancel").json()["cancelled"])
                self.assertTrue(closed.wait(3))
            finally:
                worker.join(5)
        self.assertEqual(events[-1], {"cancelled": True})
        self.assertEqual(self.client.get(f"/library/{key}").json()["chat"], [])

    def test_stop_chat_closes_ollama_connection_and_discards_partial_answer(self):
        key = self.client.post("/library", data={"pasted": "The fee is EUR 25."}).json()
        route = f"/library/{key}/chat"
        waiting, closed = threading.Event(), threading.Event()
        events = []

        class Response:
            is_error = False

            async def aiter_lines(self):
                yield '{"message":{"content":"Partial answer"}}'
                waiting.set()
                await asyncio.sleep(10)

        @asynccontextmanager
        async def upstream(*args, **kwargs):
            try:
                yield Response()
            finally:
                closed.set()

        def ask():
            reply = self.client.post(route, data={"model": "local", "language": "English",
                                                  "question": "What is the fee?"})
            events.extend(app.json.loads(line) for line in reply.text.splitlines())

        with patch.object(app, "model_api", return_value={"capabilities": ["completion"]}), patch.object(
            app.httpx.AsyncClient, "stream", upstream
        ):
            worker = threading.Thread(target=ask)
            worker.start()
            try:
                self.assertTrue(waiting.wait(3))
                job_id = next(job for document, job in app.review_jobs if document == key)
                self.assertTrue(self.client.post(f"{route}/{job_id}/cancel").json()["cancelled"])
                self.assertTrue(closed.wait(3))
            finally:
                worker.join(12)
        self.assertIn({"delta": "Partial answer"}, events)
        self.assertEqual(events[-1], {"cancelled": True})
        self.assertEqual(self.client.get(f"/library/{key}").json()["chat"], [])

    def test_chat_does_not_compute_fees_or_unrelated_notice_dates(self):
        cases = [
            ("1. The monthly fee is EUR 25. No further fees are due on closure.",
             "I close with six unpaid months left. What do I owe?",
             "No further fees are due on closure [1].", "150.00"),
            ("1. To dispute a bill, give notice 10 calendar days before the end of the billing period.",
             "When is the renewal notice deadline if the term ends on 2027-12-31?",
             "The quoted clause concerns billing disputes [1].", "2027-12-21"),
        ]
        for contract, question, answer, wrong_result in cases:
            with self.subTest(question=question):
                key = self.client.post("/library", data={"pasted": contract}).json()
                def stream(payload):
                    context = app.json.loads(payload["messages"][-1]["content"])
                    self.assertNotIn("calculation", context)
                    yield answer

                with patch.object(app, "model_api", return_value={"capabilities": ["completion"]}), patch.object(
                    app, "stream_tokens", stream
                ):
                    reply = self.client.post(f"/library/{key}/chat", data={
                        "model": "local", "language": "English", "question": question})
                self.assertNotIn(wrong_result, reply.text)
                result = app.json.loads(reply.text.splitlines()[-1])["result"]
                self.assertEqual(result["answer"], answer)
                self.assertFalse(any(card.get("calculated") for card in result["cards"]))

    def test_chat_warning_identifies_notice_receipt_and_missing_attachment(self):
        self.assertIn("requires receipt", app.chat_warning(
            "Send the notice 60 days before renewal.", "Provider must receive notice 60 days before renewal.", set(), set()))
        self.assertIn("no heading", app.chat_warning(
            "The criteria in Appendix B require an audit.", "Appendix B sets criteria.", set(), set()))

    def test_streaming_chat_saves_only_complete_answers(self):
        key = self.client.post("/library", data={"pasted": "The fee is EUR 25."}).json()
        path = f"/library/{key}"
        def interrupted(payload):
            yield "Partial"
            raise ValueError("disconnected")
        data = {"model":"local", "language":"English", "question":"What is the fee?"}
        with patch.object(app,"model_api",return_value={"capabilities":["completion"]}), patch.object(app,"generate",return_value={"status":"supported", "refs":[1]}):
            with patch.object(app,"stream_tokens",side_effect=interrupted):
                self.assertIn('"error": "disconnected"', self.client.post(path+"/chat",data=data).text)
                self.assertEqual(self.client.get(path).json()["chat"], [])
            with patch.object(app,"stream_tokens",return_value=iter(["EUR ", "25 [1]."])):
                events = [app.json.loads(line) for line in self.client.post(path+"/chat",data=data).text.splitlines()]
                self.assertEqual([e["delta"] for e in events if "delta" in e], ["EUR ", "25 [1]."])
                self.assertTrue(events[-1]["done"])
                self.assertEqual(events[-1]["result"]["answer"], "EUR 25 [1].")
                self.assertEqual(self.client.get(path).json()["chat"][0][1]["findings"][0]["quote"], "The fee is EUR 25.")

    def test_chat_cites_whole_clauses_once_and_keeps_markdown(self):
        first = "1. Pay\nSalary is EUR 50.\nPayment is monthly."
        second = "2. Term\nOne year."
        key = self.client.post("/library", data={"pasted":first+"\n"+second}).json()
        answer = "## Pay\n\n- **Salary** is EUR 50 [1].\n- Paid monthly [1].\n[1, 2]"
        def stream(payload):
            excerpts = app.json.loads(payload["messages"][-1]["content"])["excerpts"]
            self.assertEqual(excerpts, ["[1] "+first, "[2] "+second])
            yield answer
        with patch.object(app,"model_api",return_value={"capabilities":["completion"]}), patch.object(
            app,"stream_tokens",stream
        ), patch.object(app,"generate",return_value={"status":"supported","refs":[1]}):
            response = self.client.post(f"/library/{key}/chat", data={
                "model":"local","language":"English","question":"How much?"})
        self.assertIn('"done": true',response.text)
        saved = self.client.get(f"/library/{key}").json()["chat"][0][1]
        self.assertEqual(saved["answer"],answer)
        self.assertEqual(saved["citations"],{"1":1})
        self.assertEqual([f["quote"] for f in saved["findings"]],[first])

    def test_unstructured_model_falls_back_to_cited_prose(self):
        replies = [{"message":{"content":s}} for s in ("", '{"lines":', "Monthly fee of EUR 25 [1]")]
        with patch.object(app,"model_api",side_effect=replies):
            result = app.generate("local", "Summarize", {}, schema=app.REPORT_SCHEMA)
        self.assertEqual(result["lines"], [{"text":"Monthly fee of EUR 25", "refs":[1]}])

    def test_review_ranks_linked_closure_consequence(self):
        clauses = [
            "Customer can close at any time. Appendix A controls payment.",
            "Send a separate notice to prevent renewal.",
            "Closure ends access immediately.",
            "Appendix A. Remaining fees fall due within seven days of closure.",
        ]
        key = self.client.post("/library", data={"pasted":"\n".join(clauses)}).json()
        linked = "Closing ends access and makes remaining fees due within seven days. Separate notice prevents renewal."
        def generate(model, instruction, data, schema):
            if "claim" in data:
                ids = [item["id"] for item in data["evidence"]]
                return {"status":"supported", "impact":"high" if data["claim"] == linked else "medium", "refs":ids}
            if data.get("question", "").startswith("In one cited finding"):
                return {"lines":[{"text":linked, "refs":[1, 2, 3, 4]}]}
            return {"lines":[{"text":"The account can close at any time.", "refs":[1, 4]}]}
        with patch.object(app,"model_api",return_value={"capabilities":["completion"]}), patch.object(app,"generate",side_effect=generate):
            result = self.client.post(f"/library/{key}/review", data={"model":"local","language":"English"}).json()
        first = result["cards"][0]
        self.assertEqual(first["text"], linked)
        self.assertEqual([result["findings"][n-1]["quote"] for n in first["refs"]], clauses)
