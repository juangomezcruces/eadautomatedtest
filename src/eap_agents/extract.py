"""Read approval values out of text with rules (no AI): keywords in several languages next to percentages.

Precision over recall: a value is read only when a percentage sits right next to a
rating keyword of the series' question family. Everything read here is marked for
review; it is a lead with evidence, not a final value.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache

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


# --------------------------------------------------------------------------- scripts

_SCRIPTS = (
    ("cjk", ((0x1100, 0x11FF), (0x3040, 0x30FF), (0x3130, 0x318F), (0x3400, 0x4DBF), (0x4E00, 0x9FFF),
             (0xAC00, 0xD7AF), (0xF900, 0xFAFF))),
    ("arabic", ((0x0600, 0x06FF), (0x0750, 0x077F))),
    ("hebrew", ((0x0590, 0x05FF),)),
    ("cyrillic", ((0x0400, 0x052F),)),
)
# Scripts written without spaces between words (Chinese, Japanese) or with words that take attached
# particles and prefixes (Korean, Arabic, Hebrew): no word boundaries around their keywords.
_NO_BOUNDARY = {"cjk", "arabic", "hebrew"}


def script_of(text: str) -> str:
    for ch in text:
        o = ord(ch)
        for name, ranges in _SCRIPTS:
            if any(a <= o <= b for a, b in ranges):
                return name
    return "latin"


def _fold_pattern(pattern: str) -> str:
    """Fold the letters of a regex pattern the way text is folded, leaving regex syntax (ASCII) alone."""
    return "".join(c if ord(c) < 128 else fold_same_length(c) for c in pattern)


def _bounded(pattern: str) -> str:
    p = _fold_pattern(pattern)
    return f"(?:{p})" if script_of(pattern) in _NO_BOUNDARY else rf"\b(?:{p})\b"


def _words(*patterns: str) -> re.Pattern:
    """One regex for alternatives in any script, each with the boundaries its script needs."""
    return re.compile("|".join(_bounded(p) for p in patterns))


# --------------------------------------------------------------------------- keywords

# (family, polarity, pattern), written in plain script and folded when compiled. At the same position
# the first pattern that matches wins, so negative and neutral forms come before the positive forms
# they contain ("desaprueba" before "aprueba", "잘못하고" before "잘하고", "支持しない" before "支持").
_KEYWORDS: list[tuple[str, str, str]] = [
    ("approval", "neutral", r"n[io] aprueba ni desaprueba|ni aprova nem desaprova|neither approve nor disapprove"),
    ("evaluate", "neutral", r"ni buen[ao] ni mal[ao]|nem bom nem ruim|regular|neutral|ni positiv[ao] ni negativ[ao]"),
    ("approval", "negative", r"desaprob\w*|desaprueb\w*|desaprov\w*|disapprov\w*|reprob\w*|reprov\w*|desapruebo|rechaz\w*|desapprouv\w*"),
    ("satisfaction", "negative", r"insatisf\w*|mecontent\w*|unzufrieden\w*|dissatisf\w*|non soddisf\w*|insoddisf\w*"),
    ("image", "negative", r"imagen negativa|image negative|negative image|unfavou?rabl\w*|desfavorab\w*|desfavorav\w*|opinion (?:desfavorable|negativa|defavorable)|mala imagen|defavorabl\w*"),
    ("trust", "negative", r"desconfi\w*|distrust\w*|mistrust\w*|sfiducia|mefian\w*|misstrau\w*|no confia\w*|nao confia\w*"),
    ("evaluate", "negative", r"negativ\w*|mal[ao]s?|ruim|pessim\w*|bad|poor|muy mal[ao]"),
    # Russian, Ukrainian, Bulgarian
    ("approval", "negative", r"не\s+одобря\w*|неодобр\w*|не\s+схвалю\w*|несхвал\w*"),
    ("trust", "negative", r"не\s+доверя\w*|недовер\w*|не\s+довіря\w*|недовір\w*"),
    ("satisfaction", "negative", r"не\s+удовлетвор\w*|неудовлетвор\w*|не\s+задоволен\w*|незадоволен\w*"),
    ("evaluate", "negative", r"негативн\w*|отрицательн\w*|отрицателн\w*|плох\w*|погано|зле"),
    # Korean: "부정 평가", "부정률", "잘못하고 있다"
    ("approval", "negative", r"부정\s*(?:률|평가|적\s*평가)?|잘못\s*하고|잘못\s*한다|잘\s*못\s*하고"),
    # Japanese and Chinese: "不支持率", "支持しない", "不滿意", "評価しない"
    # "支持層" / "不支持層" are supporters and non-supporters, groups that a figure is broken down by
    ("approval", "negative", r"不支持率?(?!層|者)|支持しない|支持しません|支持せず|反對|反对"),
    ("satisfaction", "negative", r"不滿意|不满意"),
    ("evaluate", "negative", r"評価しない|評価できない|評価せず"),
    # Arabic
    ("approval", "negative", r"غير\s+موافق\w*|لا\s+يوافق\w*|لا\s+يؤيد\w*|يعارض\w*"),
    ("satisfaction", "negative", r"غير\s+راض\w*|عدم\s+الرضا"),
    ("trust", "negative", r"عدم\s+الثقة|لا\s+يثق\w*"),

    ("approval", "positive", r"aprob\w*|aprueb\w*|aprov\w*|approv\w*|approuv\w*|apruebo|approval"),
    ("satisfaction", "positive", r"satisf\w*|zufrieden\w*|soddisf\w*|contents?"),
    ("image", "positive", r"imagen positiva|image positive|positive image|favou?rabl\w*|favorav\w*|opinion (?:favorable|positiva)|buena imagen|popularit\w*|popularidad"),
    ("trust", "positive", r"confian\w*|confianc\w*|confia\w*|trust\w*|fiducia|confiance|vertrau\w*"),
    ("evaluate", "positive", r"positiv\w*|buen[ao]s?|bom|boa|otim\w*|good|excellent\w*|muy buen[ao]"),
    ("approval", "positive", r"одобря\w*|одобрени\w*|одобрява\w*|схвалю\w*|схвален\w*"),
    ("trust", "positive", r"довер\w*|довір\w*"),
    ("satisfaction", "positive", r"удовлетвор\w*|задоволен\w*"),
    ("evaluate", "positive", r"позитивн\w*|положительн\w*|положителн\w*|хорош\w*|добре"),
    ("approval", "positive", r"긍정\s*(?:률|평가|적\s*평가)?|잘\s*하고|잘\s*한다|지지율|지지도"),
    ("approval", "positive", r"支持率|支持する|支持します|支持(?!層|者)"),
    ("satisfaction", "positive", r"滿意|满意"),
    ("evaluate", "positive", r"評価する|評価できる"),
    ("approval", "positive", r"موافق\w*|يوافق\w*|تأييد\w*|يؤيد\w*|مؤيد\w*"),
    ("satisfaction", "positive", r"راض\w*|الرضا"),
    ("trust", "positive", r"الثقة|ثقة|يثق\w*"),
]
_KW = re.compile("|".join(f"(?P<k{i}>{_bounded(p)})" for i, (_, _, p) in enumerate(_KEYWORDS)))
_CONJUNCTION = _words(r"y|e|and|et|und|mientras|while|pero|but|mas|frente", r"и|і|та|а|однако|тогда как",
                      r"반면|그리고|및", r"一方")
_NEGATION = re.compile(r"(?:\bno|\bnao|\bnot|\bne|\bnicht|\bне|\bні)\s+$")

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
    "support": {"approval", "evaluate"},
    "cabinet support": {"approval"},
    "cabinet approval": {"approval"},
}
# Wordings that ask for a good/bad evaluation in Russian, Ukrainian or Bulgarian ("работает скорее хорошо
# или скорее плохо", "Як Ви оцінюєте", "как оценявате работата"), whatever their question type says.
_EVALUATE_WORDING = re.compile(_fold_pattern(r"оценива\w*|оцінює\w*|оценява\w*|хорошо|плохо|добре"))


def families_for(question_type: str | None, wording: str | None = None) -> set[str]:
    qt = fold_same_length((question_type or "").strip())
    fams = set(FAMILIES.get(qt, {"approval", "satisfaction"}))
    if wording and _EVALUATE_WORDING.search(fold_same_length(wording)):
        fams.add("evaluate")
    return fams


# Words for the office, by office. A series of a president accepts PRESIDENT_WORDS, one of a government
# or prime minister GOVERNMENT_WORDS, a chief executive both; the other list names another subject.
PRESIDENT_WORDS = _words(
    r"president\w*|presidenta|mandatari[ao]|jefe de estado|chef de l'etat|staatsoberhaupt",
    r"президент\w*|глав\w* государства",
    r"대통령|特首|行政長官|行政长官",
    r"رئيس الجمهورية|الرئيس",
)
GOVERNMENT_WORDS = _words(
    r"gobierno|government|governo|gouvernement|regierung|kanzler\w*|chancellor|premier|primer ministro"
    r"|primeiro-ministro|primeira-ministra|prime minister|premier ministre|taoiseach|cabinet|gabinete"
    r"|primo ministro|presidente del consiglio",
    r"правительств\w*|премьер\w*|кабмин\w*|уряд\w*|прем'єр\w*|правителств\w*|министър-председател\w*",
    r"内閣|首相|総理|政権|政府|정부|총리",
    r"الحكومة|حكومة|رئيس الوزراء",
)
EXECUTIVE_WORDS = _words(r"ejecutivo|executivo|executive", r"국정")
OFFICE_WORDS = re.compile("|".join(r.pattern for r in (PRESIDENT_WORDS, GOVERNMENT_WORDS, EXECUTIVE_WORDS)))


def office_words(office: str | None) -> tuple[re.Pattern, re.Pattern | None]:
    """(words that name this series' office, words that name the other office or None)."""
    if office == "president":
        return re.compile(PRESIDENT_WORDS.pattern + "|" + EXECUTIVE_WORDS.pattern), GOVERNMENT_WORDS
    if office in ("prime_minister", "government"):
        return re.compile(GOVERNMENT_WORDS.pattern + "|" + EXECUTIVE_WORDS.pattern), PRESIDENT_WORDS
    return OFFICE_WORDS, None


# --------------------------------------------------------------------------- numbers

# \d is any script's digit (Arabic-Indic too); full-width digits and "％" are folded to ASCII.
_PCT = re.compile(_fold_pattern(
    r"(?<![\d.,٫])(100|\d{1,2}(?:[.,٫]\d{1,2})?)\s?(?:%|٪|por ?ciento|percent|per cent|pour ?cent|por ?cento|prozent"
    r"|per cento|процент\w*|відсот\w*|퍼센트|パーセント)"
))
_BARE = re.compile(r"\b(aprueba|desaprueba|aprobacion|desaprobacion|approve|disapprove|approval|disapproval|aprova|desaprova"
                   r"|aprovacao|desaprovacao|satisfaits?|mecontents?)\s*[:=]?\s*(\d{1,2}(?:[.,]\d)?)(?![\d%]|[.,]\d)")
# A percentage right after a verb of change or a sign is a change, not a level ("cae 7%", "(+5%)", "-3%");
# a dash with a space after it is a separator ("отрицателно - 47%").
_CHANGE_BEFORE = re.compile(_fold_pattern(
    r"(?:[+±]\s*|[\-−]|\b(?:cae|cayo|baja|bajo|sube|subio|aumenta|aumento|crece|crecio|retrocede|pierde|perdio|gana|gano"
    r"|varia|rises?|rose|falls?|fell|drops?|dropped|gains?|gained|up|down)\s+(?:en\s+|em\s+|by\s+|un\s+)?"
    r"|\bна\s+)$"  # "вырос на 3%"
))
# "3%p" and "3%포인트" (Korean), "pts", "п.п.": a change in points.
_CHANGE_AFTER = re.compile(_fold_pattern(r"^\s*(?:pts?\b|pp\b|puntos|points|pontos|p\b|포인트|ポイント|пункт|п\.\s*п)"))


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
    return float(s.replace(",", ".").replace("٫", "."))


# What may sit between a keyword and its number: a colon, a dash, or a Japanese or Korean topic
# particle ("支持率は35%", "긍정률은 25%").
_ADJACENT = re.compile(_fold_pattern(r"[\s:=\-–：]{0,3}(?:は|が|も|은|는|이|가|도)?[\s:=\-–：]{0,3}"))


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
    if before and _ADJACENT.fullmatch(folded[lo + before[-1].end():start]):
        m = before[-1]
        hit = (m, lo + m.start(), lo + m.end())
    elif (after and len(after_text[: after.start()].split()) <= 3 and not re.search(r"[;,.|)、。，；）]", after_text[: after.start()])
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
    start = max(text.rfind(". ", 0, lo) + 2, text.rfind("\n", 0, lo) + 1, text.rfind("。", 0, lo) + 1, lo - 150, 0)
    ends = [i for i in (text.find(". ", hi), text.find("\n", hi), text.find("。", hi)) if i != -1]
    end = min(ends + [hi + 150, len(text)])
    quote = " ".join(text[start:end + 1].split())
    return quote[:limit]


OTHER_SUBJECTS = _words(
    r"ministr\w*|gabinete|cabinet ministers?|congres\w*|parlament\w*|senad\w*|diputad\w*|alcald\w*|gobernador\w*"
    r"|partid\w*|oposici\w*|opposition|candidat\w*|carabiner\w*|poder judicial|fiscal\w*|iglesia|fuerzas armadas"
    r"|policia|police|vicepresident\w*|vice president|primer[ao]? dama|first lady|alcalde|mayor of|the mayor|governor|prefeit\w*",
    r"министр\w*|міністр\w*|депутат\w*|парламент\w*|госдум\w*|государственн\w* дум\w*|верховн\w* рад\w*"
    r"|народно\w* събрани\w*|събрание\w*|скупштин\w*|собрани\w*|парти\w*|парті\w*|кандидат\w*"
    r"|губернатор\w*|мэр\w*|арми\w*|армі\w*|церк\w*|полици\w*|поліці\w*|сми|змі",
    r"장관|국회|정당|민주당|국민의힘|혁신당|개혁신당|진보당|여당|야당|후보|도지사",
    r"党|政党|大臣|知事|候補|議員|自民|立憲|維新|公明|国民民主|共産|れいわ|参政|政黨|議員|议员|局長|局长|司長|司长",
    r"المعارضة|البرلمان|الوزير|وزير|حزب",
)


# A figure for a subgroup, not for everyone: "among those who...", "entre quienes...", "серед тих, хто...".
SUBGROUP = _words(
    r"among (?:those|people|respondents) who|among (?:democrats|republicans|independents|supporters|voters of)"
    r"|entre (?:quienes|los que|las que|aqueles que|os que)|entre los (?:votantes|simpatizantes|electores)"
    r"|parmi (?:ceux|les sympathisants|les electeurs)|unter (?:denjenigen|den anhangern)",
    r"серед тих|среди тех|серед прихильник\w*|среди сторонник\w*|серед виборц\w*|среди избирател\w*",
    r"지지층|応援層|支持層|無党派層",
)

# A survey of a narrower population than the series' own: young people, an age band.
RESTRICTED = _words(
    r"(?:de|entre)\s+1[4-8]\s+(?:a|y)\s+[2-3]\d\s+anos|1[4-8]\s*(?:-|–|a)\s*[2-3]\d\s+anos"
    r"|(?:aged|ages)\s+1[4-8]\s*(?:-|–|to)\s*[2-3]\d|encuesta\s+(?:nacional\s+)?(?:de\s+)?jovenes"
    r"|entre\s+(?:los\s+)?jovenes|among\s+young\s+(?:people|adults|voters)|youth\s+(?:survey|poll)",
    r"среди\s+молодеж\w*|серед\s+молод\w*",
)


# A proper name right after the keyword is whose rating it is: "aprobación de Bachelet",
# "aprueba el desempeño de Rabat", "approval of President Biden", "одобряют деятельность Путина".
_CAP = "A-ZÁÉÍÓÚÑÂÊÔÃÕÇÀÈÌÒÙÜÏËА-ЯЁІЇЄҐ"
_NAMED_AFTER = re.compile(
    r"^[ \t,:]*(?i:(?:de|del|a|al|of|for|do|da|du|des|von|на)\s+)?(?i:(?:el|la|los|las|the|o|le)\s+)?"
    r"(?i:(?:gesti[oó]n|desempe[nñ]o|labor|trabajo|job|performance|governo|gobierno|government"
    r"|деятельност\w*|діяльн\w*|работ\w*|робот\w*)\s+(?:(?:de|del|of|do|da|на)\s+)?(?:el\s+|la\s+|the\s+)?)?"
    rf"((?:[{_CAP}][\w'’-]*\.?\s*){{1,5}})"
)
# Where a clause starts, looking back from a keyword (for subjects written before it).
_CLAUSE_START = re.compile(r"[.;:!?\n、。，；]")


@lru_cache(maxsize=4096)
def _token_re(token: str) -> re.Pattern:
    sc = script_of(token)
    if sc in _NO_BOUNDARY:
        return re.compile(re.escape(token))
    if sc == "cyrillic" and len(token) >= 5:  # inflected: "путин" -> "путина", "зеленський" -> "зеленського"
        return re.compile(rf"\b{re.escape(token[:max(4, len(token) - 2)])}\w*")
    return re.compile(rf"\b{re.escape(token)}\b")


def _has(tokens, folded: str) -> bool:
    return any(_token_re(t).search(folded) for t in tokens)


def about_leader(text: str, reading: Reading, tokens: list[str], *, others: list[str] = (),
                 office: str | None = None, require_office_or_name: bool = True) -> bool:
    """The reading's keyword is about the leader:

    - no other office holder or institution is named right after the keyword ("aprobación de los
      ministros", "aprueba el desempeño de Rabat"), nor, in Japanese, Korean, Russian, Ukrainian and
      Arabic, right before it in the same clause ("自民党の支持率", "더불어민주당 지지율",
      "деятельность правительства одобряют"), unless the leader is named there;
    - for a president's series, the government or prime minister is not the subject, and the reverse;
    - it is not the figure of a subgroup ("among those who...", "серед тих, хто...") or of a survey of
      young people only ("1.000 casos de 18 a 29 años");
    - no earlier leader (`others`, name tokens) is named near it unless the current one is too
      ("el Presidente Gabriel Boric obtiene una aprobación de 27%");
    - the leader or the office is named near it.
    """
    folded = fold_same_length(text)
    ks, ke = reading.keyword_span
    own_office, other_office = office_words(office)

    def other_subject(window: str) -> bool:
        if _has(tokens, window):
            return False
        if OTHER_SUBJECTS.search(window):
            return True
        # the other office, unless the words also name this one ("presidente del consiglio")
        return bool(other_office and other_office.search(window) and not own_office.search(window))

    if other_subject(folded[ks:ke + 45]):
        return False
    if SUBGROUP.search(folded[max(0, ks - 80):ke + 40]):
        return False
    lo = max(folded.rfind(". ", 0, ks) + 2, folded.rfind("\n", 0, ks) + 1, ks - 300, 0)
    hi = min([i for i in (folded.find(". ", ke), folded.find("\n", ke)) if i != -1] + [ke + 200])
    if RESTRICTED.search(folded[lo:hi]):
        return False
    if script_of(text[ks:ke]) != "latin":
        starts = [m.end() for m in _CLAUSE_START.finditer(folded, max(0, ks - 30), ks)]
        if other_subject(folded[(starts[-1] if starts else max(0, ks - 30)):ks]):
            return False
    m = _NAMED_AFTER.match(text[ke:ke + 80])
    if m:
        named = fold_same_length(m.group(1))
        if not _has(tokens, named) and not own_office.search(named):
            return False
    near = folded[max(0, ks - 90):ke + 120]
    if others and _has(others, near) and not _has(tokens, near):
        return False
    if not require_office_or_name:
        return True
    return _has(tokens, near) or bool(own_office.search(near))


def mentions_rating(text: str, families: set[str], tokens: list[str]) -> bool:
    """The text names a rating keyword of these families, a percentage, and the leader or the office:
    worth a look by hand even when no value could be read."""
    folded = fold_same_length(text)
    if not _PCT.search(folded) or not (_has(tokens, folded) or OFFICE_WORDS.search(folded)):
        return False
    return any(_KEYWORDS[int(m.lastgroup[1:])][0] in families for m in _KW.finditer(folded))


def names_rating(text: str, families: set[str]) -> bool:
    """The text uses a rating keyword of these families ("支持率", "aprobación", "довіряють")."""
    return any(_KEYWORDS[int(m.lastgroup[1:])][0] in families for m in _KW.finditer(fold_same_length(text)))


def has_percentage(text: str) -> bool:
    return bool(_PCT.search(fold_same_length(text)))


def mentions(text: str, tokens: list[str]) -> bool:
    return _has(tokens, fold_same_length(text))


def mentions_office(text: str) -> bool:
    return bool(OFFICE_WORDS.search(fold_same_length(text)))


_SAMPLE = re.compile(_fold_pattern(
    r"(?:\bn\s*=\s*|muestra de\s+|amostra de\s+|sample of\s+|응답자\s*|有効回答\s*)(\d{1,3}(?:[.,]\d{3})+|\d{3,6})"
    r"|(\d{1,3}(?:[.,]\d{3})+|\d{3,6})\s*(?:casos|entrevistas|encuestados|personas|respondents|adults|interviews"
    r"|entrevistados|명|人|человек|респондент\w*|осіб|опитаних)"
))


def sample_size(text: str) -> int | None:
    m = _SAMPLE.search(fold_same_length(text))
    if not m:
        return None
    n = int(re.sub(r"[.,]", "", m.group(1) or m.group(2)))
    return n if 50 <= n <= 200_000 else None
