"""Persist engine findings as alerts the pharmacist can review and acknowledge.

Alerts are keyed by a stable ``trigger_key`` derived from the rule and the drug
pair, so re-running a check does not duplicate them and an acknowledged alert
stays acknowledged. A finding that disappears is marked resolved; if the same
combination comes back, the alert reopens.
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone

from . import engine

ACTOR_DEFAULT = "Pharmacist"


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _alert_id(trigger_key: str) -> str:
    return "alr-" + hashlib.sha1(trigger_key.encode("utf-8")).hexdigest()[:10]


def sync_patient(conn: sqlite3.Connection, patient_id: str, actor: str = "checker") -> dict:
    findings = engine.check_patient(conn, patient_id)
    existing = {
        r["trigger_key"]: dict(r)
        for r in conn.execute("SELECT * FROM alerts WHERE patient_id = ?", (patient_id,))
    }
    live = {f.trigger_key for f in findings}
    opened = reopened = updated = resolved = 0
    for f in findings:
        row = existing.get(f.trigger_key)
        if row is None:
            conn.execute(
                """INSERT INTO alerts (alert_id, patient_id, kind, severity, title, detail, mechanism,
                       management, evidence, trigger_key, rule_id, drug_a, drug_b, status, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'open',?)""",
                (_alert_id(f.trigger_key), patient_id, f.kind, f.severity, f.title, f.detail,
                 f.mechanism, f.management, f.evidence, f.trigger_key, f.rule_id, f.drug_a,
                 f.drug_b, _now()),
            )
            opened += 1
        elif row["status"] == "resolved":
            conn.execute(
                "UPDATE alerts SET status='open', resolved_at=NULL, severity=?, title=?, detail=?,"
                " mechanism=?, management=?, evidence=? WHERE alert_id=?",
                (f.severity, f.title, f.detail, f.mechanism, f.management, f.evidence, row["alert_id"]),
            )
            reopened += 1
        else:
            conn.execute(
                "UPDATE alerts SET severity=?, title=?, detail=?, mechanism=?, management=?,"
                " evidence=? WHERE alert_id=?",
                (f.severity, f.title, f.detail, f.mechanism, f.management, f.evidence, row["alert_id"]),
            )
            updated += 1
    for key, row in existing.items():
        if key not in live and row["status"] in ("open", "acknowledged"):
            conn.execute("UPDATE alerts SET status='resolved', resolved_at=? WHERE alert_id=?",
                         (_now(), row["alert_id"]))
            resolved += 1
    conn.commit()
    return {"open_new": opened, "reopened": reopened, "updated": updated, "resolved": resolved,
            "findings": len(findings)}


def sync_all(conn: sqlite3.Connection, actor: str = "checker") -> dict:
    totals = {"patients": 0, "open_new": 0, "reopened": 0, "updated": 0, "resolved": 0, "findings": 0}
    for row in conn.execute("SELECT patient_id FROM patients").fetchall():
        stats = sync_patient(conn, row["patient_id"], actor)
        totals["patients"] += 1
        for k in ("open_new", "reopened", "updated", "resolved", "findings"):
            totals[k] += stats[k]
    return totals


def list_alerts(conn, patient_id=None, status="open", severity=None, kind=None, limit=200) -> list[dict]:
    sql = "SELECT a.*, p.full_name FROM alerts a JOIN patients p ON p.patient_id = a.patient_id WHERE 1=1"
    params: list = []
    if patient_id:
        sql += " AND a.patient_id = ?"
        params.append(patient_id)
    if status and status != "all":
        sql += " AND a.status = ?"
        params.append(status)
    if severity and severity != "all":
        sql += " AND a.severity = ?"
        params.append(severity)
    if kind and kind != "all":
        sql += " AND a.kind = ?"
        params.append(kind)
    sql += """ ORDER BY CASE a.severity WHEN 'contraindicated' THEN 0 WHEN 'major' THEN 1
               WHEN 'moderate' THEN 2 ELSE 3 END, a.created_at DESC LIMIT ?"""
    params.append(limit)
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def acknowledge(conn, alert_id: str, actor: str, note: str = "") -> bool:
    row = conn.execute("SELECT * FROM alerts WHERE alert_id = ?", (alert_id,)).fetchone()
    if not row:
        return False
    conn.execute(
        "UPDATE alerts SET status='acknowledged', acknowledged_by=?, acknowledged_at=?, note=? WHERE alert_id=?",
        (actor or ACTOR_DEFAULT, _now(), note, alert_id),
    )
    conn.execute(
        "INSERT INTO audit_log (ts, actor, action, target, detail) VALUES (?,?,?,?,?)",
        (_now(), actor or ACTOR_DEFAULT, "alert.acknowledge", alert_id, note or ""),
    )
    conn.commit()
    return True


def reopen(conn, alert_id: str, actor: str, note: str = "") -> bool:
    row = conn.execute("SELECT * FROM alerts WHERE alert_id = ?", (alert_id,)).fetchone()
    if not row:
        return False
    conn.execute(
        "UPDATE alerts SET status='open', acknowledged_by=NULL, acknowledged_at=NULL, note=? WHERE alert_id=?",
        (note, alert_id),
    )
    conn.execute(
        "INSERT INTO audit_log (ts, actor, action, target, detail) VALUES (?,?,?,?,?)",
        (_now(), actor or ACTOR_DEFAULT, "alert.reopen", alert_id, note or ""),
    )
    conn.commit()
    return True


def counts(conn) -> dict:
    rows = conn.execute(
        "SELECT severity, status, COUNT(*) n FROM alerts GROUP BY severity, status"
    ).fetchall()
    out = {"open": 0, "acknowledged": 0, "resolved": 0,
           "open_contraindicated": 0, "open_major": 0, "open_moderate": 0, "open_minor": 0}
    for r in rows:
        out[r["status"]] = out.get(r["status"], 0) + r["n"]
        if r["status"] == "open":
            out[f"open_{r['severity']}"] = out.get(f"open_{r['severity']}", 0) + r["n"]
    return out


def audit(conn, actor: str, action: str, target: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO audit_log (ts, actor, action, target, detail) VALUES (?,?,?,?,?)",
        (_now(), actor, action, target, detail),
    )
    conn.commit()
