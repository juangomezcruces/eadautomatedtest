"""Read approval values out of text with rules (no AI): keywords in several languages next to percentages.

Precision over recall: a value is read only when a percentage sits right next to a
rating keyword of the series' question family. Everything read here is marked for
review; it is a lead with evidence, not a final value.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# --------------------------------------------------------------------------- text folding


def fold_same_length(text: str) -> str:
    """Lowercase and drop accents while keeping every character's position."""
    out = []
    for ch in text:
        low = ch.lower()
        if len(low) != 1:
            low = ch
        base = unicodedata.normalize("NFKD", low)
        kept = [c for c in base if not unicodedata.combining(c)]
        out.append(kept[0] if len(kept) == 1 else low)
    return "".join(out)


# --------------------------------------------------------------------------- keywords

# (family, polarity, pattern) on folded text. Negative and neutral forms come
# before the positive forms they contain ("desaprueba" before "aprueba").
_KEYWORDS: list[tuple[str, str, str]] = [
    ("approval", "neutral", r"ni aprueba ni desaprueba|ni aprova nem desaprova|neither approve nor disapprove"),
    ("evaluate", "neutral", r"ni buen[ao] ni mal[ao]|nem bom nem ruim|regular|neutral|ni positiv[ao] ni negativ[ao]"),
    ("approval", "negative", r"desaprob\w*|desaprueb\w*|desaprov\w*|disapprov\w*|reprob\w*|reprov\w*|desapruebo|rechaz\w*|desapprouv\w*"),
    ("satisfaction", "negative", r"insatisf\w*|mecontent\w*|unzufrieden\w*|dissatisf\w*|non soddisf\w*|insoddisf\w*"),
    ("image", "negative", r"imagen negativa|image negative|negative image|unfavou?rabl\w*|desfavorab\w*|desfavorav\w*|opinion (?:desfavorable|negativa|defavorable)|mala imagen|defavorabl\w*"),
    ("trust", "negative", r"desconfi\w*|distrust\w*|mistrust\w*|sfiducia|mefian\w*|misstrau\w*|no confia\w*|nao confia\w*"),
    ("evaluate", "negative", r"negativ\w*|mal[ao]s?|ruim|pessim\w*|bad|poor|muy mal[ao]"),
    ("approval", "positive", r"aprob\w*|aprueb\w*|aprov\w*|approv\w*|approuv\w*|apruebo|approval"),
    ("satisfaction", "positive", r"satisf\w*|zufrieden\w*|soddisf\w*|contents?"),
    ("image", "positive", r"imagen positiva|image positive|positive image|favou?rabl\w*|favorav\w*|opinion (?:favorable|positiva)|buena imagen|popularit\w*|popularidad"),
    ("trust", "positive", r"confian\w*|confianc\w*|confia\w*|trust\w*|fiducia|confiance|vertrau\w*"),
    ("evaluate", "positive", r"positiv\w*|buen[ao]s?|bom|boa|otim\w*|good|excellent\w*|muy buen[ao]"),
]
_KW = re.compile("|".join(f"(?P<k{i}>\\b(?:{p})\\b)" for i, (_, _, p) in enumerate(_KEYWORDS)))
_CONJUNCTION = re.compile(r"\b(?:y|e|and|et|und|mientras|while|pero|but|mas|frente)\b")
_NEGATION = re.compile(r"(?:\bno|\bnao|\bnot|\bne|\bnicht)\s+$")

# Question types of the series registry -> keyword families that count for them.
FAMILIES = {
    "approval": {"approval"},
    "work approval": {"approval"},
    "conduciendo": {"approval"},
    "gobernar": {"approval"},
    "manejando": {"approval"},
    "trabajo": {"approval", "evaluate"},
    "work": {"approval", "evaluate"},
    "labor": {"approval", "evaluate"},
    "gestion": {"approval", "evaluate"},
    "desempeno": {"approval", "evaluate"},
    "performance": {"approval", "evaluate"},
    "performace": {"approval", "evaluate"},
    "evaluate": {"evaluate", "approval"},
    "evaulate": {"evaluate", "approval"},
    "evaluation": {"evaluate", "approval"},
    "satisfaction": {"satisfaction"},
    "imagen": {"image"},
    "image": {"image"},
    "favorability": {"image"},
    "favourability": {"image"},
    "opinion": {"image", "evaluate"},
    "popularity of party leaders": {"image"},
    "trust": {"trust"},
    "fiducia/trust": {"trust"},
    "confidence": {"trust"},
}


