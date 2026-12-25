"""The checking engine.

Three checks run over a patient's active medication list:

* interaction  - substance/substance, substance/class and class/class rules
* allergy      - direct match, same-class match and cross-reactivity rules
* duplication  - same substance twice, or two drugs sharing a flagged class

Every finding carries a severity, a mechanism and management text, so the
pharmacist gets an explanation rather than a red flag.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from itertools import combinations

SEVERITY_ORDER = {"contraindicated": 4, "major": 3, "moderate": 2, "minor": 1}
SEVERITY_LABEL = {
    "contraindicated": "Contraindicated",
    "major": "Major",
    "moderate": "Moderate",
    "minor": "Minor",
}
KIND_LABEL = {
    "interaction": "Drug interaction",
    "allergy": "Allergy",
    "duplicate": "Duplicate therapy",
    "renal": "Renal dosing",
}


@dataclass
class Finding:
    kind: str
    severity: str
    title: str
    detail: str = ""
    mechanism: str = ""
    management: str = ""
    evidence: str = ""
    rule_id: str = ""
    drug_a: str = ""
    drug_b: str = ""
    trigger_key: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def severity_rank(self) -> int:
        return SEVERITY_ORDER.get(self.severity, 0)


def _rows(conn, sql, params=()):
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def drug_index(conn) -> dict[str, dict]:
    drugs = _rows(conn, "SELECT * FROM drugs")
    for d in drugs:
        d["classes"] = [c for c in (d["classes"] or "").split("|") if c]
    return {d["drug_id"]: d for d in drugs}


def rule_index(conn) -> dict[str, list[dict]]:
    index: dict[str, list[dict]] = {}
    for r in _rows(conn, "SELECT * FROM interaction_rules"):
        index.setdefault(r["key_a"], []).append(r)
        index.setdefault(r["key_b"], []).append(r)
    return index


def keys_for(drug: dict) -> set[str]:
    return {drug["drug_id"]} | {f"class:{c}" for c in drug["classes"]}


def active_meds(conn, patient_id: str) -> list[dict]:
    return _rows(
        conn,
        """SELECT pm.*, d.generic_name, d.name_ar, d.classes, d.high_alert, d.atc_code,
                  b.brand_name_en, b.brand_name_ar, b.strength, b.form AS brand_form
           FROM patient_medications pm
           JOIN drugs d ON d.drug_id = pm.drug_id
           LEFT JOIN brands b ON b.brand_id = pm.brand_id
           WHERE pm.patient_id = ? AND pm.status = 'active'
           ORDER BY pm.start_date""",
        (patient_id,),
    )


def patient_allergies(conn, patient_id: str) -> list[dict]:
    return _rows(conn, "SELECT * FROM allergies WHERE patient_id = ? ORDER BY recorded_on", (patient_id,))


def check_interactions(meds: list[dict], drugs: dict, rules: dict) -> list[Finding]:
    findings: list[Finding] = []
    for a, b in combinations(meds, 2):
        da, db = drugs.get(a["drug_id"]), drugs.get(b["drug_id"])
        if not da or not db or da["drug_id"] == db["drug_id"]:
            continue
        keys_a, keys_b = keys_for(da), keys_for(db)
        seen = set()
        for key in keys_a | keys_b:
            for rule in rules.get(key, []):
                ka, kb = rule["key_a"], rule["key_b"]
                if not ((ka in keys_a and kb in keys_b) or (ka in keys_b and kb in keys_a)):
                    continue
                if rule["rule_id"] in seen:
                    continue
                seen.add(rule["rule_id"])
                pair = tuple(sorted([da["drug_id"], db["drug_id"]]))
                findings.append(Finding(
                    kind="interaction",
                    severity=rule["severity"],
                    title=f"{_label(da)} + {_label(db)}",
                    detail=f"{SEVERITY_LABEL[rule['severity']]} interaction"
                           + (f", onset {rule['onset']}" if rule.get("onset") else ""),
                    mechanism=rule.get("mechanism") or "",
                    management=rule.get("management") or "",
                    evidence=rule.get("evidence") or "",
                    rule_id=rule["rule_id"],
                    drug_a=pair[0],
                    drug_b=pair[1],
                    trigger_key=f"ix:{rule['rule_id']}:{pair[0]}:{pair[1]}",
                ))
    return findings


def check_allergies(conn, patient_id: str, meds: list[dict], drugs: dict) -> list[Finding]:
    allergies = patient_allergies(conn, patient_id)
    if not allergies:
        return []
    cross = _rows(conn, "SELECT * FROM allergy_rules")
    findings: list[Finding] = []
    for med in meds:
        drug = drugs.get(med["drug_id"])
        if not drug:
            continue
        classes = set(drug["classes"])
        for allergy in allergies:
            key = (allergy.get("allergen_key") or "").strip()
            if not key:
                continue
            if allergy["kind"] == "drug" and key == drug["drug_id"]:
                findings.append(Finding(
                    kind="allergy", severity="contraindicated",
                    title=f"{_label(drug)} — recorded allergy",
                    detail=f"Patient has a recorded allergy to {allergy['allergen']}"
                           + (f": {allergy['reaction']}" if allergy.get("reaction") else ""),
                    mechanism="The patient has already reacted to this substance.",
                    management=f"Do not give {drug['generic_name']}. Choose an alternative class and document the substitution.",
                    evidence=f"Allergy recorded {allergy.get('recorded_on') or 'date unknown'}.",
                    rule_id="allergy_direct", drug_a=drug["drug_id"],
                    trigger_key=f"al:{allergy['allergy_id']}:{drug['drug_id']}",
                ))
            elif allergy["kind"] == "class" and key in classes:
                findings.append(Finding(
                    kind="allergy", severity="contraindicated",
                    title=f"{_label(drug)} — same class as recorded allergy",
                    detail=f"Recorded allergy to the {key} class"
                           + (f": {allergy['reaction']}" if allergy.get("reaction") else ""),
                    mechanism=f"{drug['generic_name']} belongs to the {key} class the patient reacted to.",
                    management=f"Avoid the whole {key} class and pick a structurally unrelated alternative.",
                    evidence=f"Allergy recorded {allergy.get('recorded_on') or 'date unknown'}.",
                    rule_id="allergy_class", drug_a=drug["drug_id"],
                    trigger_key=f"al:{allergy['allergy_id']}:{drug['drug_id']}",
                ))
            for rule in cross:
                if rule["allergen_class"] != key:
                    continue
                if rule["drug_class"] not in classes:
                    continue
                findings.append(Finding(
                    kind="allergy", severity=rule["severity"],
                    title=f"{_label(drug)} — cross-reactivity with {key} allergy",
                    detail=rule.get("label") or f"Possible cross-reactivity with {key}",
                    mechanism=f"Structural similarity between {drug['generic_name']} ({rule['drug_class']}) "
                              f"and the {key} the patient reacted to.",
                    management=rule.get("note") or "Review the reaction history before giving this drug.",
                    evidence=f"Allergy recorded {allergy.get('recorded_on') or 'date unknown'}; cross-reactivity rule {key} to {rule['drug_class']}.",
                    rule_id=f"xreact:{rule['allergen_class']}:{rule['drug_class']}",
                    drug_a=drug["drug_id"],
                    trigger_key=f"al:{allergy['allergy_id']}:{drug['drug_id']}:{rule['drug_class']}",
                ))
    return findings


def check_duplicates(conn, meds: list[dict], drugs: dict) -> list[Finding]:
    dup_rules = {r["class"]: r for r in _rows(conn, "SELECT * FROM duplicate_rules")}
    findings: list[Finding] = []
    for a, b in combinations(meds, 2):
        da, db = drugs.get(a["drug_id"]), drugs.get(b["drug_id"])
        if not da or not db:
            continue
        pair = tuple(sorted([da["drug_id"], db["drug_id"]]))
        if da["drug_id"] == db["drug_id"]:
            findings.append(Finding(
                kind="duplicate", severity="major",
                title=f"{_label(da)} recorded twice",
                detail=f"Two active entries of the same substance ({da['generic_name']}).",
                mechanism="The same active substance is prescribed twice, so the patient receives a double dose.",
                management="Confirm which entry is correct, stop the duplicate and reconcile the dose.",
                rule_id="dup_same_drug", drug_a=pair[0], drug_b=pair[1],
                trigger_key=f"dup:same:{pair[0]}",
            ))
            continue
        shared = set(da["classes"]) & set(db["classes"])
        for cls in sorted(shared):
            rule = dup_rules.get(cls)
            if not rule:
                continue
            findings.append(Finding(
                kind="duplicate", severity=rule["severity"],
                title=f"{_label(da)} + {_label(db)} — two {cls} drugs",
                detail=rule.get("message") or f"Two drugs from the {cls} class.",
                mechanism=f"Both drugs act through the {cls} mechanism, so the effects add up instead of complementing each other.",
                management=rule.get("management") or f"Keep one {cls} agent.",
                rule_id=rule["rule_id"], drug_a=pair[0], drug_b=pair[1],
                trigger_key=f"dup:{rule['rule_id']}:{pair[0]}:{pair[1]}",
            ))
    return findings


RENAL_RULES = [
    # (drug_id, max_egfr, severity, mechanism, management) - a small explicit
    # sample of renal rules, kept in code because they depend on patient eGFR
    # rather than a drug pair.
    ("metformin", 30, "contraindicated",
     "Metformin is cleared by the kidney; when eGFR falls below 30 it accumulates and lactic acidosis can follow.",
     "Stop metformin. Review alternative glucose control and recheck renal function."),
    ("spironolactone", 30, "major",
     "Below an eGFR of 30 the potassium-retaining effect of spironolactone causes hyperkalaemia.",
     "Avoid spironolactone at this eGFR; check potassium if it has already been started."),
    ("digoxin", 30, "major",
     "Digoxin is renally cleared, so levels rise as renal function falls.",
     "Reduce the digoxin dose and check the level and potassium."),
]


def check_renal(patient: dict | None, meds: list[dict], drugs: dict) -> list[Finding]:
    if not patient or patient.get("egfr") is None:
        return []
    egfr = float(patient["egfr"])
    findings = []
    for med in meds:
        for drug_id, limit, severity, mechanism, management in RENAL_RULES:
            if med["drug_id"] != drug_id or egfr >= limit:
                continue
            findings.append(Finding(
                kind="renal", severity=severity,
                title=f"{_label(drugs[drug_id])} — eGFR {egfr:.0f} mL/min",
                detail=f"Renal function below the threshold for {drugs[drug_id]['generic_name']} (eGFR under {limit}).",
                mechanism=mechanism, management=management,
                evidence="Renal dosing rule applied to the recorded eGFR.",
                rule_id=f"renal:{drug_id}", drug_a=drug_id,
                trigger_key=f"renal:{drug_id}:{int(egfr)}",
            ))
    return findings


def _label(drug: dict) -> str:
    return drug.get("generic_name") or drug.get("drug_id", "")


def dedupe(findings: list[Finding]) -> list[Finding]:
    seen, out = set(), []
    for f in findings:
        if f.trigger_key in seen:
            continue
        seen.add(f.trigger_key)
        out.append(f)
    out.sort(key=lambda f: (-f.severity_rank, f.kind, f.title))
    return out


def check_patient(conn, patient_id: str, extra_drug_ids: list[str] | None = None) -> list[Finding]:
    """Full check for a patient, optionally screening candidate drugs too."""
    patient = conn.execute("SELECT * FROM patients WHERE patient_id = ?", (patient_id,)).fetchone()
    patient = dict(patient) if patient else None
    drugs = drug_index(conn)
    rules = rule_index(conn)
    meds = active_meds(conn, patient_id)
    candidates = [d for d in (extra_drug_ids or []) if d in drugs]
    for cid in candidates:
        meds = meds + [{
            "med_id": f"candidate:{cid}", "patient_id": patient_id, "drug_id": cid,
            "brand_id": None, "dose": "", "route": "", "frequency": "",
            "start_date": "", "prescriber": "", "status": "candidate", "source": "candidate",
        }]
    findings = []
    findings += check_interactions(meds, drugs, rules)
    findings += check_allergies(conn, patient_id, meds, drugs)
    findings += check_duplicates(conn, meds, drugs)
    if not candidates:
        findings += check_renal(patient, meds, drugs)
    return dedupe(findings)


def summarise(findings: list[Finding]) -> dict:
    counts = {s: 0 for s in SEVERITY_ORDER}
    by_kind: dict[str, int] = {}
    for f in findings:
        counts[f.severity] = counts.get(f.severity, 0) + 1
        by_kind[f.kind] = by_kind.get(f.kind, 0) + 1
    counts["total"] = len(findings)
    return {"by_severity": counts, "by_kind": by_kind, "total": len(findings)}
