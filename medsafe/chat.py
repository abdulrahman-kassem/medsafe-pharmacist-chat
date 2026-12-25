"""Conversation layer: an Arabic chat over the existing checking engine.

This module adds no clinical knowledge of its own. It resolves the names the
pharmacist types through the same brand lexicon the rest of the app uses, runs
the same interaction and duplicate rules, and speaks the answer back in
Egyptian Arabic. When a name cannot be resolved or no rule covers a pair it
says so instead of filling the gap.

The Arabic text for each rule lives in ``data/interactions_ar.psv`` and
``data/duplicate_ar.psv``, keyed by rule id, so a translator can work on the
wording without touching code.
"""

from __future__ import annotations

import csv
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import engine, extract
from .dataset import DATA_DIR
from .terminology import is_arabic, normalize, similarity

SEVERITY_AR = {
    "contraindicated": "ممنوع مع بعض",
    "major": "تداخل خطير",
    "moderate": "تداخل متوسط",
    "minor": "تداخل بسيط",
}
CLASS_AR = {
    "Anticoagulant": "مضاد تخثر", "VKA": "مضاد فيتامين ك", "Antiplatelet": "مضاد صفائح",
    "P2Y12 inhibitor": "مثبط P2Y12", "NSAID": "مضاد التهاب غير ستيرويدي",
    "Analgesic": "مسكن", "Antipyretic": "خافض حرارة", "Opioid": "أفيوني",
    "Serotonergic": "سيروتونيني", "ACE inhibitor": "مثبط الإنزيم المحول للأنجيوتنسين",
    "ARB": "حاصر مستقبلات الأنجيوتنسين", "Potassium-sparing diuretic": "مدر حفظ بوتاسيوم",
    "MRA": "حاصر مستقبل المينيرالوكورتيكويد", "Loop diuretic": "مدر عروة",
    "Thiazide diuretic": "مدر ثيازيد", "Beta blocker": "حاصر بيتا",
    "Calcium channel blocker": "حاصر قنوات الكالسيوم", "Non-DHP CCB": "حاصر كالسيوم غير ديهيدروبيريديني",
    "DHP CCB": "حاصر كالسيوم ديهيدروبيريديني", "Cardiac glycoside": "جليكوزيد قلبي",
    "Antiarrhythmic": "مضاد اضطراب نظم", "Class III": "مضاد اضطراب نظم فئة III",
    "Statin": "ستاتين", "Biguanide": "بيجوانيد", "Sulfonylurea": "سلفونيل يوريا",
    "Insulin": "أنسولين", "Thyroid hormone": "هرمون غدة درقية", "PPI": "مثبط مضخة بروتون",
    "Penicillin": "بنسلين", "Antibiotic": "مضاد حيوي", "Cephalosporin": "سيفالوسبورين",
    "Macrolide": "ماكروليد", "QT-prolonging": "بيطوّل QT", "Fluoroquinolone": "فلوروكينولون",
    "Nitroimidazole": "نيتروإيميدازول", "Sulfonamide": "سلفوناميد", "Azole antifungal": "مضاد فطريات آزولي",
    "Antitubercular": "مضاد سل", "SSRI": "مضاد اكتئاب SSRI", "TCA": "مضاد اكتئاب ثلاثي الحلقات",
    "Anticholinergic": "مضاد كوليني", "Antiepileptic": "مضاد صرع", "Xanthine oxidase inhibitor": "مثبط زانثين أوكسيديز",
    "Immunosuppressant": "مثبط مناعة", "Thiopurine": "ثيوبورين", "Antimetabolite": "مضاد أيض",
    "Mood stabilizer": "مثبت مزاج", "Corticosteroid": "كورتيكوستيرويد", "PDE5 inhibitor": "مثبط PDE5",
    "Nitrate": "نيترات", "Vasodilator": "موسع أوعية", "Antiemetic": "مضاد قيء",
    "Muscle relaxant": "مرخي عضلات", "Alpha-2 agonist": "محفز ألفا-2", "Bronchodilator": "موسع شعب",
    "Xanthine": "زانثين", "Combined oral contraceptive": "حبوب منع حمل مركبة",
    "Mineral supplement": "مكمل معدني", "Antacid": "مضاد حموضة", "Iron supplement": "مكمل حديد",
    "Benzodiazepine": "بنزوديازيبين",
}
HIDDEN_CLASSES = ("CYP",)