def families_for(question_type: str | None) -> set[str]:
    qt = fold_same_length((question_type or "").strip())
    return FAMILIES.get(qt, {"approval", "satisfaction"})


OFFICE_WORDS = re.compile(
    r"\b(?:president\w*|presidenta|gobierno|government|governo|gouvernement|regierung|governo|kanzler\w*|chancellor"
    r"|premier|primer ministro|primeiro-ministro|primeira-ministra|prime minister|premier ministre|taoiseach"
    r"|mandatari[ao]|jefe de estado|cabinet|gabinete|ejecutivo|executivo|executive|primo ministro|presidente del consiglio)\b"
)

# --------------------------------------------------------------------------- numbers

_PCT = re.compile(
    r"(?<![\d.,])(100|\d{1,2}(?:[.,]\d{1,2})?)\s?(?:%|por ?ciento|percent|per cent|pour ?cent|por ?cento|prozent|per cento)"
)
_BARE = re.compile(r"\b(aprueba|desaprueba|aprobacion|desaprobacion|approve|disapprove|approval|disapproval|aprova|desaprova"
                   r"|aprovacao|desaprovacao|satisfaits?|mecontents?)\s*[:=]?\s*(\d{1,2}(?:[.,]\d)?)(?![\d%]|[.,]\d)")
# A percentage right after a verb of change or a sign is a change, not a level ("cae 7%", "(+5%)").
_CHANGE_BEFORE = re.compile(
    r"(?:[+\-±]\s*|\b(?:cae|cayo|baja|bajo|sube|subio|aumenta|aumento|crece|crecio|retrocede|pierde|perdio|gana|gano"
    r"|varia|rises?|rose|falls?|fell|drops?|dropped|gains?|gained|up|down)\s+(?:en\s+|em\s+|by\s+|un\s+)?)$"
)
_CHANGE_AFTER = re.compile(r"^\s*(?:pts?|pp|puntos|points|pontos)\b")


@dataclass
class Reading:
    positive: float
    negative: float | None = None
    neutral: float | None = None
    quote: str = ""
    keywords: dict = field(default_factory=dict)  # polarity -> keyword as written
    family: str = ""
    keyword_span: tuple[int, int] = (0, 0)  # where the positive keyword is in the text


def _num(s: str) -> float:
    return float(s.replace(",", "."))


def _label_at(folded: str, start: int, end: int, prev_end: int, families: set[str],
              consumed: set[int]) -> tuple[str, str, int, int] | None:
    """Polarity and keyword for the percentage at [start, end).

    A keyword written right before the number ("aprobacion: 41%") wins; then one right
    after it with no punctuation in between ("73% desaprueba"); then the closest keyword
    before it in the same stretch of text ("aprobacion ... llega a 22%").
    """
    lo = max(prev_end, start - 110)
    before = [m for m in _KW.finditer(folded[lo:start]) if lo + m.start() not in consumed]
    after_text = folded[end:end + 60]
    note = re.match(r"\s*\([^)]{0,20}\)", after_text)  # "68% (-1pto) desaprueba"
    if note:
        after_text = " " * note.end() + after_text[note.end():]
    after_text = after_text[:40]
    stop = re.search(r"\d", after_text)
    after_text = after_text[: stop.start()] if stop else after_text
    after = _KW.search(after_text)

    hit = None
    if before and re.fullmatch(r"[\s:=\-–]{0,3}", folded[lo + before[-1].end():start]):
        m = before[-1]
        hit = (m, lo + m.start(), lo + m.end())
    elif (after and len(after_text[: after.start()].split()) <= 3 and not re.search(r"[;,.|)]", after_text[: after.start()])
          and not _CONJUNCTION.search(after_text[: after.start()])):
        hit = (after, end + after.start(), end + after.end())
        consumed.add(hit[1])
    elif before:
        m = before[-1]
        hit = (m, lo + m.start(), lo + m.end())
    if hit is None:
        return None
    m, ks, ke = hit
    family, polarity, _ = _KEYWORDS[int(m.lastgroup[1:])]
    if family not in families:
        return None
    if polarity == "positive" and _NEGATION.search(folded[max(0, ks - 6):ks]):
        polarity = "negative"
    return polarity, family, ks, ke


