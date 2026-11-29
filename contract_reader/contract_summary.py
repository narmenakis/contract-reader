"""Write a short, cited briefing from the original contractual wording."""
import re

from fastapi import HTTPException

from .clause_review import canonical_amounts, contradiction, normalized
from .overview import REPORT_SCHEMA, supported_values


def summary_entries(findings, cards):
    links = {card["refs"][0]: card["refs"][1:] for card in cards if card.get("refs")}
    priority = [1] if findings else []
    basic_terms = re.compile(r"parties|employer|employee|salary|wages|compensation|duration|term and|start date|"
                             r"rent|purchase price|deliverables|working hours|workplace|μισθο|διαρκεια|τιμημα|συμβαλλομεν")
    priority.extend(i for i, finding in enumerate(findings, 1)
                    if basic_terms.search(normalized(finding["quote"][:180])))
    for card in cards:
        priority.extend(card["refs"])
    priority.extend(range(1, len(findings) + 1))
    entries = {}
    remaining = 9500
    for ref in dict.fromkeys(priority):
        source = findings[ref - 1]
        quote = " ".join(source["quote"].split())
        cost = len(quote) + 80
        if cost <= remaining and quote:
            entries[ref] = {"id": ref, "section": source.get("label") or f"Page {source['page']}", "wording": quote}
            remaining -= cost
    reasons = {card["refs"][0]: card.get("reason") for card in cards if card.get("refs")}
    for ref, entry in entries.items():
        if reasons.get(ref, "") and reasons[ref].startswith(("Referenced attachment unavailable", "Λείπει το παράρτημα")):
            entry["missing_attachment"] = reasons[ref]
        entry["related"] = [n for n in links.get(ref, []) if n in entries]
    return entries


def cited_lines(lines, entries):
    kept = []
    seen = set()
    for line in lines:
        if not isinstance(line, dict):
            continue
        text, refs = line.get("text"), line.get("refs")
        if not isinstance(text, str) or not text.strip() or not isinstance(refs, list) or not refs:
            continue
        if not all(type(n) is int and n in entries for n in refs):
            continue
        # The UI supplies real clause labels. Drop model-written parenthetical IDs.
        text = re.sub(r"\s*\((?:clauses?|sections?|άρθρ(?:ο|α))\s+[\d., A-ZΑ-Ω]+\)", "", text, flags=re.I)
        evidence = " ".join(entries[n]["wording"] for n in refs)
        if re.search(r"\bimmediately\b|αμεσως", normalized(text)) and not re.search(
                r"immediat|as soon as|αμεσ|ευθυς", normalized(evidence)):
            continue
        exit_terms = r"καταγγελ|terminat|clos(?:e[ds]?|ing|ure)|cancel"
        if re.search(exit_terms, normalized(text)) and not re.search(exit_terms, normalized(evidence)):
            continue
        if contradiction(text, evidence) or not supported_values(canonical_amounts(text), canonical_amounts(evidence)):
            continue
        # Sending on time can still be too late when the recipient must receive notice.
        claim = normalized(text)
        if (re.search(r"must receive|postmark is insufficient", normalized(evidence))
                and re.search(r"\b(send|sent|mail|mailed|post|posted)\b|αποστ[εα]|ταχυδρομ", claim)
                and not re.search(r"\breceiv|\barriv|\breach|παραλ[αη]|παραδο|περιελθ", claim)):
            continue
        if claim not in seen:
            kept.append([text.strip(), list(dict.fromkeys(refs))])
            seen.add(claim)

    return kept


def include_price(summary, findings, entries, language):
    # When the writer omits the price, keep the actual fee sentences in the
    # user's language. This avoids synthesizing amounts across different fees.
    currency = re.compile(r"\b(?:EUR|USD|GBP|euros?|dollars?|ευρώ)\b|[€£$]", re.I)
    if not any(currency.search(text) and re.search(r"subscription|activation fee|contract price|τιμημα|προκαταβολ", normalized(text))
               for text, _ in summary["lines"]):
        for ref in sorted(entries):
            heading, _, body = findings[ref-1]["quote"].partition("\n")
            if not re.search(r"standard charges|subscription fees|contract price|τιμημα|pricing|fees and payment",
                             normalized(heading)) or not body:
                continue
            is_greek = bool(re.search("[Α-Ωα-ω]", body))
            if is_greek != (language.casefold() in ("greek", "ελληνικά")):
                continue
            sentences = re.split(r"(?<=[.!?])\s+", " ".join(body.split()))
            prices = [sentence for sentence in sentences if currency.search(sentence)]
            excerpt = " ".join(prices[:3])
            if excerpt and len(excerpt) <= 550:
                summary["lines"].insert(0, [excerpt, [ref]])
                break