def classes_ar(classes: list[str], limit: int = 3) -> list[str]:
    """Readable Arabic classes, dropping enzyme-mechanism tags."""
    out = []
    for c in classes:
        if any(c.startswith(h) for h in HIDDEN_CLASSES):
            continue
        label = CLASS_AR.get(c)
        if label and label not in out:
            out.append(label)
    return out[:limit]


KIND_AR = {
    "interaction": "تداخل دوائي",
    "duplicate": "تكرار علاجي",
    "allergy": "حساسية",
    "renal": "جرعة كلوية",
}

WELCOME_TEXT = (
    "أهلًا. اكتب اسمين أدوية — بالعربي أو الإنجليزي أو فرانكو — أو الصق سطر روشتة، "
    "وأنا أقولك فيه تداخل ولا لأ، وسببه، وإيه تعمله، وبديل من الكتالوج المصري.\n"
    "البيانات اللي عندي نموذج تجريبي، مش مرجع طبي معتمد."
)
EXAMPLES = ["وارفارين وبروفين", "كونكور وكلاسيد", "أوميبرازول وبلافكس"]

RESET_WORDS = {"امسح", "امسحلي", "مسح", "جديد", "جديده", "ابدأ", "ابدا", "reset", "clear", "restart"}
REMOVE_WORDS = ("شيل", "امسح ", "احذف", "remove")
LIST_WORDS = {"فاضل", "القايمه", "القائمة", "عندي", "الادويه", "list"}
HELP_WORDS = {"مساعده", "مساعده؟", "help", "ازاي", "بتعمل", "مين", "انت"}


# --------------------------------------------------------------------------
# Arabic content for the rules
# --------------------------------------------------------------------------

def _load_psv(name: str) -> list[dict]:
    path = Path(DATA_DIR) / name
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return [dict(r) for r in csv.DictReader(fh, delimiter="|")]


AR_RULES = {r["rule_id"]: r for r in _load_psv("interactions_ar.psv")}
AR_DUPLICATES = {r["rule_id"]: r for r in _load_psv("duplicate_ar.psv")}
ALTERNATIVES: dict[str, list[dict]] = {}
for _row in _load_psv("alternatives.psv"):
    ALTERNATIVES.setdefault(_row["class"], []).append(_row)


# --------------------------------------------------------------------------
# Lexicon that also understands Franco-Arabic spelling
# --------------------------------------------------------------------------

TRANSLIT = {
    "ا": "a", "أ": "a", "إ": "a", "آ": "a", "ب": "b", "ت": "t", "ث": "th",
    "ج": "g", "ح": "h", "خ": "kh", "د": "d", "ذ": "z", "ر": "r", "ز": "z",
    "س": "s", "ش": "sh", "ص": "s", "ض": "d", "ط": "t", "ظ": "z", "ع": "a",
    "غ": "gh", "ف": "f", "ق": "k", "ك": "k", "ل": "l", "م": "m", "ن": "n",
    "ه": "h", "و": "o", "ي": "i", "ى": "a", "ة": "a", "ء": "", "ئ": "i",
    "ؤ": "o", "ﻻ": "la",
}
FRANCO_DIGITS = str.maketrans({"2": "a", "3": "a", "5": "kh", "6": "t", "7": "h", "9": "s", "4": "th"})


def transliterate(arabic: str) -> str:
    """Rough Arabic -> Latin skeleton, so 'banadol' reaches 'بنادول'."""
    return "".join(TRANSLIT.get(ch, ch) for ch in arabic or "")


def _skeleton(latin: str) -> str:
    """Drop vowels so spelling variants collapse onto one form."""
    out = "".join(ch for ch in latin.lower() if ch not in "aeiou")
    return out or latin.lower()


CHAT_STOPWORDS = set("""
في من عن على الى الي اليوم يوم دواء دوائي ادويه الادويه الدوا دوا مره مرتين ثلاث تلات اربع مرات
كل ساعه ساعات صباح مساء ليل نوم قبل بعد مع او و ثم عند اللزوم الحاجه حسب احتاج محتاج ممكن
مجم ملجم مل جم mg gm mcg ml iu وحده وحدة اقراص قرص كبسوله كبسولات شراب نقطه نقط لبوس مرهم كريم
بخاخ امبول فيال تابلت تابلتس ايه ايش هل فيه ولا لو ازاي يعني ده دي دا اللي بتاع
ينفع ينفعني ينفعوا اخد آخد خد استخدم استخدام عايز عاوز اقول بينهم بين معاهم سوا بعض بعضهم
علاج امن آمن خطر تداخل تداخلات فيهم والا نفس الشخص مره واحده سؤال اسأل ساعدني
""".split())