def read_values(text: str, families: set[str], *, max_span: int = 260) -> list[Reading]:
    """Every (positive, negative, neutral) reading in `text` for the given keyword families."""
    folded = fold_same_length(text)
    found: list[tuple[int, int, str, str, float, str]] = []  # (start, end, polarity, family, value, keyword)
    prev_end = 0
    consumed: set[int] = set()  # keywords already taken by the number before them
    for m in _PCT.finditer(folded):
        s, e = m.start(), m.end()
        if _CHANGE_BEFORE.search(folded[max(0, s - 16):s]) or _CHANGE_AFTER.search(folded[e:e + 8]):
            continue  # a change, not a level; it does not cut the text the next number looks back on
        if re.search(r"\(\s*$", folded[max(0, s - 3):s]):
            continue  # "(43%, -13pts)": a breakdown or an aside, not the headline value
        label = _label_at(folded, s, e, prev_end, families, consumed)
        prev_end = e
        if label:
            polarity, family, ks, ke = label
            found.append((min(s, ks), max(e, ke), polarity, family, _num(m.group(1)), text[ks:ke], ks, ke))
    for m in _BARE.finditer(folded):
        km = _KW.search(m.group(1))
        if not km:
            continue
        family, polarity, _ = _KEYWORDS[int(km.lastgroup[1:])]
        if family in families and not any(f[0] <= m.start(2) < f[1] for f in found):
            found.append((m.start(), m.end(), polarity, family, _num(m.group(2)), text[m.start(1):m.end(1)],
                          m.start(1), m.end(1)))
    found.sort()

    readings: list[Reading] = []
    used: set[int] = set()
    for i, (s, e, pol, fam, val, kw, ks, ke) in enumerate(found):
        if pol != "positive" or i in used or not 0 < val <= 100:
            continue
        r = Reading(positive=val, keywords={"positive": kw}, family=fam, keyword_span=(ks, ke))
        lo, hi = s, e
        used.add(i)
        for j, (s2, e2, pol2, fam2, val2, kw2, _, _) in enumerate(found):
            if j in used or pol2 == "positive" or abs(s2 - s) > max_span:
                continue
            if pol2 == "negative" and r.negative is None:
                r.negative, r.keywords["negative"] = val2, kw2
            elif pol2 == "neutral" and r.neutral is None:
                r.neutral, r.keywords["neutral"] = val2, kw2
            else:
                continue
            used.add(j)
            lo, hi = min(lo, s2), max(hi, e2)
        total = r.positive + (r.negative or 0) + (r.neutral or 0)
        if total > 101:
            continue
        r.quote = _sentence_span(text, lo, hi)
        readings.append(r)
    return readings


def _sentence_span(text: str, lo: int, hi: int, limit: int = 400) -> str:
    start = max(text.rfind(". ", 0, lo) + 2, text.rfind("\n", 0, lo) + 1, lo - 150, 0)
    ends = [i for i in (text.find(". ", hi), text.find("\n", hi)) if i != -1]
    end = min(ends + [hi + 150, len(text)])
    quote = " ".join(text[start:end + 1].split())
    return quote[:limit]


