import unittest

from contract_reader.retrieval import retrieve


class RetrievalTest(unittest.TestCase):
    def test_late_clause_and_linked_appendix(self):
        clauses = [(i, f"{i}. Records\n" + "Recordkeeping procedures. " * 60) for i in range(1, 14)]
        focus = (14, "14. Cancellation\nEarly closure charges are set in Appendix B.")
        annex = (15, "Appendix B. All remaining fees are due on closure.")
        selected, limited = retrieve([*clauses, focus, annex], "Explain this clause", "explain", len(clauses))
        self.assertTrue(limited)
        self.assertEqual(selected[:2], [focus, annex])

    def test_cross_language_pay_question(self):
        clauses = [(i, "Administrative details. " * 70) for i in range(8)]
        pay = (9, "Salary is EUR 50,000 per year.")
        selected, _ = retrieve([*clauses, pay], "Ποιος είναι ο μισθός μου;")
        self.assertEqual(selected[0], pay)
