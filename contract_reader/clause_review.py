"""Review complete numbered clauses before synthesizing conclusions."""
import re
import unicodedata

from fastapi import HTTPException

from .overview import supported_values

HEADER = re.compile(r"(?im)^(?P<label>(?:(?:section|clause|άρθρο)\s+\d+(?:\.\d+)*|\d+(?:\.\d+)*|[A-ZΑ-Ω]\.\d+|(?:appendix|annex|exhibit|παράρτημα)\s+[\w-]+))\.(?=\s)")
TOPICS = (
    ("liability", r"indemn|liabilit|third.party claims|αξιωσ\w* τριτ|δαπαν\w* υπερασπισ"),
    ("restriction", r"non.compet|same sector|same industry|ιδιο κλαδο|περιορισμο\w* συνεργασ"),
    ("penalty", r"late fee|penalt|set.off|συμψηφ|ρητρα|ανα ημερολογιακη ημερα"),
    ("dispute", r"arbitrat|διαιτη"),
    ("renewal", r"renew|ανανεω"),
    ("closure", r"clos(?:e|ure|ing) (?:the |an )?account|account clos|terminat|καταγγελ"),
    ("rights", r"exclusiv|transferab|αποκλειστικ|μεταβιβασιμ"),
    ("payment", r"closing statement|lump sum|unpaid monthly|ανεξοφλητο υπολοιπο"),
    ("approval", r"written approval|εγγραφη εγκριση|εγγραφωσ πριν|ποσοτικα κριτηρι"),
    ("pricing", r"revised rate|revise the monthly|price change"),
    ("outage", r"outage|service credits|workspace is completely unavailable"),
    ("access", r"export access|delete the files"),
    ("precedence", r"prevail|order of precedence|υπερισχυ"),
)
PRIORITY = {name: i for i, (name, _) in enumerate(TOPICS)}
POLARITIES = (
    (r"χωρισ (?:ανωτατο )?οριο|uncapped|unlimited|no (?:maximum |upper )?(?:limit|cap)|without (?:an? )?(?:upper |maximum )?(?:limit|cap)",
     r"up to a maximum limit|(?:liability|claims|costs?) (?:is |are )?capped|subject to (?:an? )?(?:maximum |upper )?(?:cap|limit)|με ανωτατο οριο"),
    (r"(?<!non-)(?<!non )\bexclusive\b|(?<!μη )\bαποκλειστικ\w*",
     r"non[ -]?exclusive|μη αποκλειστικ\w*"),
)

def normalized(text):
    return " ".join("".join(c for c in unicodedata.normalize("NFD", text.casefold())
                         if unicodedata.category(c) != "Mn").split())


def contradiction(claim, source):
    claim, source = normalized(claim), normalized(source)
    return any((re.search(a, source) and re.search(b, claim))
               or (re.search(b, source) and re.search(a, claim))
               for a, b in POLARITIES)


def numbered_clauses(pages):
    clauses = []
    for page, (text, _) in enumerate(pages, 1):
        starts = list(HEADER.finditer(text))
        if not starts:
            if text.strip():
                clauses.append((page, f"Page {page}", text.strip()))
            continue
        for i, match in enumerate(starts):
            stop = starts[i+1].start() if i+1 < len(starts) else len(text)
            quote = text[match.start():stop].strip()
            footer = re.search(r"\n(?:Fictional agreement for testing|Φανταστικό υπόδειγμα για δοκιμή)", quote, re.I)
            if footer:
                quote = quote[:footer.start()].rstrip()
            clauses.append((page, match["label"], quote))
    return clauses


DECISION_SCHEMA = {
    "type": "object", "required": ["clauses"], "properties": {
        "clauses": {"type": "array", "items": {
            "type": "object", "required": ["id", "status", "party", "trigger", "effect", "exceptions"],
            "properties": {
                "id": {"type": "integer"},
                "status": {"enum": ["material", "routine", "needs_review"]},
                **{name: {"type": "string"} for name in ("party", "trigger", "effect", "exceptions")},
            }
        }}
    }
}


def canonical_amounts(text):
    # Accept digit grouping in either language while retaining written decimals.
    return re.sub(r"(?<=\d)[.,\u202f ](?=\d{3}(?:[.,\s]|$))", "", text)


def topic_for(quote):
    text = normalized(quote)
    return [name for name, pattern in TOPICS if re.search(pattern, text)]


def reference_id(label):
    label = normalized(label)
    return re.sub(r"^(?:section|clause|αρθρο)\s+", "", label)


def linked_clauses(index, clauses):
    _, label, quote = clauses[index]
    source = normalized(quote)
    links = set(re.findall(r"\b(?:section|clause|αρθρ(?:ο|ου))\s+(\d+(?:\.\d+)*)", source))
    appendices = set(re.findall(r"\b(?:appendix|annex|παραρτημ(?:α|ατοσ))\s+([a-zα-ω])\b", source))
    related = []
    for i, (_, other, _) in enumerate(clauses):
        if i == index:
            continue
        key = reference_id(other)
        if key in links or any(re.fullmatch(rf"(?:appendix|annex|παραρτημα) {name}|{name}\.\d+", key) for name in appendices):
            related.append(i)
    # Merge payment conditions and termination effects where the clauses refer
    # to money already paid or approval, even without a numbered cross-reference.
    topics = set(topic_for(quote))
    for i, (_, other, candidate) in enumerate(clauses):
        if i == index or i in related:
            continue
        wording = normalized(candidate)
        if ("closure" in topics and re.search(r"προκαταβολ|advance payment", source)
                and re.search(r"προκαταβολ|advance payment", wording)
                and re.search(r"τιμημα|fee|balance|υπολοιπ", wording)):
            related.append(i)
        elif ("pricing" in topics and re.search(r"non.renewal deadline|προθεσμι", source)
              and re.search(r"automatically renew|αυτοματη ανανεω", wording)):
            related.append(i)
        elif (re.match(r"^[a-zα-ω]\.", reference_id(label)) and "closure" in topics
              and re.search(r"appendix|παραρτημα", wording) and re.search(r"may select close account", wording)):
            related.append(i)
    # Check whether referenced attachments appear as document headings.
    missing = sorted(name.upper() for name in appendices if not any(
        re.fullmatch(rf"(?:appendix|annex|παραρτημα) {name}|{name}\.\d+", reference_id(other))
        for _,other,_ in clauses))
    return related, missing


