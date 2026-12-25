"""Demo data: eight patients with real polypharmacy patterns.

The clinical content is a sample, not a validated reference. It exists so the
app opens with something to click. Patients, allergies and prescriptions are
deliberately built to exercise every check: interaction, allergy, duplicate
therapy and renal dosing.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

from . import alerts, extract

TODAY = date.today()


def _iso(days_ago: int) -> str:
    return (TODAY - timedelta(days=days_ago)).isoformat()


PATIENTS = [
    {
        "patient_id": "p-1001", "full_name": "Fatma Abdel Rahman", "name_ar": "فاطمة عبد الرحمن",
        "sex": "F", "dob": "1958-03-14", "age": 68, "weight_kg": 62, "egfr": 62,
        "phone": "0100 111 2233",
        "conditions": "Atrial fibrillation, hypertension, osteoarthritis",
        "notes": "On long-term anticoagulation. Walks with a stick; lives with her daughter.",
        "allergies": [
            {"allergen": "Penicillin", "kind": "class", "allergen_key": "Penicillin",
             "reaction": "Widespread rash and itching", "severity": "moderate", "recorded_on": "2019-06-02"},
        ],
        "meds": [
            ("marevan5", "5 mg", "oral", "once daily", 420, "Dr Hala Mounir (cardiology)"),
            ("cataflam", "50 mg", "oral", "as needed", 30, "Dr Hala Mounir (cardiology)"),
            ("cataflam", "50 mg", "oral", "as needed", 6, "Pharmacy refill, not reconciled"),
            ("concor5", "5 mg", "oral", "once daily", 400, "Dr Hala Mounir (cardiology)"),
            ("norvasc", "5 mg", "oral", "once daily", 400, "Dr Hala Mounir (cardiology)"),
            ("lasix", "40 mg", "oral", "once daily", 300, "Dr Hala Mounir (cardiology)"),
        ],
        "prescription": {
            "text": "ماريفان 5 مجم قرص مرة يوميا\nكاتافلام 50 مجم قرص عند اللزوم\n"
                    "كونكور 5 مجم قرص مرة يوميا\nنورفاسك 5 مجم قرص مرة يوميا\n"
                    "لازيكس 40 مجم قرص مرة يوميا",
            "prescriber": "Dr Hala Mounir (cardiology)", "on": _iso(400), "status": "imported",
        },
    },
    {
        "patient_id": "p-1002", "full_name": "Mahmoud El-Sayed", "name_ar": "محمود السيد",
        "sex": "M", "dob": "1952-11-02", "age": 74, "weight_kg": 78, "egfr": 28,
        "phone": "0111 445 8899",
        "conditions": "Heart failure with reduced ejection fraction, CKD stage 4, type 2 diabetes",
        "notes": "Frequent admissions for fluid overload. eGFR has fallen from 41 to 28 in a year.",
        "allergies": [],
        "meds": [
            ("lasix", "40 mg", "oral", "twice daily", 500, "Dr Sherif Adel (nephrology)"),
            ("aldactone", "25 mg", "oral", "once daily", 480, "Dr Sherif Adel (nephrology)"),
            ("renitec", "20 mg", "oral", "once daily", 460, "Dr Sherif Adel (nephrology)"),
            ("glucophage", "850 mg", "oral", "twice daily", 900, "Dr Sherif Adel (nephrology)"),
            ("cordarone", "200 mg", "oral", "once daily", 240, "Dr Sherif Adel (nephrology)"),
            ("lanoxin", "0.25 mg", "oral", "once daily", 240, "Dr Sherif Adel (nephrology)"),
            ("panadol", "500 mg", "oral", "as needed", 120, "Dr Sherif Adel (nephrology)"),
        ],
        "prescription": None,
    },
    {
        "patient_id": "p-1003", "full_name": "Yasmine Hassan", "name_ar": "ياسمين حسن",
        "sex": "F", "dob": "1992-07-21", "age": 34, "weight_kg": 58, "egfr": 95,
        "phone": "0122 778 4411",
        "conditions": "Migraine, recurrent depression, contraception",
        "notes": "Works night shifts as a nurse. Reports frequent headaches.",
        "allergies": [
            {"allergen": "Sulfonamide antibiotics", "kind": "class", "allergen_key": "Sulfonamide",
             "reaction": "Urticaria", "severity": "moderate", "recorded_on": "2021-09-18"},
        ],
        "meds": [
            ("zoloft", "50 mg", "oral", "once daily", 200, "Dr Nabil Fahmy (psychiatry)"),
            ("tryptizol", "25 mg", "oral", "at night", 150, "Dr Nabil Fahmy (psychiatry)"),
            ("ovral", "1 tablet", "oral", "once daily", 700, "Dr Nabil Fahmy (psychiatry)"),
            ("brufen", "400 mg", "oral", "as needed", 60, "Dr Nabil Fahmy (psychiatry)"),
        ],
        "prescription": {
            "text": "سيبتريم فورت قرص كل 12 ساعة لمدة 5 أيام\nبارامول 500 مجم قرص عند اللزوم",
            "prescriber": "Dr Mona Kamel (family medicine)", "on": _iso(3), "status": "received",
        },
    },
    {
        "patient_id": "p-1004", "full_name": "Ahmed Kamal", "name_ar": "أحمد كمال",
        "sex": "M", "dob": "1968-01-09", "age": 58, "weight_kg": 92, "egfr": 80,
        "phone": "0106 332 7712",
        "conditions": "Type 2 diabetes, dyslipidaemia, gout",
        "notes": "HbA1c 8.4% last visit. Attends the clinic with his wife.",
        "allergies": [
            {"allergen": "Clarithromycin", "kind": "drug", "allergen_key": "clarithromycin",
             "reaction": "Facial swelling (angioedema)", "severity": "severe", "recorded_on": "2022-02-11"},
        ],
        "meds": [
            ("glucophage", "1000 mg", "oral", "twice daily", 600, "Dr Tarek Sobhy (internal medicine)"),
            ("amaryl", "2 mg", "oral", "once daily", 600, "Dr Tarek Sobhy (internal medicine)"),
            ("zocor", "20 mg", "oral", "at night", 540, "Dr Tarek Sobhy (internal medicine)"),
            ("zyloric", "300 mg", "oral", "once daily", 500, "Dr Tarek Sobhy (internal medicine)"),
        ],
        "prescription": {
            "text": "كلاسيد 500 مجم قرص كل 12 ساعة لمدة 7 أيام\ndيفلوكان 150 مجم كبسولة مرة يوميا",
            "prescriber": "Dr Tarek Sobhy (internal medicine)", "on": _iso(1), "status": "received",
        },
    },
    {
        "patient_id": "p-1005", "full_name": "Souad Ibrahim", "name_ar": "سعاد إبراهيم",
        "sex": "F", "dob": "1981-05-30", "age": 45, "weight_kg": 70, "egfr": 90,
        "phone": "0109 220 5566",
        "conditions": "Hypothyroidism, vitamin D deficiency",
        "notes": "TSH checked every 6 months. Takes supplements with breakfast.",
        "allergies": [],
        "meds": [
            ("euthyrox", "50 mcg", "oral", "once daily", 800, "Dr Amal Zaki (endocrinology)"),
            ("calcium_sandoz", "500 mg", "oral", "once daily", 200, "Dr Amal Zaki (endocrinology)"),
            ("ferrofol", "1 tablet", "oral", "once daily", 180, "Dr Amal Zaki (endocrinology)"),
        ],
        "prescription": None,
    },
    {
        "patient_id": "p-1006", "full_name": "Youssef Adel", "name_ar": "يوسف عادل",
        "sex": "M", "dob": "1997-09-12", "age": 29, "weight_kg": 80, "egfr": 105,
        "phone": "0115 664 3300",
        "conditions": "Acute mechanical low back pain",
        "notes": "No chronic medication before this episode. Lifts weights at the gym.",
        "allergies": [],
        "meds": [
            ("panadol", "500 mg", "oral", "as needed", 2, "Dr Rania Fouad (orthopaedics)"),
        ],
        "prescription": {
            "text": "Tramal 50 mg capsule every 8 hours for 5 days\nCataflam 50 mg tab twice daily\n"
                    "Sirdalud 4 mg tab twice daily",
            "prescriber": "Dr Rania Fouad (orthopaedics)", "on": _iso(0), "status": "received",
        },
    },
    {
        "patient_id": "p-1007", "full_name": "Mona Fathy", "name_ar": "منى فتحي",
        "sex": "F", "dob": "1964-12-05", "age": 62, "weight_kg": 74, "egfr": 70,
        "phone": "0128 991 7744",
        "conditions": "Post-PCI on dual antiplatelet therapy, depression, gastritis",
        "notes": "Stent to the LAD four months ago. Reports heartburn most days.",
        "allergies": [],
        "meds": [
            ("plavix", "75 mg", "oral", "once daily", 120, "Dr Hany Rashad (cardiology)"),
            ("aspirin_protect", "100 mg", "oral", "once daily", 120, "Dr Hany Rashad (cardiology)"),
            ("losec", "20 mg", "oral", "once daily", 90, "Dr Hany Rashad (cardiology)"),
            ("controloc", "40 mg", "oral", "once daily", 45, "Dr Soha Kamel (gastroenterology)"),
            ("prozac", "20 mg", "oral", "once daily", 240, "Dr Nabil Fahmy (psychiatry)"),
        ],
        "prescription": None,
    },
    {
        "patient_id": "p-1008", "full_name": "Hassan Abdallah", "name_ar": "حسن عبد الله",
        "sex": "M", "dob": "1956-04-18", "age": 70, "weight_kg": 85, "egfr": 55,
        "phone": "0100 447 2211",
        "conditions": "Bipolar disorder on lithium, hypertension, chronic knee pain",
        "notes": "Lithium level last checked two months ago. Drinks little water in summer.",
        "allergies": [
            {"allergen": "Diclofenac", "kind": "drug", "allergen_key": "diclofenac",
             "reaction": "Facial swelling and wheeze after one tablet", "severity": "major",
             "recorded_on": "2021-11-08"},
        ],
        "meds": [
            ("lithium_carbonate_300", "300 mg", "oral", "twice daily", 900, "Dr Nabil Fahmy (psychiatry)"),
            ("cataflam", "50 mg", "oral", "as needed", 90, "Dr Rania Fouad (orthopaedics)"),
            ("esidrex", "25 mg", "oral", "once daily", 400, "Dr Hala Mounir (cardiology)"),
            ("concor5", "5 mg", "oral", "once daily", 380, "Dr Hala Mounir (cardiology)"),
        ],
        "prescription": {
            "text": "ليثيوم كربونات 300 مجم قرص مرتين يوميا\nكاتافلام 50 مجم قرص عند اللزوم\n"
                    "إسيدريكس 25 مجم قرص مرة يوميا\nنيوروتون امبول مرة يوميا",
            "prescriber": "Dr Nabil Fahmy (psychiatry)", "on": _iso(90), "status": "imported",
        },
    },
]


def build_lexicon(conn: sqlite3.Connection) -> extract.DrugLexicon:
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
    return extract.DrugLexicon(brands, drugs)


def _brand(conn, brand_id: str) -> dict:
    row = conn.execute("SELECT * FROM brands WHERE brand_id = ?", (brand_id,)).fetchone()
    if not row:
        raise KeyError(f"unknown brand in seed data: {brand_id}")
    return dict(row)


def add_med(conn, patient_id, brand_id, dose, route, frequency, start_date, prescriber,
            source="manual", prescription_id=None, status="active", notes=None) -> str:
    brand = _brand(conn, brand_id)
    med_id = f"med-{patient_id}-{brand_id}-{abs(hash((patient_id, brand_id, start_date))) % 100000}"
    conn.execute(
        """INSERT OR REPLACE INTO patient_medications (med_id, patient_id, drug_id, brand_id, dose,
               route, frequency, start_date, prescriber, status, source, prescription_id, notes)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (med_id, patient_id, brand["drug_id"], brand_id, dose, route, frequency, start_date,
         prescriber, status, source, prescription_id, notes),
    )
    return med_id