class ChatLexicon(extract.DrugLexicon):
    """The app's lexicon plus Latin spellings of the Arabic brand names."""

    FUZZY = 0.80

    def __init__(self, brands: list[dict], drugs: list[dict]):
        super().__init__(brands, drugs)
        self.brands = {b["brand_id"]: b for b in brands}
        for b in brands:
            display = f"{b['brand_name_en']} {b.get('strength') or ''}".strip()
            sources = [b.get("brand_name_ar")] + list(b.get("search_terms") or [])
            for source in sources:
                if not source or not any("\u0600" <= c <= "\u06FF" for c in source):
                    continue
                latin = transliterate(source)
                self._add(latin, b["brand_id"], b["drug_id"], display, "brand", 0.9)
                self._add(_skeleton(latin), b["brand_id"], b["drug_id"], display, "brand", 0.86)

    def _fuzzy(self, toks, i: int):
        """Fuzzy match with a stricter bar in Arabic than in Latin.

        Two Arabic words that differ by one letter are often two different
        drugs, so an approximate Arabic hit has to be very close to count.
        """
        best, best_score = None, 0.0
        for n in (2, 1):
            if i + n > len(toks):
                continue
            window = toks[i:i + n]
            if all(t in CHAT_STOPWORDS or t.isdigit() for t in window):
                continue
            flat = "".join(window)
            if len(flat) < 4:
                continue
            threshold = 0.90 if is_arabic(flat) else self.FUZZY
            local_entry, local_score = None, 0.0
            for entry in self.pool:
                key = entry.key.replace(" ", "")
                if abs(len(key) - len(flat)) > 3:
                    continue
                score = similarity(flat, key)
                if score > local_score:
                    local_entry, local_score = entry, score
            if local_entry and local_score >= threshold and local_score > best_score:
                best, best_score = (local_entry, n), local_score
            if best and best_score >= threshold + 0.06:
                break
        if best:
            entry, n = best
            return extract.DrugMatch(entry, i, i + n, " ".join(toks[i:i + n]), "fuzzy",
                                     round(best_score, 2) * 0.9)
        return None

    def find(self, line: str) -> list[extract.DrugMatch]:
        """Like the base finder, but drops matches made of ordinary words."""
        kept = []
        for m in super().find(line):
            if all(t in CHAT_STOPWORDS or t.isdigit() for t in m.surface.split()):
                continue
            kept.append(m)
        return kept

    def find_franco(self, line: str) -> list[extract.DrugMatch]:
        """Second pass for tokens written with franco digits (banadol, 7agar)."""
        toks = normalize(line).split()
        converted = " ".join(t.translate(FRANCO_DIGITS) if any(ch.isdigit() for ch in t) else t
                             for t in toks)
        if converted == " ".join(toks):
            return []
        return self.find(converted)


def build_lexicon(conn) -> ChatLexicon:
    brands = []
    for r in conn.execute("SELECT * FROM brands").fetchall():
        b = dict(r)
        b["search_terms"] = [t for t in (b.get("search_terms") or "").split("|") if t]
        brands.append(b)
    drugs = []
    for r in conn.execute("SELECT * FROM drugs").fetchall():
        d = dict(r)
        d["classes"] = [c for c in (d.get("classes") or "").split("|") if c]
        drugs.append(d)
    return ChatLexicon(brands, drugs)


# --------------------------------------------------------------------------
# Sessions
# --------------------------------------------------------------------------

@dataclass
class Session:
    sid: str
    drugs: list[dict] = field(default_factory=list)
    pending: list[dict] = field(default_factory=list)
    pending_text: str = ""
    touched: float = field(default_factory=time.time)


SESSIONS: dict[str, Session] = {}
LOCK = threading.Lock()
MAX_SESSIONS = 400


def get_session(sid: str) -> Session:
    with LOCK:
        sess = SESSIONS.get(sid)
        if sess is None:
            sess = Session(sid=sid)
            SESSIONS[sid] = sess
        sess.touched = time.time()
        if len(SESSIONS) > MAX_SESSIONS:
            for old in sorted(SESSIONS.values(), key=lambda s: s.touched)[:50]:
                SESSIONS.pop(old.sid, None)
        return sess


