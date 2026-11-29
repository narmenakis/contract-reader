"""Resolve contract references, verify claims and calculate explicit obligations."""
import re
import hashlib

from .overview import supported_values

HEADING = re.compile(r"(?im)^\s*(appendix|annex|schedule|exhibit|attachment|section|παράρτημα|άρθρο)\s+([\w-]+)(?=[. :–—]|$)")
REFERENCE = re.compile(r"\b(appendix|annex|schedule|exhibit|attachment|section|παράρτημα|άρθρο)\s+([\w-]+)", re.I)
CHECK_SCHEMA = {
    "type": "object", "required": ["status", "reason", "impact", "title", "question", "refs"],
    "properties": {
        "status": {"enum": ["supported", "needs_review"]},
        "reason": {"type": "string"},
        "impact": {"enum": ["high", "medium", "low"]},
        "title": {"type": "string"},
        "question": {"type": "string"},
        "refs": {"type": "array", "items": {"type": "integer"}},
    },
}


def section_index(pages):
    indexed = {}
    for page, (text, _) in enumerate(pages, 1):
        starts = list(HEADING.finditer(text))
        for i, match in enumerate(starts):
            end = starts[i+1].start() if i+1 < len(starts) else len(text)
            key = tuple(word.casefold() for word in match.groups())
            indexed.setdefault(key, []).append((page, text[match.start():end].strip()))
    return indexed


def related_sources(sources, sections):
    evidence = list(dict.fromkeys(sources))
    missing = set()
    for _, quote in sources:
        for match in REFERENCE.finditer(quote):
            key = tuple(word.casefold() for word in match.groups())
            if key in sections:
                for page, text in sections[key]:
                    excerpt = (page, text[:1700])
                    if excerpt not in evidence:
                        evidence.append(excerpt)
            else:
                missing.add(match[0])
    return evidence, sorted(missing)


def verify_claim(model, language, party, claim, refs, findings, sections, generate):
    original = [(findings[n-1]["page"], findings[n-1]["quote"]) for n in refs if 1 <= n <= len(findings)]
    evidence, missing = related_sources(original, sections)
    # Give the checker nearby clauses on the same topic, including exceptions
    # that are stated elsewhere without an explicit section reference.
    topics = re.compile(r"\w*(?:cancel|renewa|terminat|notice|payment|closure|ακύρω|ανανέω|καταγγελ|ειδοποί|πληρωμ)\w*", re.I)
    terms = {word.casefold() for word in topics.findall(claim + " " + " ".join(q for _,q in original))}
    if terms:
        for excerpts in sections.values():
            for page, quote in excerpts:
                quote = quote[:1700]
                if (page, quote) not in evidence and terms.intersection(word.casefold() for word in topics.findall(quote)):
                    evidence.append((page, quote))
    evidence = evidence[:8]
    quote_text = " ".join(quote for _, quote in evidence)
    verdict = {}
    if evidence and not missing and supported_values(claim, quote_text):
        verdict = generate(
            model,
            f"Check this claim in {language} for {party}. Verify party, trigger, amount, deadline and consequence. "
            "Check whether definitions or exceptions change the outcome. Mark needs_review if any material "
            "part lacks support or creates a conflict. Cite each clause needed, using the evidence IDs. "
            "Rank high for time-sensitive obligations, material costs or loss of rights or access. "
            "Give a short topic title and one practical follow-up question, or an empty question. Keep the reason to one sentence.",
            {"claim": claim, "evidence": [{"id": i, "text": text} for i, (_,text) in enumerate(evidence,1)]},
            schema=CHECK_SCHEMA,
        )
    ids = verdict.get("refs")
    valid = isinstance(ids,list) and ids and all(type(n) is int and 1 <= n <= len(evidence) for n in ids)
    chosen = [evidence[n-1] for n in dict.fromkeys(ids)] if valid else []
    confirmed = bool(valid and verdict.get("status") == "supported"
                     and supported_values(claim, " ".join(text for _,text in chosen)))
    if confirmed:
        for page, quote in chosen:
            if (page, quote) not in original:
                findings.append(dict(page=page, quote=quote, text=claim))
                refs = [*refs, len(findings)]
    reason = verdict.get("reason") or "The cited wording did not confirm this claim."
    if missing:
        reason = "Referenced source unavailable: " + ", ".join(missing)
    return dict(text=claim, refs=refs, status="supported" if confirmed else "needs_review",
                reason="" if confirmed else reason, title=verdict.get("title") or "",
                impact=verdict.get("impact", "medium"), question=verdict.get("question") or "")


def closure_sources(batches):
    closing = re.compile(r"clos(?:e|ing|ure)|cancel|terminat|ακύρω|κλείσιμ|καταγγελ", re.I)
    renewal = re.compile(r"renew|ανανέω", re.I)
    sources = list(dict.fromkeys((page, quote) for batch in batches for page, quote in batch
                                 if closing.search(quote) or renewal.search(quote)))
    if len(sources) < 3 or not any(renewal.search(quote) for _, quote in sources):
        return []
    return sources if sum(len(quote) for _, quote in sources) < 6500 else []


def group_closure_cards(cards, language):
    """Keep independently checked consequences together when the model splits them."""
    patterns = (
        r"access|αρχεία|πρόσβαση",
        r"remaining fees|remaining monthly|υπόλοιπ|οφειλ",
        r"renew|ανανέω",
    )
    selected = []
    for pattern in patterns:
        item = next((card for card in cards if card["status"] == "supported"
                     and re.search(pattern, card["text"], re.I)), None)
        if item is None:
            return cards
        if item not in selected:
            selected.append(item)
    if len(selected) == 1:
        return cards
    greek = language.casefold() in ("greek", "ελληνικά")
    grouped = dict(
        title="Τι συνεπάγεται το κλείσιμο του λογαριασμού" if greek else "What happens when you close the account",
        text=" ".join(card["text"] for card in selected),
        refs=list(dict.fromkeys(ref for card in selected for ref in card["refs"])),
        status="supported", impact="high", reason="",
        question=next((card["question"] for card in selected if card["question"]), ""),
    )
    return [grouped, *(card for card in cards if card not in selected)]


def identify_sources(findings):
    for finding in findings:
        content = f'{finding["page"]}:{finding["quote"]}'
        finding["source_id"] = hashlib.sha256(content.encode()).hexdigest()[:20]
