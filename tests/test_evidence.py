import unittest
from unittest.mock import Mock

from contract_reader.evidence import section_index, verify_claim


class EvidenceTest(unittest.TestCase):
    def test_missing_appendix_prevents_confirmation(self):
        findings = [dict(page=1, quote="See Appendix A for fees.")]
        generate = Mock()
        result = verify_claim("local", "English", "customer", "Cancellation is free.", [1], findings, {}, generate)
        self.assertEqual(result["status"], "needs_review")
        self.assertIn("Appendix A", result["reason"])
        generate.assert_not_called()

    def test_passes_appendix_to_verifier_and_expands_citations(self):
        sections = section_index([["Appendix A. The fee is due within seven days.", ""]])
        findings = [dict(page=1, quote="See Appendix A for fees.")]
        generate = Mock(return_value={"status":"supported", "refs":[1, 2], "impact":"high"})
        result = verify_claim("local", "English", "customer", "The fee is due within seven days.", [1], findings, sections, generate)
        self.assertEqual(result["refs"], [1, 2])
        self.assertEqual(result["impact"], "high")

    def test_conflicting_notice_and_wrong_party_remain_unconfirmed(self):
        pages = [
            ("Section 1. Customer must give 30 days notice.", "digital"),
            ("Section 2. Customer must give 60 days notice.", "digital"),
        ]
        sections = section_index(pages)
        findings = [dict(page=1, quote=pages[0][0])]
        generate = Mock(return_value={"status":"needs_review", "reason":"The clauses conflict on notice and name the customer.", "refs":[1, 2]})
        result = verify_claim("local", "English", "customer", "Provider must give 30 days notice.", [1], findings, sections, generate)
        self.assertEqual(result["status"], "needs_review")
        self.assertIn("conflict", result["reason"])
        self.assertIn(pages[1][0], str(generate.call_args))

    def test_groups_separately_confirmed_closure_consequences(self):
        from contract_reader.evidence import group_closure_cards
        claims = ["Closing immediately ends access.", "All remaining fees are due in seven days.",
                  "A separate written notice prevents renewal."]
        cards = [dict(text=text, refs=[n], status="supported", question="") for n,text in enumerate(claims,1)]
        grouped = group_closure_cards(cards, "English")
        self.assertEqual(grouped[0]["refs"], [1,2,3])
        self.assertEqual(grouped[0]["text"], " ".join(claims))
        self.assertEqual(len(grouped), 1)
