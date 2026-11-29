"""Combine related findings while preserving links to the original evidence."""


import re


_AMOUNT = re.compile(r"\d+(?:[.,]\d+)*")
_CURRENCIES = (("€", "eur", "euro", "ευρώ"), ("£", "gbp", "pound", "λίρ"), ("$", "usd", "dollar", "δολ"))
_NUMBER_WORDS = {
    "one": "1", "ένα": "1", "μία": "1", "two": "2", "δύο": "2", "three": "3", "τρεις": "3",
    "ten": "10", "δέκα": "10", "twelve": "12", "δώδεκα": "12",
    "seven": "7", "επτά": "7", "εφτά": "7", "thirty": "30", "τριάντα": "30",
    "sixty": "60", "εξήντα": "60",
}


def supported_values(text, source):
    def numbers(value):
        value = re.sub(r"\b[^\W\d_]+\b", lambda m: _NUMBER_WORDS.get(m[0], m[0]), value.casefold())
        return set(_AMOUNT.findall(value))
    if not numbers(text) <= numbers(source):
        return False
    for equivalents in _CURRENCIES:
        if any(symbol in text.casefold() for symbol in equivalents):
            if not any(symbol in source.casefold() for symbol in equivalents):
                return False
    return True


def overview(model, language, task, findings, generate):
    if not findings:
        return []
    # Pack original evidence, including all short contracts, into bounded prompts.
    # Carry source IDs through every reduction and reload their quotes in the next pass.
    groups = []
    seen = set()
    for i, item in enumerate(findings):
        identity = (item.get("page"), item["quote"])
        if identity not in seen:
            seen.add(identity)
            groups.append([i])
    while True:
        batches, batch, size = [], [], 0
        for group in groups:
            cost = sum(min(700, len(findings[i]["quote"])) + 45 for i in group)
            if batch and size + cost > 6500:
                batches.append(batch)
                batch, size = [], 0
            batch.extend(group)
            size += cost
        if batch:
            batches.append(batch)
        next_groups, summaries = [], []
        for batch in batches:
            rows = [{"id": n, "quote": findings[i]["quote"][:700]} for n, i in enumerate(batch, 1)]
            answer = generate(model,
                f"Answer in {language}. Use ONLY the original contractual wording in the entries. "
                "Directly answer the user's question if present. Lead with payment obligations, termination conditions and surprises. Combine permissions with conditions, "
                "exceptions and payment consequences. Prefer specific consequences over generic topics. "
                "Return up to three conclusions with the supporting entry IDs in refs. "
                "Write no IDs or citation numbers inside text.", {"request":task, "entries":rows}, schema=OVERVIEW_SCHEMA)
            keep = []
            lines = []
            for line in answer.get("lines", []) if isinstance(answer, dict) else []:
                if not isinstance(line, dict):
                    continue
                text, refs = line.get("text"), line.get("refs")
                if not isinstance(text, str) or not text.strip() or not isinstance(refs, list) or not refs:
                    continue
                if not all(type(n) is int and 1 <= n <= len(batch) for n in refs):
                    continue
                indices = sorted({batch[n-1] for n in refs})
                if not supported_values(text, " ".join(findings[i]["quote"] for i in indices)):
                    continue
                lines.append((text.strip(), [i+1 for i in indices]))
                keep.extend(indices)
            if not lines:
                lines = [(findings[i]["text"], [i+1]) for i in batch]
            summaries.extend(lines)
            next_groups.append(sorted(set(keep)) or batch)
        if len(batches) == 1 or sum(map(len, next_groups)) >= sum(map(len, groups)):
            return summaries
        groups = next_groups


OVERVIEW_SCHEMA = {
    "type": "object",
    "required": ["lines"],
    "properties": {"lines": {"type": "array", "maxItems": 3, "items": {
        "type": "object", "required": ["text", "refs"],
        "properties": {"text": {"type": "string"}, "refs": {
            "type": "array", "minItems": 1, "items": {"type": "integer"}}},
    }}},
}

REPORT_SCHEMA = {
    **OVERVIEW_SCHEMA,
    "properties": {"lines": {**OVERVIEW_SCHEMA["properties"]["lines"], "maxItems": 16}},
}