def save_prescription(conn, patient_id, text, prescriber, on, status) -> tuple[str, dict]:
    """Store a prescription and its extracted items. Returns (id, extraction result)."""
    lexicon = build_lexicon(conn)
    result = extract.extract(text, lexicon)
    pid = f"rx-{patient_id}-{abs(hash((patient_id, text))) % 100000}"
    conn.execute(
        """INSERT OR REPLACE INTO prescriptions (prescription_id, patient_id, prescribed_on,
               prescriber, source_text, status, created_at) VALUES (?,?,?,?,?,?,?)""",
        (pid, patient_id, on, prescriber, text, status, datetime.now().isoformat(timespec="seconds")),
    )
    conn.execute("DELETE FROM prescription_items WHERE prescription_id = ?", (pid,))
    for i, item in enumerate(result["items"], start=1):
        conn.execute(
            """INSERT INTO prescription_items (item_id, prescription_id, line_no, raw_text, drug_id,
                   brand_id, dose, unit, form, frequency, route, duration, confidence, match_method,
                   needs_review, review_note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (f"{pid}-i{i}", pid, item.line_no, item.raw_text, item.drug_id, item.brand_id,
             item.dose, item.unit, item.form, item.frequency, item.route, item.duration,
             item.confidence, item.match_method, item.needs_review, item.review_note),
        )
    conn.commit()
    return pid, result


def import_prescription(conn, prescription_id: str, actor: str = "Pharmacist",
                        item_ids: list[str] | None = None) -> dict:
    """Turn extracted items into active medications and re-run the checks."""
    rx = conn.execute("SELECT * FROM prescriptions WHERE prescription_id = ?", (prescription_id,)).fetchone()
    if not rx:
        raise KeyError("prescription not found")
    items = [dict(r) for r in conn.execute(
        "SELECT * FROM prescription_items WHERE prescription_id = ? ORDER BY line_no", (prescription_id,))]
    added = skipped = 0
    for item in items:
        if item_ids is not None and item["item_id"] not in item_ids:
            skipped += 1
            continue
        if not item["drug_id"]:
            skipped += 1
            continue
        add_med(conn, rx["patient_id"], item["brand_id"], item["dose"], item["route"] or "oral",
                item["frequency"], rx["prescribed_on"], rx["prescriber"],
                source="prescription", prescription_id=prescription_id)
        added += 1
    conn.execute("UPDATE prescriptions SET status = 'imported' WHERE prescription_id = ?",
                 (prescription_id,))
    conn.commit()
    stats = alerts.sync_patient(conn, rx["patient_id"], actor)
    alerts.audit(conn, actor, "prescription.import", prescription_id,
                 f"{added} medications added, {skipped} skipped")
    return {"added": added, "skipped": skipped, "patient_id": rx["patient_id"], "alerts": stats}


def seed_demo(conn: sqlite3.Connection) -> bool:
    if conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0]:
        return False
    for p in PATIENTS:
        conn.execute(
            """INSERT INTO patients (patient_id, full_name, name_ar, sex, dob, age, weight_kg,
                   egfr, phone, conditions, notes, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (p["patient_id"], p["full_name"], p["name_ar"], p["sex"], p["dob"], p["age"],
             p["weight_kg"], p["egfr"], p["phone"], p["conditions"], p["notes"],
             datetime.now().isoformat(timespec="seconds")),
        )
        for i, a in enumerate(p["allergies"], start=1):
            conn.execute(
                """INSERT INTO allergies (allergy_id, patient_id, allergen, allergen_key, kind,
                       reaction, severity, recorded_on) VALUES (?,?,?,?,?,?,?,?)""",
                (f"alg-{p['patient_id']}-{i}", p["patient_id"], a["allergen"], a["allergen_key"],
                 a["kind"], a["reaction"], a["severity"], a["recorded_on"]),
            )
        for brand_id, dose, route, freq, days_ago, prescriber in p["meds"]:
            add_med(conn, p["patient_id"], brand_id, dose, route, freq, _iso(days_ago), prescriber)
        if p["prescription"]:
            save_prescription(conn, p["patient_id"], p["prescription"]["text"],
                              p["prescription"]["prescriber"], p["prescription"]["on"],
                              p["prescription"]["status"])
    conn.commit()
    alerts.sync_all(conn, actor="seed")
    return True