# --------------------------------------------------------------------------
# Drug bookkeeping
# --------------------------------------------------------------------------

def _brand_for(conn, drug_id: str, prefer_arabic: bool = True) -> dict:
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM brands WHERE drug_id = ? ORDER BY brand_id", (drug_id,)).fetchall()]
    if not rows:
        return {}
    if prefer_arabic:
        rows.sort(key=lambda b: (not (b.get("brand_name_ar") or ""),
                                 -len([t for t in (b.get("search_terms") or "").split("|") if t]),
                                 b["brand_id"]))
    return rows[0]


def _drug_card(conn, drug_id: str) -> dict:
    row = conn.execute("SELECT * FROM drugs WHERE drug_id = ?", (drug_id,)).fetchone()
    if not row:
        return {}
    drug = dict(row)
    brand = _brand_for(conn, drug_id)
    return {
        "drug_id": drug_id,
        "generic": drug["generic_name"],
        "name_ar": drug.get("name_ar") or drug["generic_name"],
        "brand_ar": brand.get("brand_name_ar") or "",
        "brand_en": brand.get("brand_name_en") or "",
        "strength": brand.get("strength") or "",
        "classes": [c for c in (drug.get("classes") or "").split("|") if c],
        "high_alert": bool(drug.get("high_alert")),
    }


def _label(card: dict) -> str:
    """How the pharmacist sees a drug in a sentence."""
    if card.get("brand_ar"):
        return f"{card['brand_ar']} ({card['name_ar']})"
    return card.get("name_ar") or card.get("generic", "")


def _add_drug(sess: Session, conn, drug_id: str, brand_id: str | None) -> bool:
    if any(d["drug_id"] == drug_id for d in sess.drugs):
        return False
    card = _drug_card(conn, drug_id)
    if not card:
        return False
    if brand_id:
        row = conn.execute("SELECT * FROM brands WHERE brand_id = ?", (brand_id,)).fetchone()
        if row:
            card["brand_ar"] = row["brand_name_ar"] or card["brand_ar"]
            card["brand_en"] = row["brand_name_en"] or card["brand_en"]
            card["strength"] = row["strength"] or card["strength"]
    card["entered_as"] = brand_id or drug_id
    sess.drugs.append(card)
    return True


# --------------------------------------------------------------------------
# Checking
# --------------------------------------------------------------------------

def check_pair(conn, drug_ids: list[str]) -> list[engine.Finding]:
    """Run the app's own rules over an ad-hoc list of substances."""
    drugs = engine.drug_index(conn)
    rules = engine.rule_index(conn)
    meds = [{"drug_id": d, "patient_id": "", "brand_id": None, "dose": "", "route": "",
             "frequency": "", "start_date": "", "prescriber": "", "status": "active",
             "source": "chat"} for d in drug_ids if d in drugs]
    findings = engine.check_interactions(meds, drugs, rules)
    findings += engine.check_duplicates(conn, meds, drugs)
    return engine.dedupe(findings)


def _alternative_for(conn, finding: engine.Finding, session_drugs: list[str]) -> dict | None:
    """A catalogue substitute for whichever drug in the pair has one."""
    drugs = engine.drug_index(conn)
    pair = [d for d in (finding.drug_a, finding.drug_b) if d]
    # Prefer swapping the second drug of the pair (usually the one just added),
    # then fall back to the first.
    ordered = pair[::-1] + pair
    for target in ordered:
        drug = drugs.get(target)
        if not drug:
            continue
        for cls in drug["classes"]:
            for option in ALTERNATIVES.get(cls, []):
                alt = option["drug_id"]
                if alt == target or alt in session_drugs or alt not in drugs:
                    continue
                partner = [d for d in pair if d != target]
                if partner and check_pair(conn, [alt] + partner):
                    continue  # the substitute would bring its own interaction
                card = _drug_card(conn, alt)
                if not card:
                    continue
                card["note_ar"] = option["note_ar"]
                card["replaces"] = target
                return card
    return None