def fill_missing_summary(report):
    """Recover a readable overview from exact source passages, including older reports."""
    if not isinstance(report, dict) or not report.get("findings"):
        return
    summary = report.setdefault("summary", {"limited": False, "lines": []})
    if summary.get("lines"):
        return
    topics = (
        r"parties|employer|employs|agreement between|συμβαλλομεν|αναθετει",
        r"salary|compensation|wages|standard charges|contract price|monthly rent|τιμημα|μισθο|αμοιβ",
        r"duration|initial term|start date|employment begins|διαρκεια|εναρξη",
        r"deliverables|scope|working hours|duties|παραδοτε|ωραριο",
    )
    passages = []
    for ref, finding in enumerate(report["findings"], 1):
        quote = " ".join(finding.get("quote", "").split())
        if quote:
            passages.append((ref, quote, normalized(quote[:250])))
    chosen = {}
    for pattern in topics:
        for ref, quote, opening in passages:
            if re.search(pattern, opening):
                chosen.setdefault(quote, ref)
                break
    if not chosen:
        for ref, quote, _ in passages[:3]:
            chosen.setdefault(quote, ref)
    summary["lines"] = []
    for quote, ref in chosen.items():
        if len(quote) > 500:
            end = re.search(r"[.!?;](?=\s)", quote[200:500])
            quote = quote[:201 + end.start()] if end else quote[:500].rsplit(" ", 1)[0] + "…"
        summary["lines"].append([quote, [ref]])
    if summary["lines"]:
        summary["source_excerpts"] = True


def contract_summary(model, language, party, findings, cards, generate):
    """Give the writer original wording with stable source IDs and clause links."""
    entries = summary_entries(findings, cards)
    summary = {"lines": [], "risks": [], "limited": len(entries) < len(findings)}
    if not entries:
        fill_missing_summary({"findings": findings, "summary": summary})
        return summary
    instructions = {
        "lines": (
            "Present the deal to a first-time reader. Identify the contract type and parties by name, then "
            "give the essential facts for that type. For employment cover employer, employee, role, salary "
            "and pay frequency, duration, start date, working hours, location and benefits where stated. "
            "For a lease cover property, rent, deposit and term. For services cover scope, deliverables, "
            "fees and timeline. Adapt to other contracts. Write one compact labeled fact per point. "
            "Keep this overview factual. Reserve contingent penalties, repayment on resignation and other downside clauses for the separate risk analysis."
        ),
        "risks": (
            "Analyze terms that could disadvantage the reader. For each distinct concern state the trigger "
            "and practical downside. Look across linked clauses, including appendices, for costs after "
            "termination, delayed pay, restrictions, one-sided rights, or deadlines that are easy to miss. "
            "A company name, stated salary, work schedule or contract duration alone is not a risk. Explain why each specific condition could hurt this reader. Skip routine facts. Return an empty list if no downside is supported."
        ),
    }
    candidates = []
    for section, instruction in instructions.items():
        try:
            answer = generate(model, f"Write in {language} for {party}. " + instruction +
                              " Cite every supporting source ID in refs. Preserve conditions, amounts and "
                              "deadlines exactly. Omit unstated facts. Keep citations out of the prose.",
                              {"entries": [entries[n] for n in sorted(entries)]}, schema=REPORT_SCHEMA)
        except (HTTPException, ValueError, TypeError):
            continue
        lines = answer.get("lines") if isinstance(answer, dict) else None
        for text, refs in cited_lines(lines if isinstance(lines, list) else [], entries):
            candidates.append({"id":len(candidates)+1, "text":text, "refs":refs, "section":section})
    if candidates:
        schema = {"type":"object", "required":["supported"], "properties":{
            "supported":{"type":"array","items":{"type":"integer"}}}}
        try:
            check = generate(model, "Audit each statement against only its own evidence. Return the IDs "
                             "of statements whose every assertion follows from that evidence AND belongs in its section. In lines keep only deal basics. In risks keep only concrete adverse consequences. Exclude ordinary salary, parties, term and hours from risks unless the point explains a downside. Reject "
                             "changed deadlines, actors, invented obligations, permission changed to "
                             "obligation, or notice sent where receipt is required.",
                             {"statements": candidates, "sources": [entries[n] for n in sorted(
                                 {ref for candidate in candidates for ref in candidate["refs"]})]}, schema=schema)
            accepted = check.get("supported", [])
        except (HTTPException, ValueError, TypeError):
            accepted = []
        ids = {n for n in accepted if type(n) is int} if isinstance(accepted, list) else set()
        for candidate in candidates:
            if candidate["id"] in ids:
                section = candidate["section"]
                # Small models sometimes put penalties into the factual overview.
                # Keep a supported warning even if the separate risk pass missed it.
                if section == "lines" and re.search(
                        r"\b(?:must repay|clawback|forfeit\w*|early termination penalty)\b|"
                        r"υποχρεουται να επιστρεψ|ποινικη ρητρα", normalized(candidate["text"])):
                    section = "risks"
                line = [candidate["text"], candidate["refs"]]
                if line not in summary[section]:
                    summary[section].append(line)
    include_price(summary, findings, entries, language)
    fill_missing_summary({"findings": findings, "summary": summary})
    return summary
