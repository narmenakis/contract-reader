import unittest
from unittest.mock import Mock

from contract_reader.clause_review import contradiction, numbered_clauses, review_clauses


class ClauseReviewTest(unittest.TestCase):
    def test_summary_requires_evidence_for_exit_trigger(self):
        from contract_reader.contract_summary import cited_lines
        entries = {3: {"wording":"Το υπόλοιπο καταβάλλεται μετά την έγκριση."}}
        self.assertEqual(cited_lines([{"text":"Σε περίπτωση καταγγελίας το υπόλοιπο καταβάλλεται.",
                                      "refs":[3]}], entries), [])

    def test_rejects_material_reversals_in_either_language(self):
        for claim, quote in [
            ("The liability is capped", "Η ευθύνη ισχύει χωρίς ανώτατο όριο."),
            ("The client has non-exclusive rights.", "Η εταιρεία αποκτά αποκλειστικό δικαίωμα."),
            ("Η εταιρεία έχει μη αποκλειστική άδεια.", "The client receives an exclusive license."),
        ]:
            self.assertTrue(contradiction(claim, quote), claim)

    def test_multiline_clauses_stay_together_and_omissions_are_visible(self):
        pages = [
            ["Άρθρο 3. Τίμημα\nΗ έγγραφη έγκριση είναι προϋπόθεση πληρωμής.\nΆρθρο 4. Συναντήσεις\nΣυνεννόηση.", "digital"],
            ["Άρθρο 10. Παραλαβή\nΗ έγκριση του άρθρου 3 εξαρτάται από τα κριτήρια του Παραρτήματος Β.", "digital"],
        ]
        clauses = numbered_clauses(pages)
        model = Mock(return_value={"clauses":[
            {"id":1,"status":"material","party":"","trigger":"","effect":"Payment requires written approval.","exceptions":""},
            {"id":3,"status":"material","party":"","trigger":"","effect":"The appendix sets the criteria.","exceptions":""},
        ]})
        events = list(review_clauses("local","English","designer",clauses,[],model))
        self.assertEqual([e["progress"]["completed"] for e in events if "progress" in e], [0, 3])
        self.assertEqual(events[0]["progress"]["total"], 3)
        cards, coverage = events[-1]["result"]
        self.assertEqual([c["status"] for c in coverage], ["material","needs_review","needs_review"])
        attachment = next(card for card in cards if card["title"]=="Άρθρο 10")
        self.assertIn("Β", attachment["reason"])
        self.assertEqual(attachment["refs"], [3,1])
        self.assertIn("προϋπόθεση", clauses[0][2])

    def test_suppresses_inverted_explanation(self):
        clauses = [(1,"Άρθρο 9","Η Συνεργάτιδα καλύπτει χωρίς ανώτατο όριο τις αξιώσεις τρίτων.")]
        model = Mock(return_value={"clauses":[
            {"id":1,"status":"material","party":"","trigger":"","effect":"Defense costs are capped.","exceptions":""},
        ]})
        cards, coverage = list(review_clauses("local","English","designer",clauses,[],model))[-1]["result"]
        self.assertEqual(cards[0]["explanation"], "")
        self.assertIn("χωρίς ανώτατο όριο", cards[0]["text"])
        self.assertEqual(coverage[0]["status"], "needs_review")

    def test_two_benchmark_pdfs_expose_all_planted_risk_clauses(self):
        from pathlib import Path
        import pypdfium2 as pdf
        cases = [
            ("akti-epta-design-agreement-el.pdf", 16,
             ["Άρθρο 3","Άρθρο 5","Άρθρο 6","Άρθρο 7","Άρθρο 9","Άρθρο 10","Άρθρο 13","Άρθρο 14"]),
            ("north-quay-storage-agreement-en.pdf", 17,
             ["3","A.1","A.2","6","7","9","12","A.3"]),
        ]
        folder = Path(__file__).resolve().parents[1] / "output" / "pdf"
        for filename, count, required in cases:
            with self.subTest(filename=filename), pdf.PdfDocument(folder / filename) as doc:
                pages = [(page.get_textpage().get_text_bounded(),"digital") for page in doc]
                clauses = numbered_clauses(pages)
                self.assertEqual(len(clauses), count)
                routine = lambda model, instruction, data, schema: {"clauses":[
                    {"id":record["id"],"status":"routine","party":"","trigger":"","effect":"","exceptions":""}
                    for record in data["sections"]]}
                cards, coverage = list(review_clauses("local","English","reader",clauses,[],routine))[-1]["result"]
                self.assertEqual(len(coverage),count)
                self.assertTrue(set(required) <= {c["title"] for c in cards})
                self.assertTrue(all(c["status"] == "needs_review" for c in cards))