def _finding_payload(conn, finding: engine.Finding, session_drugs: list[str],
                     session_cards: list[dict] | None = None) -> dict:
    ar = AR_RULES.get(finding.rule_id) or AR_DUPLICATES.get(finding.rule_id) or {}
    mechanism = ar.get("mechanism_ar") or ar.get("message_ar") or ""
    management = ar.get("management_ar") or ""
    cards = {d["drug_id"]: d for d in (_drug_card(conn, finding.drug_a), _drug_card(conn, finding.drug_b)) if d}
    for card in (session_cards or []):
        if card["drug_id"] in cards:
            cards[card["drug_id"]] = card
    if finding.kind == "duplicate" and finding.drug_a == finding.drug_b:
        title = _label(cards.get(finding.drug_a, {})) + " — مكرر"
    elif finding.drug_a and finding.drug_b:
        a, b = cards.get(finding.drug_a, {}), cards.get(finding.drug_b, {})
        title = f"{_label(a) or finding.drug_a} + {_label(b) or finding.drug_b}"
    else:
        title = finding.title
    return {
        "kind": finding.kind,
        "kind_ar": KIND_AR.get(finding.kind, finding.kind),
        "severity": finding.severity,
        "severity_ar": SEVERITY_AR.get(finding.severity, finding.severity),
        "title": title,
        "mechanism_ar": mechanism,
        "management_ar": management,
        "rule_id": finding.rule_id,
        "alternative": _alternative_for(conn, finding, session_drugs),
        "missing_ar": not (mechanism and management),
    }


# --------------------------------------------------------------------------
# Language
# --------------------------------------------------------------------------

def _welcome() -> dict:
    return {"role": "bot", "kind": "welcome", "text": WELCOME_TEXT, "chips": EXAMPLES}


def _resolved_line(added: list[dict]) -> str:
    parts = [f"{d['brand_ar'] or d['generic']} ({d['name_ar']})" if d.get("brand_ar")
             else f"{d['generic']} ({d['name_ar']})" for d in added]
    return "فهمت: " + "، و".join(parts)


def _unknown_message(text: str, suggestions: list[dict]) -> dict:
    if suggestions:
        listed = "\n".join(f"{i}. {s['display']}" for i, s in enumerate(suggestions, start=1))
        return {
            "role": "bot",
            "kind": "suggest",
            "text": ("الاسم ده مش موجود بالحرف في كتالوج الأسماء اللي عندي. "
                     "قصدك واحد من دول؟ اكتب رقمه.\n" + listed),
            "chips": [s["display"] for s in suggestions],
        }
    return {
        "role": "bot",
        "kind": "unknown",
        "text": ("مش لاقي اسم دواء في الرسالة دي في الكتالوج اللي عندي. "
                 "جرّب الاسم التجاري المصري زي «كونكور» أو الاسم العلمي زي «bisoprolol»، "
                 "أو ابعت اسمين في رسالة واحدة."),
        "chips": ["كونكور", "بنادول", "ماريفان"],
    }


def _no_rule_message(drugs: list[dict]) -> dict:
    names = "، و".join(_label(d) for d in drugs)
    return {
        "role": "bot",
        "kind": "no-rule",
        "text": (
            f"الأسماء اتعرفت: {names}. بس مفيش عندي قاعدة تداخل للاتنين دول في البيانات اللي عندي.\n"
            "ده مش معناه إنهم آمنين مع بعض — معناه إني مش عارف. راجع مرجع دوائي تاني أو الصيدلي المسؤول "
            "قبل ما تقرر."
        ),
    }


# --------------------------------------------------------------------------
# Main entry point
# --------------------------------------------------------------------------