OTHER_SUBJECTS = re.compile(
    r"\b(?:ministr\w*|gabinete|cabinet ministers?|congres\w*|parlament\w*|senad\w*|diputad\w*|alcald\w*|gobernador\w*"
    r"|partid\w*|oposici\w*|opposition|candidat\w*|carabiner\w*|poder judicial|fiscal\w*|iglesia|fuerzas armadas"
    r"|policia|police|vicepresident\w*|vice president|primer[ao]? dama|first lady|alcalde|mayor|governor|prefeit\w*)\b"
)


# A proper name right after the keyword is whose rating it is: "aprobación de Bachelet",
# "aprueba el desempeño de Rabat", "approval of President Biden".
_NAMED_AFTER = re.compile(
    r"^[ \t,:]*(?i:(?:de|del|a|al|of|for|do|da|du|des|von)\s+)?(?i:(?:el|la|los|las|the|o|le)\s+)?"
    r"(?i:(?:gesti[oó]n|desempe[nñ]o|labor|trabajo|job|performance|governo|gobierno|government)\s+(?:de|del|of|do|da)\s+"
    r"(?:el\s+|la\s+|the\s+)?)?((?:[A-ZÁÉÍÓÚÑÂÊÔÃÕÇ][\w'’-]+\s*){1,4})"
)


def _has(tokens: list[str], folded: str) -> bool:
    return any(re.search(rf"\b{re.escape(t)}\b", folded) for t in tokens)


def about_leader(text: str, reading: Reading, tokens: list[str], *, others: list[str] = (),
                 require_office_or_name: bool = True) -> bool:
    """The reading's keyword is about the leader: the leader or the office is named near it; no other
    office holder or institution is named right after the keyword ("aprobación de los ministros", "aprueba
    el desempeño de Rabat"); and no earlier leader (`others`, name tokens) is named near it unless the
    current one is too ("el Presidente Gabriel Boric obtiene una aprobación de 27%")."""
    folded = fold_same_length(text)
    ks, ke = reading.keyword_span
    right_after = folded[ks:ke + 45]
    if OTHER_SUBJECTS.search(right_after) and not _has(tokens, right_after):
        return False
    m = _NAMED_AFTER.match(text[ke:ke + 80])
    if m:
        named = fold_same_length(m.group(1))
        if not _has(tokens, named) and not OFFICE_WORDS.search(named):
            return False
    near = folded[max(0, ks - 90):ke + 120]
    if others and _has(others, near) and not _has(tokens, near):
        return False
    if not require_office_or_name:
        return True
    return _has(tokens, near) or bool(OFFICE_WORDS.search(near))


def mentions_rating(text: str, families: set[str], tokens: list[str]) -> bool:
    """The text names a rating keyword of these families, a percentage, and the leader or the office:
    worth a look by hand even when no value could be read."""
    folded = fold_same_length(text)
    if not _PCT.search(folded) or not (_has(tokens, folded) or OFFICE_WORDS.search(folded)):
        return False
    return any(_KEYWORDS[int(m.lastgroup[1:])][0] in families for m in _KW.finditer(folded))


def mentions(text: str, tokens: list[str]) -> bool:
    folded = fold_same_length(text)
    return any(re.search(rf"\b{re.escape(t)}\b", folded) for t in tokens)


def mentions_office(text: str) -> bool:
    return bool(OFFICE_WORDS.search(fold_same_length(text)))


_SAMPLE = re.compile(r"(?:\bn\s*=\s*|muestra de\s+|amostra de\s+|sample of\s+)(\d{1,3}(?:[.,]\d{3})+|\d{3,6})"
                     r"|(\d{1,3}(?:[.,]\d{3})+|\d{3,6})\s+(?:casos|entrevistas|encuestados|personas|respondents|adults|interviews|entrevistados)")


def sample_size(text: str) -> int | None:
    m = _SAMPLE.search(fold_same_length(text))
    if not m:
        return None
    n = int(re.sub(r"[.,]", "", m.group(1) or m.group(2)))
    return n if 50 <= n <= 200_000 else None
