import unittest

from contract_reader.overview import overview


class OverviewTest(unittest.TestCase):
    def test_connects_separate_batches_and_preserves_original_references(self):
        findings = [{"text": f"Term {i}"} for i in range(11)]
        findings[0]["text"] = "Cancel anytime"
        findings[-1]["text"] = "All remaining fees are due"
        for finding in findings:
            finding["quote"] = finding["text"] + " " * 680
        def summarize(model, instruction, data, schema):
            entries = data["entries"]
            if len(entries) == 2 and entries[0]["quote"].startswith("Cancel"):
                return {"lines": [{"text": "Closure accelerates payment", "refs": [1, 2]}]}
            n = len(entries) if entries[-1]["quote"].startswith("All remaining") else 1
            return {"lines": [{"text": entries[n-1]["quote"].strip(), "refs": [n]}]}
        self.assertEqual(overview("local", "English", "Cancellation?", findings, summarize),
                         [("Closure accelerates payment", [1, 11])])

    def test_invalid_references_fall_back_to_verified_findings(self):
        result = overview("local", "Greek", "Price?", [{"text":"50 ευρώ","quote":"50 ευρώ"}],
                          lambda *args, **kwargs: {"lines":[{"text":"Wrong", "refs":[9]}]})
        self.assertEqual(result, [("50 ευρώ", [1])])

    def test_invented_values_cannot_enter_overview_via_valid_citation(self):
        findings = [{"text":"Fee of €25", "quote":"The fee is EUR 25."}]
        for claim in ("The fee is £25.", "The fee is €10000."):
            result = overview("local", "English", "Price?", findings,
                              lambda *args, **kwargs: {"lines":[{"text":claim, "refs":[1]}]})
            self.assertEqual(result, [("Fee of €25", [1])])