def handle(conn, sid: str, text: str) -> dict:
    sess = get_session(sid)
    raw = (text or "").strip()
    norm = normalize(raw)

    if not raw:
        return {"messages": [_welcome()], "state": _state(conn, sess)}

    if norm in RESET_WORDS or norm.startswith("امسح كل") or norm.startswith("ابدأ من جديد"):
        sess.drugs.clear()
        sess.pending.clear()
        return {"messages": [{
            "role": "bot", "kind": "reset",
            "text": "مسحت اللي فات. ابدأ بأي دواءين.",
            "chips": ["وارفارين وبروفين", "كونكور وكلاسيد"],
        }], "state": _state(conn, sess)}

    if norm in HELP_WORDS or norm.startswith("بتعمل ايه"):
        return {"messages": [{
            "role": "bot", "kind": "help",
            "text": ("بكتبلك اسمين أدوية أو سطر روشتة، وأقولك: فيه تداخل ولا لأ، شدته، سببه، "
                     "تعمل إيه، وبديل من الكتالوج المصري. بقدر أضيف دواء بدواء في نفس المحادثة، "
                     "وأشيل دواء لو قلت «شيل» واسمه. وبسيب المحادثة لما تقول «امسح»."),
        }], "state": _state(conn, sess)}

    lexicon = build_lexicon(conn)

    # Removing a drug from the running list
    if any(norm.startswith(w.strip()) for w in REMOVE_WORDS):
        found = lexicon.find(raw)
        if not found and sess.drugs:
            return {"messages": [{"role": "bot", "kind": "ask-remove",
                                  "text": "تشيل أنهي واحد؟ " + "، ".join(_label(d) for d in sess.drugs),
                                  "chips": [_label(d) for d in sess.drugs]}],
                    "state": _state(conn, sess)}
        if found:
            target = found[0].entry.drug_id
            before = len(sess.drugs)
            before_drugs = list(sess.drugs)
            sess.drugs = [d for d in sess.drugs if d["drug_id"] != target]
            if len(sess.drugs) < before:
                removed = next((d for d in before_drugs if d["drug_id"] == target), None)
                label = _label(removed) if removed else found[0].entry.display
                rest = "، ".join(_label(d) for d in sess.drugs) or "مفيش حاجة."
                return {"messages": [{"role": "bot", "kind": "removed",
                                      "text": f"شلت {label}. باقي: {rest}"}],
                        "state": _state(conn, sess)}

    # Answering a "which one did you mean" question
    if sess.pending:
        picked = _pick_pending(conn, sess, raw, lexicon)
        if picked is not None:
            sess.pending.clear()
            messages = picked
            messages += _after_add(conn, sess)
            return {"messages": messages, "state": _state(conn, sess)}

    # Resolve drug names in the message
    matches = lexicon.find(raw)
    if not matches:
        matches = lexicon.find_franco(raw)

    added: list[dict] = []
    unresolved: list[str] = []
    for m in matches:
        brand_id = m.entry.brand_id
        if _add_drug(sess, conn, m.entry.drug_id, brand_id):
            added.append(sess.drugs[-1])

    if not matches and _is_greeting(norm):
        return {"messages": [{
            "role": "bot", "kind": "greeting",
            "text": "وعليكم السلام. اكتب اسمين أدوية أو سطر روشتة وأنا أشوف التداخل بينهم.",
            "chips": EXAMPLES,
        }], "state": _state(conn, sess)}

    if not matches:
        suggestions = _suggest(lexicon, raw)
        sess.pending = suggestions
        sess.pending_text = raw
        return {"messages": [_unknown_message(raw, suggestions)], "state": _state(conn, sess)}

    messages: list[dict] = []
    if added:
        messages.append({"role": "bot", "kind": "resolved", "text": _resolved_line(added)})
    elif matches:
        dup = _label(sess.drugs[-1]) if sess.drugs else matches[0].entry.display
        messages.append({"role": "bot", "kind": "already",
                         "text": f"{dup} موجود بالفعل في القائمة. هات دواء تاني أو قول «امسح» تبدأ من جديد."})

    messages += _after_add(conn, sess)

    # the question about an unrecognised name goes last, so it is the thing
    # waiting for an answer
    leftover = _leftovers(raw, matches)
    if leftover:
        word = leftover[0]
        guess = _suggest(lexicon, word, k=2)
        more = " و«" + "» و«".join(leftover[1:3]) + "»" if len(leftover) > 1 else ""
        text = f"مش لاقي «{word}»{more} في كتالوج الأسماء اللي عندي."
        if guess:
            text += " قصدك " + " ولا ".join(g["display"] for g in guess) + "؟"
            sess.pending = guess
        messages.append({"role": "bot", "kind": "unknown-word", "text": text,
                         "chips": [g["display"] for g in guess]})

    return {"messages": messages, "state": _state(conn, sess)}


GREETINGS = ("السلام عليكم", "سلام عليكم", "اهلا", "أهلا", "مرحبا", "هاي", "صباح الخير",
             "مساء الخير", "hello", "hi")


def _is_greeting(norm: str) -> bool:
    return any(norm == g or norm.startswith(g + " ") for g in GREETINGS) and len(norm.split()) <= 4


def _leftovers(raw: str, matches) -> list[str]:
    """Words in the message that no drug match covered and that are not filler."""
    toks = normalize(raw).split()
    covered = set()
    for m in matches:
        covered.update(range(m.start, m.end))
    out = []
    for i, tok in enumerate(toks):
        word = tok.strip("؟،؛:.,!?\"'()[]")
        if i in covered or word.isdigit() or len(word) < 3 or word in CHAT_STOPWORDS:
            continue
        out.append(word)
    return out


