import json
import unittest

from contract_reader import app
from contract_reader.chat_verification import (
    attachment_context, consequential, local_conflict, strip_list_marker, verification_cards, verification_payload,
)


class VerificationTest(unittest.TestCase):
    def test_attachment_states_include_full_document_subsections(self):
        selected = [(1, "4. Colours are governed by Appendix D.")]
        self.assertEqual(attachment_context([("4. See Appendix D.", "digital")], selected, ""), [
            {"attachment": "appendix D", "state": "not_found", "reference_excerpt_ids": [1]},
        ])
        incomplete = [("4. See Appendix D.", "digital"), ("", "Incomplete OCR")]
        self.assertEqual(attachment_context(incomplete, selected, "")[0]["state"], "cannot_confirm")
        present = [("4. See Appendix D.", "digital"), ("D.1. Colour tolerances", "digital")]
        self.assertEqual(attachment_context(present, selected, "")[0]["state"], "found")

    def test_targeted_verification_includes_deposit_and_resignation(self):
        self.assertTrue(consequential("The tenant's deposit is returned after inspection."))
        self.assertTrue(consequential("You must deliver your resignation by hand."))
        self.assertFalse(consequential("The document describes the parties to the agreement."))

    def test_numbered_fee_does_not_create_spurious_warning(self):
        claim = strip_list_marker("4. The fee is EUR 25.")
        self.assertFalse(app.chat_warning(claim, "2. The fee is EUR 25.", set(), set()))
        self.assertEqual(strip_list_marker("4.25 EUR is due."), "4.25 EUR is due.")

    def test_deterministic_rules_flag_deadline_trigger_and_negation(self):
        self.assertTrue(local_conflict(
            "Payment is due within seven days of the closing statement.",
            "The date of the statement does not extend the seven-day payment period.",
        ))
        self.assertTrue(local_conflict(
            "The fee applies only if the customer caused the delay.",
            "The fee applies even if the customer caused the delay.",
        ))
        self.assertTrue(local_conflict(
            "The EUR 2 outage credit cannot be applied to future invoices.",
            "The credit can only be applied to a future invoice.",
        ))
        self.assertTrue(app.chat_warning(
            "Send notice by registered post 60 days before term end.",
            "We must receive notice by registered post at least 60 days before term end.", set(), set(),
        ))

    def test_verifier_receives_cited_text_and_flags_unsupported_claims(self):
        claim = {"line": 2, "text": "Commercial use is not approval.", "refs": [1]}
        findings = [{"quote": "The work includes two design proposals."}, {"quote": "Commercial use does not count."}]
        payload = verification_payload("local", [claim], findings)
        self.assertEqual([item["id"] for item in json.loads(payload["messages"][1]["content"])["excerpts"]], [1])
        unsupported = {"claims": [{"id": 2, "status": "unsupported", "reason": "The citation is about deliverables."}]}
        cards = list(verification_cards([claim], findings, unsupported))
        self.assertEqual(cards[0]["reason"], "The citation is about deliverables.")
        for ref, quote in ((2, "Commercial use does not count."), (1, "This quote is invented"), (1, "")):
            result = {"claims": [{"id": 2, "status": "supported", "ref": ref, "quote": quote}]}
            self.assertEqual(len(list(verification_cards([claim], findings, result))), 1)
        missing_or_malformed = ({}, {"claims": "not a list"}, {"claims": [
            {"id": 2, "status": "supported", "ref": 1, "quote": "two design proposals"},
            {"id": 2, "status": "supported", "ref": 1, "quote": "two design proposals"},
        ]})
        for reply in missing_or_malformed:
            self.assertEqual(len(list(verification_cards([claim], findings, reply))), 1)

    def test_verifier_rejects_invented_approval_deadline_with_source_quote(self):
        claim = {"line": 0, "text": "Approval is due within 30 days.", "refs": [1]}
        findings = [{"quote": "No deadline applies to approval. Payment is due within 30 days of approval."}]
        result = {"claims": [{"id": 0, "status": "contradicted", "ref": 1,
                              "quote": "No deadline applies to approval.", "reason": "The deadline is for payment."}]}
        card, = verification_cards([claim], findings, result)
        self.assertEqual(card["source_quote"], "No deadline applies to approval.")