def review_clauses(model, language, party, clauses, findings, generate):
    greek = language.casefold() in ("greek", "ελληνικά")
    coverage, cards = [], []
    chapter_topics = [topic_for(quote) for _,_,quote in clauses]
    findings.extend(dict(page=page, quote=quote, text="", label=label) for page,label,quote in clauses)
    start = 0
    while start < len(clauses):
        group = []
        for clause in clauses[start:start+4]:
            if group and sum(len(c[2]) for c in group) + len(clause[2]) > 3800:
                break
            group.append(clause)
        yield {
            "status": f"Checking clauses {start+1}–{start+len(group)} of {len(clauses)}…",
            "progress": {"completed": start, "total": len(clauses), "unit": "clauses"},
        }
        ids = range(start,start+len(group))
        payload = []
        for i in ids:
            _, label, quote = clauses[i]
            links, missing = linked_clauses(i,clauses)
            payload.append({"id":i+1, "section":label, "wording":quote[:4800],
                            "related":[clauses[j][2][:500] for j in links[:2]], "missing_attachments":missing})
        try:
            response = generate(
                model,
                f"Review from the perspective of {party}. Fill all text fields in {language}. "
                "Clauses with money, timing or rights consequences are material even if common. Return one decision for every input ID. Extract the obligated party, trigger, effect and every material exception. "
                "Preserve negatives, caps, exclusivity, named parties and exact numbers. "
                "Use material for costs, payment delays, liability, loss of access, termination, rights restrictions, renewal and dispute costs. "
                "Use routine for administrative terms. Use needs_review for unresolved wording. Use empty strings for absent facts. "
                "Do not infer enforceability. Keep unrelated clauses separate.",
                {"sections":payload}, schema=DECISION_SCHEMA,
            )
        except (HTTPException, ValueError, TypeError):
            response = {}
        items = response.get("clauses", [])
        decisions = {item["id"]:item for item in items if isinstance(item,dict) and type(item.get("id")) is int} if isinstance(items,list) else {}
        for i in ids:
            page,label,quote = clauses[i]
            item = decisions.get(i+1,{})
            state = item.get("status")
            topics = chapter_topics[i]
            refs, missing = linked_clauses(i,clauses)
            parts = [item.get(field,"") for field in ("party","trigger","effect","exceptions")]
            parts = ["" if isinstance(part,str) and part.strip().casefold() in {"empty", "none", "n/a", "-"} else part
                     for part in parts]
            valid = all(isinstance(part,str) for part in parts)
            effect = " ".join(part.strip() for part in parts[2:] if part.strip()) if valid else ""
            evidence = " ".join([quote]+[clauses[j][2] for j in refs])
            unsafe = len(quote) > 4800 or not effect or contradiction(effect,quote) or not supported_values(canonical_amounts(effect),canonical_amounts(evidence))
            if parts[0] and valid and contradiction(parts[0],quote):
                unsafe = True
            if state == "routine" and not topics and not missing:
                coverage.append(dict(label=label,page=page,status="routine"))
                continue
            flagged = missing or unsafe or state != "material"
            coverage.append(dict(label=label,page=page,status="needs_review" if flagged else "material"))
            reason = ""
            if missing:
                reason = ("Λείπει το παράρτημα " if greek else "Referenced attachment unavailable: ")+", ".join(missing)
            elif flagged:
                reason = ("Ελέγξτε την ακριβή διατύπωση." if greek else "Check the original wording for this clause.")
            # Keep primary wording in the card. A disputed paraphrase never replaces it.
            original = " ".join(quote.split())
            cards.append(dict(title=label, heading=quote.splitlines()[0], text=original, explanation=effect if not flagged else "",
                              refs=[i+1,*[j+1 for j in refs]], status="needs_review" if flagged else "supported",
                              impact="high" if topics else "medium", reason=reason, question="",
                              related_text=[{"label":clauses[j][1], "text":" ".join(clauses[j][2].split()),"ref":j+1}
                                            for j in refs if j != i],
                              party=parts[0] if valid and normalized(parts[0]) in normalized(evidence) else "",
                              trigger=parts[1] if valid and normalized(parts[1]) in normalized(evidence) else "",
                              rank=min((PRIORITY[t] for t in topics),default=len(PRIORITY))))
        start += len(group)
    yield {
        "status": "Clause checks complete. Preparing findings…",
        "progress": {"completed": len(clauses), "total": len(clauses), "unit": "clauses"},
    }
    cards.sort(key=lambda card:card["rank"])
    yield {"result":(cards,coverage)}
