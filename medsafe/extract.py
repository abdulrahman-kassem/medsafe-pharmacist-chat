"""Turn free prescription text into structured items.

Handles the way Egyptian prescriptions are actually written: Arabic script,
Latin brand names, Arabic-Indic digits, mixed dose units and shorthand
frequency codes. Matching is n-gram longest-first over a normalised form, with
a fuzzy fallback for spelling variation, so "كونكور" and "Concor" both land on
bisoprolol and "بنادول" and "بانادول" both land on paracetamol.

Anything the extractor is not sure about is flagged for review rather than
dropped silently.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .terminology import normalize, similarity, tokens

MAX_NGRAM = 4
FUZZY_THRESHOLD = 0.86

DOSE_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(mg|mgs|milligram(?:s)?|ملجم|مجم|مج|g|gm|gram(?:s)?|جم|"
    r"mcg|µg|ug|microgram(?:s)?|ميكروجرام|iu|unit(?:s)?|وحده|وحدة|ml|مل|%)\b"
)
UNIT_CANON = {
    "mg": ("mg", 1), "mgs": ("mg", 1), "milligram": ("mg", 1), "milligrams": ("mg", 1),
    "ملجم": ("mg", 1), "مجم": ("mg", 1), "مج": ("mg", 1),
    "g": ("g", 1), "gm": ("g", 1), "gram": ("g", 1), "grams": ("g", 1), "جم": ("g", 1),
    "mcg": ("mcg", 1), "µg": ("mcg", 1), "ug": ("mcg", 1), "microgram": ("mcg", 1),
    "micrograms": ("mcg", 1), "ميكروجرام": ("mcg", 1),
    "iu": ("IU", 1), "unit": ("IU", 1), "units": ("IU", 1), "وحده": ("IU", 1), "وحدة": ("IU", 1),
    "ml": ("mL", 1), "مل": ("mL", 1), "%": ("%", 1),
}

FREQUENCY_PATTERNS = [
    (re.compile(r"(?:كل|every)\s*(\d+)\s*(?:ساعه|ساعات|hours?|hrs?|h)\b"), "hourly"),
    (re.compile(r"\bq(\d+)h\b"), "hourly"),
    (re.compile(r"مره\s*(?:في\s*)?(?:اليوم|يوميا)|مره\s*واحده|\b(?:od|qd|once daily|once a day|daily|nocte)\b"), "once daily"),
    (re.compile(r"مرتين(?:\s*(?:في\s*)?(?:اليوم|يوميا))?|\b(?:bd|bid|twice daily|two times daily)\b"), "twice daily"),
    (re.compile(r"(?:3|تلات|ثلاث|تلاته|ثلاثه)\s*مرات|\b(?:tds|tid|three times daily)\b"), "three times daily"),
    (re.compile(r"(?:4|اربع|اربعه)\s*مرات|\b(?:qid|qds|four times daily)\b"), "four times daily"),
    (re.compile(r"قبل\s*النوم|عند\s*النوم|بالليل|\bhs\b|\bat night\b"), "at night"),
    (re.compile(r"عند\s*(?:اللزوم|الحاجه)|حسب\s*اللزوم|لو\s*احتاج|\b(?:prn|sos|as needed)\b"), "as needed"),
    (re.compile(r"مره\s*(?:في\s*)?الاسبوع|اسبوعيا|\b(?:once weekly|weekly)\b"), "once weekly"),
]
HOURS_TO_FREQ = {4: "four times daily", 6: "four times daily", 8: "three times daily",
                 12: "twice daily", 24: "once daily"}

FORM_PATTERNS = [
    (re.compile(r"اقراص|قرص|تابلت|\b(?:tablet|tab|tabs)\b"), "tablet"),
    (re.compile(r"كبسولات|كبسوله|\b(?:capsule|caps|cap)\b"), "capsule"),
    (re.compile(r"شراب|سائل|معلق|\b(?:syrup|suspension|solution)\b"), "syrup"),
    (re.compile(r"امبول|امبولات|\b(?:ampoule|ampoule|amp)\b"), "ampoule"),
    (re.compile(r"فيال|\b(?:vial)\b"), "vial"),
    (re.compile(r"نقط|\b(?:drops|eye drops)\b"), "drops"),
    (re.compile(r"لبوس|تحاميل|\b(?:suppositor(?:y|ies)|rectal)\b"), "suppository"),
    (re.compile(r"مرهم|كريم|\b(?:ointment|cream)\b"), "cream"),
    (re.compile(r"بخاخ|\b(?:spray|inhaler)\b"), "inhaler"),
    (re.compile(r"اقلام|قلم|\b(?:pen|prefilled pen)\b"), "pen"),
]
FORM_ROUTE = {"tablet": "oral", "capsule": "oral", "syrup": "oral", "suppository": "rectal",
              "cream": "topical", "inhaler": "inhaled", "drops": "topical", "ampoule": "injection",
              "vial": "injection", "pen": "subcutaneous"}

ROUTE_PATTERNS = [
    (re.compile(r"وريد|\b(?:iv|intravenous)\b"), "IV"),
    (re.compile(r"عضل|\b(?:im|intramuscular)\b"), "IM"),
    (re.compile(r"تحت\s*الجلد|\b(?:sc|subcutaneous)\b"), "SC"),
    (re.compile(r"تحت\s*اللسان|\b(?:sublingual|sl)\b"), "sublingual"),
    (re.compile(r"موضعي|دهان|\b(?:topical)\b"), "topical"),
    (re.compile(r"شرج|\b(?:rectal)\b"), "rectal"),
    (re.compile(r"استنشاق|\b(?:inhaled|inhalation)\b"), "inhaled"),
    (re.compile(r"عن\s*طريق\s*الفم|فموي|\b(?:oral|po|by mouth)\b"), "oral"),
]

DURATION_RE = re.compile(
    r"(?:لمده|لمدة|for)\s*(\d+|اسبوع|شهر|يومين|اسبوعين)\s*(يوم|ايام|days?|اسبوع|weeks?|شهر|months?)?"
)
STOPWORDS = set("""
tab tabs tablet cap caps capsule قرص اقراص كبسوله كبسولات شراب امبول فيال نقطه نقط لبوس مرهم كريم بخاخ
mg gm g mcg ml iu وحده وحدة مل مجم ملجم جم مره مرتين مرات يوم يوميا اسبوع اسبوعين شهر لمده عند قبل بعد كل ساعه ساعات
في من عن طريق الفم اللي هو هي مع او و ثم عند اللزوم الحاجه احتاج حسب حسب اللزوم صباحا مساءا ليلا نوم النوم
od bd tds tid qid qds prn sos hs po iv im sc sl oral by mouth once twice three four times daily a day as needed
and with for of the to take use using patient dr دكتور الدكتور روشته تذكره تاريخ الاسم السن عياده مستشفي
""".split())


@dataclass
class LexEntry:
    key: str
    brand_id: str | None
    drug_id: str
    display: str
    kind: str
    confidence: float


@dataclass
class DrugMatch:
    entry: LexEntry
    start: int
    end: int
    surface: str
    method: str
    confidence: float


@dataclass
class ExtractedItem:
    line_no: int
    raw_text: str
    drug_id: str | None = None
    brand_id: str | None = None
    display: str = ""
    generic_name: str = ""
    dose: str = ""
    unit: str = ""
    form: str = ""
    frequency: str = ""
    route: str = ""
    duration: str = ""
    confidence: float = 0.0
    match_method: str = ""
    needs_review: int = 0
    review_note: str = ""
    extra: dict = field(default_factory=dict)


class DrugLexicon:
    """Normalised index over brands, aliases and generic names."""

    def __init__(self, brands: list[dict], drugs: list[dict]):
        self.drugs = {d["drug_id"]: d for d in drugs}
        self.exact: dict[str, LexEntry] = {}
        self.pool: list[LexEntry] = []
        for b in brands:
            display = f"{b['brand_name_en']} {b.get('strength') or ''}".strip()
            keys = [b["brand_name_en"], b.get("brand_name_ar")] + list(b.get("search_terms") or [])
            for key in keys:
                self._add(key, b["brand_id"], b["drug_id"], display, "brand", 0.98)
        for d in drugs:
            for key in (d["generic_name"], d.get("name_ar")):
                self._add(key, None, d["drug_id"], d["generic_name"], "generic", 0.88)

    def _add(self, key, brand_id, drug_id, display, kind, confidence):
        norm = normalize(key or "")
        if not norm or len(norm.replace(" ", "")) < 3:
            return
        entry = LexEntry(norm, brand_id, drug_id, display, kind, confidence)
        self.pool.append(entry)
        self.exact.setdefault(norm, entry)

    def find(self, line: str) -> list[DrugMatch]:
        toks = tokens(line)
        matches: list[DrugMatch] = []
        i = 0
        while i < len(toks):
            hit = None
            for n in range(min(MAX_NGRAM, len(toks) - i), 0, -1):
                candidate = " ".join(toks[i:i + n])
                entry = self.exact.get(candidate)
                if entry:
                    hit = DrugMatch(entry, i, i + n, candidate, "exact", entry.confidence)
                    break
            if hit is None:
                hit = self._fuzzy(toks, i)
            if hit:
                matches.append(hit)
                i = hit.end
            else:
                i += 1
        return matches

    def _fuzzy(self, toks: list[str], i: int) -> DrugMatch | None:
        best = None
        best_score = 0.0
        for n in (2, 1):
            if i + n > len(toks):
                continue
            candidate = " ".join(toks[i:i + n])
            if len(candidate.replace(" ", "")) < 4:
                continue
            for entry in self.pool:
                if abs(len(entry.key) - len(candidate)) > 3:
                    continue
                score = similarity(candidate, entry.key)
                if score > best_score:
                    best, best_score = (entry, n), score
            if best and best_score >= FUZZY_THRESHOLD + 0.06:
                break
        if best and best_score >= FUZZY_THRESHOLD:
            entry, n = best
            surface = " ".join(toks[i:i + n])
            return DrugMatch(entry, i, i + n, surface, "fuzzy", round(best_score, 2) * 0.9)
        return None


def _dose(segment: str) -> tuple[str, str]:
    m = DOSE_RE.search(normalize(segment))
    if not m:
        return "", ""
    value = m.group(1).replace(",", ".")
    unit = UNIT_CANON.get(m.group(2), (m.group(2), 1))
    return f"{value} {unit[0]}", unit[0]


def _frequency(segment: str) -> str:
    norm = normalize(segment)
    for pattern, label in FREQUENCY_PATTERNS:
        m = pattern.search(norm)
        if not m:
            continue
        if label == "hourly":
            hours = int(m.group(1))
            return f"every {hours} hours ({HOURS_TO_FREQ.get(hours, 'custom interval')})"
        return label
    return ""


def _form(segment: str) -> str:
    norm = normalize(segment)
    for pattern, label in FORM_PATTERNS:
        if pattern.search(norm):
            return label
    return ""


def _route(segment: str, form: str) -> str:
    norm = normalize(segment)
    for pattern, label in ROUTE_PATTERNS:
        if pattern.search(norm):
            return label
    return FORM_ROUTE.get(form, "")


DURATION_WORDS = {"يوم": "day", "ايام": "days", "اسبوع": "week", "اسابيع": "weeks",
                  "شهر": "month", "شهور": "months", "يومين": "2 days", "اسبوعين": "2 weeks"}


def _duration(segment: str) -> str:
    m = DURATION_RE.search(normalize(segment))
    if not m:
        return ""
    parts = [DURATION_WORDS.get(g, g) for g in m.groups() if g]
    if len(parts) == 2 and parts[1] in ("day", "week", "month"):
        parts[1] += "s"
    return " ".join(parts)


def extract(text: str, lexicon: DrugLexicon) -> dict:
    """Extract items from free text. Returns items, unmatched fragments and stats."""
    items: list[ExtractedItem] = []
    unmatched: list[str] = []
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]

    for line_no, line in enumerate(lines, start=1):
        matches = lexicon.find(line)
        if not matches:
            if len(tokens(line)) >= 2:
                items.append(ExtractedItem(
                    line_no=line_no, raw_text=line, confidence=0.0, match_method="none",
                    needs_review=1, review_note="no known drug name in this line",
                ))
                unmatched.append(line)
            continue
        toks = tokens(line)
        for idx, m in enumerate(matches):
            seg_start = m.start
            seg_end = matches[idx + 1].start if idx + 1 < len(matches) else len(toks)
            segment = " ".join(toks[seg_start:seg_end])
            dose, unit = _dose(segment)
            form = _form(segment)
            drug = lexicon.drugs.get(m.entry.drug_id, {})
            item = ExtractedItem(
                line_no=line_no,
                raw_text=segment,
                drug_id=m.entry.drug_id,
                brand_id=m.entry.brand_id,
                display=m.entry.display,
                generic_name=drug.get("generic_name", ""),
                dose=dose,
                unit=unit,
                form=form,
                frequency=_frequency(segment),
                route=_route(segment, form),
                duration=_duration(segment),
                confidence=m.confidence,
                match_method=m.method,
            )
            reasons = []
            if m.method == "fuzzy":
                reasons.append(f"approximate match on '{m.surface}'")
            if not dose:
                reasons.append("no dose found in the line")
            if m.entry.kind == "generic":
                reasons.append("matched on generic name, brand not recognised")
            if reasons:
                item.needs_review = 1
                item.review_note = "; ".join(reasons)
            items.append(item)

    leftovers = []
    for line in lines:
        if line in unmatched:
            continue
        matched_surfaces = {m.surface for m in lexicon.find(line)}
        rest = [t for t in tokens(line) if t not in STOPWORDS and not t.isdigit()
                and t not in matched_surfaces and len(t) >= 3]
        if rest:
            leftovers.append({"line": line, "tokens": rest[:6]})
    return {
        "items": items,
        "unmatched_lines": unmatched,
        "leftover_tokens": leftovers,
        "stats": {
            "lines": len(lines),
            "items": len(items),
            "resolved": sum(1 for i in items if i.drug_id),
            "needs_review": sum(1 for i in items if i.needs_review),
            "with_dose": sum(1 for i in items if i.dose),
        },
    }