def _after_add(conn, sess: Session) -> list[dict]:
    """After a drug lands in the session, check and explain."""
    if len(sess.drugs) < 2:
        d = sess.drugs[0]
        return [{
            "role": "bot", "kind": "single",
            "text": (f"{_label(d)} — فئة: {'، '.join(classes_ar(d['classes'])) or 'غير محددة'}.\n"
                     "هات الدواء التاني وأنا أقارنهم."),
            "chips": ["بنادول", "بروفين", "كلاسيد"],
        }]

    ids = [d["drug_id"] for d in sess.drugs]
    findings = check_pair(conn, ids)
    if not findings:
        return [_no_rule_message(sess.drugs)]

    cards = [_finding_payload(conn, f, ids, sess.drugs) for f in findings]
    worst = max(cards, key=lambda c: engine.SEVERITY_ORDER.get(c["severity"], 0))
    names = "، و".join(_label(d) for d in sess.drugs)
    head = (f"بين {names}: {worst['severity_ar']}."
            if len(cards) == 1 else
            f"بين {names}: {len(cards)} نتائج، أخطرها {worst['severity_ar']}.")
    return [{"role": "bot", "kind": "findings", "text": head, "cards": cards}]


def _pick_pending(conn, sess: Session, raw: str, lexicon) -> list[dict] | None:
    digits = {"1": 0, "2": 1, "3": 2, "١": 0, "٢": 1, "٣": 2}
    norm = normalize(raw)
    idx = None
    if norm in digits:
        idx = digits[norm]
    elif norm.isdigit():
        idx = int(norm) - 1
    if idx is not None and 0 <= idx < len(sess.pending):
        choice = sess.pending[idx]
        _add_drug(sess, conn, choice["drug_id"], choice.get("brand_id"))
        return [{"role": "bot", "kind": "resolved",
                 "text": "تمام، " + _label(sess.drugs[-1])}]
    found = lexicon.find(raw)
    if found:
        _add_drug(sess, conn, found[0].entry.drug_id, found[0].entry.brand_id)
        return [{"role": "bot", "kind": "resolved", "text": "تمام، " + _label(sess.drugs[-1])}]
    return None


def _suggest(lexicon, text: str, k: int = 3) -> list[dict]:
    """Closest catalogue names when nothing matched exactly, with their ids."""
    from .terminology import is_arabic, similarity

    norm = normalize(text).replace(" ", "")
    if len(norm) < 3:
        return []
    arabic = is_arabic(norm)
    latin_norm = transliterate(norm) if arabic else norm
    scored, seen = [], set()
    for entry in lexicon.pool:
        key = entry.key.replace(" ", "")
        entry_arabic = is_arabic(key)
        if arabic and entry_arabic:
            score = similarity(norm, key)
        elif arabic and not entry_arabic:
            score = similarity(latin_norm, key)
        elif not arabic and not entry_arabic:
            score = similarity(norm, key)
        else:
            continue
        if score < 0.62 or entry.drug_id in seen:
            continue
        seen.add(entry.drug_id)
        scored.append((score, entry))
    scored.sort(key=lambda s: -s[0])
    out, used = [], set()
    for _, entry in scored[:k]:
        brand = lexicon.brands.get(entry.brand_id or "", {})
        label = (brand.get("brand_name_ar") or brand.get("brand_name_en")
                 or entry.display.split(" (")[0])
        if label in used:
            continue
        used.add(label)
        out.append({"drug_id": entry.drug_id, "brand_id": entry.brand_id, "display": label})
    return out


def _state(conn, sess: Session) -> dict:
    return {
        "drugs": [{"drug_id": d["drug_id"], "label": _label(d),
                   "generic": d["generic"], "classes": d["classes"]} for d in sess.drugs],
    }


def dataset_badge(conn) -> dict:
    meta = {r["key"]: r["value"] for r in conn.execute("SELECT * FROM dataset_meta")}
    return {
        "version": meta.get("version", "sample"),
        "drugs": int(meta.get("count:drugs", 0)),
        "brands": int(meta.get("count:brands", 0)),
        "interaction_rules": int(meta.get("count:interaction_rules", 0)),
        "duplicate_rules": int(meta.get("count:duplicate_rules", 0)),
    }
