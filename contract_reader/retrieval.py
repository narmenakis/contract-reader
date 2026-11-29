"""Select local contract passages without a model call."""
import math
import re
from collections import Counter

from .clause_review import HEADER, normalized, topic_for

INSTRUCTIONS = {
    "first": "Give a brief first look: identify the parties, purpose and what signing commits the reader to.",
    "points": "Summarize the main facts for this type of agreement: parties, work or service, money, duration and key dates. Preserve stated conditions.",
    "dangers": "Identify concrete potential downsides in the retrieved wording. Connect exceptions and related clauses. Explain the practical effect and avoid claims about enforceability.",
    "explain": "Explain the selected passage first in plain language. Describe who must do what, when, and how any cited exception changes the outcome.",
}
CONCEPTS = (
    r"parties|agreement between|employer|employee|συμβαλλομεν|εργοδοτ|αναθετει",
    r"deliverabl|scope|duties|purpose|service|παραδοτε|αντικειμενο|υπηρεσι",
    r"salary|price|payment|fees?|rent|charges?|cost|pay\b|μισθο|τιμημα|πληρω|αμοιβ|χρεωσ",
    r"duration|initial term|start date|deadline|διαρκεια|προθεσμι|ημερομην",
    r"terminat|cancel|closure|resign|καταγγελ|λυση|παραιτη",
    r"renew|ανανεω",
)
STOP = set("the and are for what does this that with contract agreement και του την για στο των απο τις".split())
REFERENCE = re.compile(r"\b(section|article|clause|appendix|annex|schedule|αρθρ(?:ο|ου)|παραρτημα)\s+([\w.-]+)")


def retrieve(passages, question, preset="", focus=None, history=""):
    if not passages:
        return [], False
    if focus is None and sum(len(q) for _, q in passages) <= 8500:
        return passages, False
    docs = [normalized(q) for _, q in passages]
    tokens = [set(re.findall(r"\w+", d)) - STOP for d in docs]
    counts = Counter(word for words in tokens for word in words)
    query = normalized(question)
    words = set(re.findall(r"\w+", query)) - STOP
    prior = set(re.findall(r"\w+", normalized(history))) - STOP
    concepts = [p for p in CONCEPTS if re.search(p, query)]
    weights = {word: math.log1p(len(docs) / count) for word,count in counts.items()}
    scores = []
    for i, doc in enumerate(docs):
        score = sum(weights[w] for w in words & tokens[i])
        score += .15 * sum(weights[w] for w in prior & tokens[i])
        score += sum(2 for p in concepts if re.search(p, doc))
        if preset in ("points", "first"):
            score += sum(4 for p in CONCEPTS[:4] if re.search(p, doc))
            score += 8 if i == 0 else 0
        if preset == "dangers":
            score += 3 * len(topic_for(doc))
            score += 5 if re.search(r"penalt|repay|forfeit|uncapped|χωρις οριο|ποινικη|συμψηφ",doc) else 0
        scores.append(score)
    ranked = sorted(range(len(docs)), key=scores.__getitem__, reverse=True)
    anchors = [focus] if focus is not None else ranked[:3]
    related = []
    for i in anchors:
        for prefix, number in REFERENCE.findall(docs[i]):
            number = number.rstrip(".")
            appendix = prefix in {"appendix","annex","schedule","παραρτημα"}
            for j, (_, quote) in enumerate(passages):
                heading = HEADER.match(quote)
                if heading:
                    label = normalized(heading["label"])
                    if (label == prefix+" "+number or
                        (appendix and label.startswith(number+".")) or
                        (not appendix and label.split()[-1] == number)):
                        related.append(j)
    selected, size = [], 0
    for i in dict.fromkeys([*anchors, *related, *ranked]):
        cost = len(passages[i][1])
        if size + cost <= 8500:
            selected.append(i)
            size += cost
    return [passages[i] for i in selected], len(selected) < len(passages)
