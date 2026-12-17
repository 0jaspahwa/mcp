"""Keyword matching for FAQs, built so that it returns nothing rather than a near miss.

A query is reduced to its content words (stop words removed, light stemming, a few
synonyms). An FAQ matches only if MORE THAN HALF of those words appear in it and at
least one appears in its question. Matches in the question count three times as much as
matches in the answer. So "how long is a mentor session" finds F004, while "how much
does the programme cost" finds nothing, because no FAQ states a price.
"""

import re

STOP_WORDS = set("""
a an and are as at be been by can could do does did for from get got has have how i if in
is it its me much my of on or our please should so tell that the their them there this to
us was we what when where which who why will with would you your about any whats theres
""".split())

# Same meaning, different word. Kept small on purpose: each entry must be a true synonym,
# not a "related topic", or the search starts guessing.
SYNONYMS = {
    "move": "reschedule", "shift": "reschedule", "postpone": "reschedule", "rebook": "reschedule",
    "duration": "long", "length": "long",
    "holiday": "break", "vacation": "break", "christmas": "break",
    "rescheduling": "reschedule", "rescheduled": "reschedule",
    "safe": "protect", "secure": "protect", "privacy": "protect", "private": "protect",
    "reach": "contact", "message": "contact",
    "pay": "payment",
    "program": "programme",
}


def _stem(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("sses", "shes", "ches", "xes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    if word.endswith("ed") and len(word) > 5:  # protected -> protect, missed -> miss
        return word[:-2]
    return word


def content_words(text: str) -> set:
    words = re.findall(r"[a-z0-9]+", text.lower().replace("'", ""))
    out = set()
    for w in words:
        if w in STOP_WORDS:
            continue
        w = SYNONYMS.get(w, w)
        out.add(_stem(w))
    return out


def search(faqs: list, query: str, limit: int = 3) -> list:
    q = content_words(query)
    if not q:
        return []
    scored = []
    for faq in faqs:
        in_q = q & content_words(faq["question"])
        in_a = (q & content_words(faq["answer"])) - in_q
        covered = len(in_q) + len(in_a)
        if not in_q or covered * 2 <= len(q):
            continue
        score = 3 * len(in_q) + len(in_a)
        scored.append((-score, faq["faq_id"], faq))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [f for _, _, f in scored[:limit]]
