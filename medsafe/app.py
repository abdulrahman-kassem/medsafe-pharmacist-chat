"""FastAPI application: pharmacist dashboard, patient view, prescriptions."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import alerts as alerts_mod
from . import chat as chat_mod
from . import db, engine, extract, seed
from .dataset import SAMPLE_VERSION

BASE = Path(__file__).resolve().parent
app = FastAPI(title="MedSafe", version="0.1.0")
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE / "templates"))
templates.env.filters["sev_label"] = lambda s: engine.SEVERITY_LABEL.get(s, s.title())
templates.env.filters["kind_label"] = lambda k: engine.KIND_LABEL.get(k, k.title())
templates.env.filters["dash"] = lambda v: "—" if v in (None, "") else v

SEVERITY_CSS = {"contraindicated": "sev-contra", "major": "sev-major",
                "moderate": "sev-mod", "minor": "sev-minor"}


def get_conn() -> sqlite3.Connection:
    if not Path(db.db_path()).exists():
        db.bootstrap()
    conn = db.connect()
    db.init_schema(conn)
    return conn


def ensure_seeded() -> None:
    conn = get_conn()
    if not conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0]:
        seed.seed_demo(conn)
    conn.close()


@app.on_event("startup")
def startup() -> None:
    ensure_seeded()


def dataset_info(conn) -> dict:
    meta = {r["key"]: r["value"] for r in conn.execute("SELECT * FROM dataset_meta")}
    files = []
    for r in conn.execute("SELECT key, value FROM dataset_meta WHERE key LIKE 'file:%' ORDER BY key"):
        rows, sha = (r["value"].split(", ") + [""])[:2]
        files.append({"name": r["key"].split(":", 1)[1], "rows": rows, "sha256": sha})
    counts = {k.split(":", 1)[1]: int(v) for k, v in meta.items() if k.startswith("count:")}
    return {"version": meta.get("version", SAMPLE_VERSION), "files": files, "counts": counts}


def patient_rows(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        """SELECT p.*,
                  (SELECT COUNT(*) FROM patient_medications m
                    WHERE m.patient_id = p.patient_id AND m.status = 'active') AS med_count,
                  (SELECT COUNT(*) FROM allergies g WHERE g.patient_id = p.patient_id) AS allergy_count,
                  (SELECT COUNT(*) FROM alerts a
                    WHERE a.patient_id = p.patient_id AND a.status = 'open') AS open_alerts,
                  (SELECT COUNT(*) FROM alerts a
                    WHERE a.patient_id = p.patient_id AND a.status = 'open'
                      AND a.severity IN ('contraindicated','major')) AS serious_alerts,
                  (SELECT MAX(a.severity) FROM alerts a
                    WHERE a.patient_id = p.patient_id AND a.status = 'open') AS worst
           FROM patients p ORDER BY serious_alerts DESC, open_alerts DESC, p.full_name"""
    ).fetchall()]


def dashboard_stats(conn) -> dict:
    c = alerts_mod.counts(conn)
    row = conn.execute(
        """SELECT COUNT(*) patients,
                  (SELECT COUNT(*) FROM patient_medications WHERE status='active') active_meds,
                  (SELECT COUNT(*) FROM prescriptions) prescriptions,
                  (SELECT COUNT(*) FROM allergies) allergies
           FROM patients"""
    ).fetchone()
    kinds = {r["kind"]: r["n"] for r in conn.execute(
        "SELECT kind, COUNT(*) n FROM alerts WHERE status='open' GROUP BY kind")}
    acked = conn.execute(
        "SELECT COUNT(*) n FROM alerts WHERE status='acknowledged'").fetchone()["n"]
    return {
        "patients": row["patients"], "active_meds": row["active_meds"],
        "prescriptions": row["prescriptions"], "allergies": row["allergies"],
        "open": c["open"], "contraindicated": c["open_contraindicated"],
        "major": c["open_major"], "moderate": c["open_moderate"], "minor": c["open_minor"],
        "acknowledged": acked, "resolved": c["resolved"],
        "by_kind": kinds,
    }


def patient_context(conn, patient_id: str, screen: str | None = None) -> dict:
    p = conn.execute("SELECT * FROM patients WHERE patient_id = ?", (patient_id,)).fetchone()
    if not p:
        raise HTTPException(status_code=404, detail="patient not found")
    patient = dict(p)
    meds = engine.active_meds(conn, patient_id)
    for m in meds:
        m["classes_list"] = [c for c in (m["classes"] or "").split("|") if c]
    findings = engine.check_patient(conn, patient_id)
    stored = alerts_mod.list_alerts(conn, patient_id=patient_id, status="all", limit=500)
    stored_by_key = {a["trigger_key"]: a for a in stored}
    for f in findings:
        f.extra["alert"] = stored_by_key.get(f.trigger_key)
    prescriptions = [dict(r) for r in conn.execute(
        """SELECT p.*, (SELECT COUNT(*) FROM prescription_items i
                          WHERE i.prescription_id = p.prescription_id) item_count
           FROM prescriptions p WHERE p.patient_id = ? ORDER BY p.prescribed_on DESC""",
        (patient_id,))]
    candidate = None
    candidate_findings: list[dict] = []
    if screen:
        drug = conn.execute("SELECT * FROM drugs WHERE drug_id = ?", (screen,)).fetchone()
        if drug:
            candidate = dict(drug)
            candidate["classes"] = [c for c in (candidate["classes"] or "").split("|") if c]
            candidate_findings = engine.check_patient(conn, patient_id, extra_drug_ids=[screen])
    return {
        "patient": patient,
        "meds": meds,
        "allergies": engine.patient_allergies(conn, patient_id),
        "findings": findings,
        "summary": engine.summarise(findings),
        "prescriptions": prescriptions,
        "candidate": candidate,
        "candidate_findings": candidate_findings,
        "acknowledged": [a for a in stored if a["status"] == "acknowledged"],
        "all_drugs": [dict(r) for r in conn.execute(
            "SELECT drug_id, generic_name, name_ar FROM drugs ORDER BY generic_name")],
        "brands": [dict(r) for r in conn.execute(
            "SELECT brand_id, brand_name_en, brand_name_ar, strength FROM brands ORDER BY brand_name_en")],
    }


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url=url, status_code=303)


def with_flash(path: str, message: str) -> str:
    return f"{path}{'&' if '?' in path else '?'}flash={quote(message)}"


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    conn = get_conn()
    stats = dashboard_stats(conn)
    rows = patient_rows(conn)
    recent = alerts_mod.list_alerts(conn, status="open", limit=8)
    info = dataset_info(conn)
    conn.close()
    return templates.TemplateResponse(request, "dashboard.html", {
        "stats": stats, "patients": rows, "recent": recent, "dataset": info,
        "sev_css": SEVERITY_CSS, "active": "dashboard",
    })


@app.get("/patients", response_class=HTMLResponse)
def patients_page(request: Request):
    conn = get_conn()
    rows = patient_rows(conn)
    info = dataset_info(conn)
    conn.close()
    return templates.TemplateResponse(request, "patients.html", {
        "patients": rows, "dataset": info, "sev_css": SEVERITY_CSS, "active": "patients",
    })


@app.get("/patients/{patient_id}", response_class=HTMLResponse)
def patient_page(request: Request, patient_id: str, screen: str | None = None,
                 flash: str | None = None):
    conn = get_conn()
    ctx = patient_context(conn, patient_id, screen)
    info = dataset_info(conn)
    conn.close()
    return templates.TemplateResponse(request, "patient.html", {
        **ctx, "dataset": info, "sev_css": SEVERITY_CSS, "active": "patients", "flash": flash,
    })


@app.post("/patients/{patient_id}/medications")
def add_medication(patient_id: str, name: str = Form(...), dose: str = Form(""),
                   frequency: str = Form(""), route: str = Form("oral"),
                   prescriber: str = Form(""), start_date: str = Form("")):
    conn = get_conn()
    lexicon = seed.build_lexicon(conn)
    matches = lexicon.find(name)
    if not matches:
        conn.close()
        return redirect(with_flash(f"/patients/{patient_id}",
                                   f"No known drug matched '{name}'. Nothing was added."))
    m = matches[0]
    seed.add_med(conn, patient_id, m.entry.brand_id, dose or "not stated", route or "oral",
                 frequency or "not stated", start_date or seed._iso(0),
                 prescriber or "not stated", source="manual")
    conn.commit()
    stats = alerts_mod.sync_patient(conn, patient_id, "Pharmacist")
    alerts_mod.audit(conn, "Pharmacist", "medication.add", patient_id,
                     f"{m.entry.display} {dose} {frequency}")
    conn.close()
    note = f"{m.entry.display} added. {stats['open_new']} new alert(s)."
    return redirect(with_flash(f"/patients/{patient_id}", note))


@app.post("/patients/{patient_id}/medications/{med_id}/stop")
def stop_medication(patient_id: str, med_id: str):
    conn = get_conn()
    conn.execute("UPDATE patient_medications SET status='stopped' WHERE med_id=? AND patient_id=?",
                 (med_id, patient_id))
    conn.commit()
    alerts_mod.sync_patient(conn, patient_id, "Pharmacist")
    alerts_mod.audit(conn, "Pharmacist", "medication.stop", med_id, "stopped from patient view")
    conn.close()
    return redirect(with_flash(f"/patients/{patient_id}", "Medication stopped and checks re-run."))


@app.post("/patients/{patient_id}/allergies")
def add_allergy(patient_id: str, allergen: str = Form(...), reaction: str = Form(""),
                severity: str = Form("moderate"), kind: str = Form("drug")):
    conn = get_conn()
    lexicon = seed.build_lexicon(conn)
    matches = lexicon.find(allergen)
    allergen_key, kind_value = allergen.strip(), "other"
    if matches:
        entry = matches[0].entry
        drug = lexicon.drugs.get(entry.drug_id, {})
        if entry.kind == "brand":
            allergen_key, kind_value = entry.drug_id, "drug"
        elif drug.get("generic_name", "").lower() == allergen.strip().lower():
            allergen_key, kind_value = entry.drug_id, "drug"
    classes = {c for d in lexicon.drugs.values() for c in d["classes"]}
    if allergen.strip() in classes:
        allergen_key, kind_value = allergen.strip(), "class"
    count = conn.execute("SELECT COUNT(*) n FROM allergies WHERE patient_id=?",
                         (patient_id,)).fetchone()["n"]
    conn.execute(
        """INSERT INTO allergies (allergy_id, patient_id, allergen, allergen_key, kind, reaction,
               severity, recorded_on) VALUES (?,?,?,?,?,?,?,?)""",
        (f"alg-{patient_id}-{count + 1}", patient_id, allergen.strip(), allergen_key,
         kind_value, reaction, severity, seed._iso(0)),
    )
    conn.commit()
    stats = alerts_mod.sync_patient(conn, patient_id, "Pharmacist")
    alerts_mod.audit(conn, "Pharmacist", "allergy.add", patient_id, allergen.strip())
    conn.close()
    return redirect(with_flash(f"/patients/{patient_id}",
                               f"Allergy recorded ({kind_value}). {stats['open_new']} new alert(s)."))


@app.post("/patients/{patient_id}/check")
def check_candidate(patient_id: str, drug_id: str = Form(...)):
    return redirect(f"/patients/{patient_id}?screen={quote(drug_id)}#interactions")


@app.post("/alerts/{alert_id}/acknowledge")
def acknowledge_alert(alert_id: str, note: str = Form(""), actor: str = Form("Pharmacist"),
                      next: str = Form("/")):
    conn = get_conn()
    ok = alerts_mod.acknowledge(conn, alert_id, actor, note)
    conn.close()
    if not ok:
        raise HTTPException(status_code=404, detail="alert not found")
    target = next if next.startswith("/") else "/"
    return redirect(with_flash(target, "Alert acknowledged and logged."))


@app.post("/alerts/{alert_id}/reopen")
def reopen_alert(alert_id: str, next: str = Form("/")):
    conn = get_conn()
    ok = alerts_mod.reopen(conn, alert_id, "Pharmacist", "reopened for review")
    conn.close()
    if not ok:
        raise HTTPException(status_code=404, detail="alert not found")
    target = next if next.startswith("/") else "/"
    return redirect(with_flash(target, "Alert reopened."))


@app.get("/alerts", response_class=HTMLResponse)
def alerts_page(request: Request, status: str = "open", severity: str = "all",
                kind: str = "all", patient_id: str = "", flash: str | None = None):
    conn = get_conn()
    rows = alerts_mod.list_alerts(conn, patient_id=patient_id or None, status=status,
                                  severity=severity, kind=kind, limit=300)
    info = dataset_info(conn)
    conn.close()
    return templates.TemplateResponse(request, "alerts.html", {
        "alerts": rows, "dataset": info, "sev_css": SEVERITY_CSS, "active": "alerts",
        "filters": {"status": status, "severity": severity, "kind": kind, "patient_id": patient_id},
        "flash": flash,
    })


@app.get("/prescriptions", response_class=HTMLResponse)
def prescriptions_page(request: Request):
    conn = get_conn()
    rows = [dict(r) for r in conn.execute(
        """SELECT p.*, pt.full_name, pt.name_ar,
                  (SELECT COUNT(*) FROM prescription_items i WHERE i.prescription_id=p.prescription_id) items,
                  (SELECT COUNT(*) FROM prescription_items i WHERE i.prescription_id=p.prescription_id
                     AND i.drug_id IS NOT NULL) resolved,
                  (SELECT COUNT(*) FROM prescription_items i WHERE i.prescription_id=p.prescription_id
                     AND i.needs_review=1) flagged
           FROM prescriptions p JOIN patients pt ON pt.patient_id = p.patient_id
           ORDER BY p.prescribed_on DESC, p.prescription_id""")]
    info = dataset_info(conn)
    conn.close()
    return templates.TemplateResponse(request, "prescriptions.html", {
        "prescriptions": rows, "dataset": info, "active": "prescriptions",
    })


@app.get("/prescriptions/new", response_class=HTMLResponse)
def new_prescription(request: Request, patient_id: str = ""):
    conn = get_conn()
    rows = patient_rows(conn)
    info = dataset_info(conn)
    conn.close()
    return templates.TemplateResponse(request, "prescription_new.html", {
        "patients": rows, "dataset": info, "active": "prescriptions", "selected": patient_id,
    })


@app.post("/prescriptions/extract")
def extract_prescription(patient_id: str = Form(...), text: str = Form(...),
                         prescriber: str = Form(""), prescribed_on: str = Form("")):
    if not text.strip():
        return redirect(with_flash("/prescriptions/new", "Nothing to extract: the text was empty."))
    conn = get_conn()
    rx_id, result = seed.save_prescription(conn, patient_id, text, prescriber or "not stated",
                                           prescribed_on or seed._iso(0), "extracted")
    alerts_mod.audit(conn, "Pharmacist", "prescription.extract", rx_id,
                     f"{result['stats']['resolved']}/{result['stats']['items']} items resolved")
    conn.close()
    return redirect(f"/prescriptions/{rx_id}")


@app.get("/prescriptions/{rx_id}", response_class=HTMLResponse)
def prescription_detail(request: Request, rx_id: str, flash: str | None = None):
    conn = get_conn()
    rx = conn.execute(
        "SELECT p.*, pt.full_name, pt.name_ar FROM prescriptions p JOIN patients pt"
        " ON pt.patient_id = p.patient_id WHERE p.prescription_id = ?", (rx_id,)).fetchone()
    if not rx:
        conn.close()
        raise HTTPException(status_code=404, detail="prescription not found")
    items = [dict(r) for r in conn.execute(
        """SELECT i.*, d.generic_name, d.name_ar, b.brand_name_en, b.brand_name_ar, b.strength
           FROM prescription_items i LEFT JOIN drugs d ON d.drug_id = i.drug_id
           LEFT JOIN brands b ON b.brand_id = i.brand_id
           WHERE i.prescription_id = ? ORDER BY i.line_no, i.item_id""", (rx_id,))]
    lexicon = seed.build_lexicon(conn)
    result = extract.extract(rx["source_text"] or "", lexicon)
    info = dataset_info(conn)
    conn.close()
    return templates.TemplateResponse(request, "prescription_detail.html", {
        "rx": dict(rx), "items": items, "stats": result["stats"],
        "leftovers": result["leftover_tokens"], "dataset": info,
        "active": "prescriptions", "flash": flash,
    })


@app.post("/prescriptions/{rx_id}/confirm")
async def confirm_prescription(request: Request, rx_id: str):
    form = await request.form()
    item_ids = form.getlist("item") or None
    conn = get_conn()
    try:
        result = seed.import_prescription(conn, rx_id, "Pharmacist", item_ids)
    except KeyError:
        conn.close()
        raise HTTPException(status_code=404, detail="prescription not found")
    conn.close()
    msg = (f"{result['added']} medication(s) added, {result['skipped']} skipped. "
           f"{result['alerts']['open_new']} new alert(s).")
    return redirect(with_flash(f"/patients/{result['patient_id']}", msg))


@app.get("/data", response_class=HTMLResponse)
def data_page(request: Request):
    conn = get_conn()
    info = dataset_info(conn)
    brands = [dict(r) for r in conn.execute(
        """SELECT b.*, d.generic_name, d.classes FROM brands b JOIN drugs d ON d.drug_id=b.drug_id
           ORDER BY d.generic_name, b.brand_name_en""")]
    rules = [dict(r) for r in conn.execute(
        "SELECT * FROM interaction_rules ORDER BY severity, rule_id")]
    conn.close()
    order = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}
    rules.sort(key=lambda r: (order.get(r["severity"], 9), r["rule_id"]))
    return templates.TemplateResponse(request, "data.html", {
        "dataset": info, "brands": brands, "rules": rules, "active": "data",
        "sev_css": SEVERITY_CSS,
    })


@app.get("/api/health")
def api_health():
    conn = get_conn()
    info = dataset_info(conn)
    conn.close()
    return {"status": "ok", "dataset": info}


@app.get("/api/patients")
def api_patients():
    conn = get_conn()
    rows = patient_rows(conn)
    conn.close()
    return {"count": len(rows), "patients": rows}


@app.get("/api/patients/{patient_id}/check")
def api_check(patient_id: str, drug: str = ""):
    conn = get_conn()
    extra = [d for d in drug.split(",") if d]
    findings = engine.check_patient(conn, patient_id, extra_drug_ids=extra)
    conn.close()
    return {"patient_id": patient_id, "candidates": extra,
            "summary": engine.summarise(findings),
            "findings": [f.__dict__ | {"extra": {}} for f in findings]}


@app.post("/api/extract")
def api_extract(payload: dict):
    text = payload.get("text", "")
    conn = get_conn()
    lexicon = seed.build_lexicon(conn)
    conn.close()
    result = extract.extract(text, lexicon)
    return JSONResponse({
        "items": [i.__dict__ for i in result["items"]],
        "unmatched_lines": result["unmatched_lines"],
        "leftover_tokens": result["leftover_tokens"],
        "stats": result["stats"],
    })


# ---------------------------------------------------------------- chat layer

@app.get("/chat", response_class=HTMLResponse)
def chat_page(request: Request):
    conn = get_conn()
    info = dataset_info(conn)
    conn.close()
    return templates.TemplateResponse(request, "chat.html", {
        "dataset": info,
        "welcome": chat_mod.WELCOME_TEXT,
        "examples": chat_mod.EXAMPLES,
    })


@app.post("/api/chat")
def api_chat(payload: dict):
    text = (payload or {}).get("text", "")
    sid = (payload or {}).get("session_id") or "anonymous"
    conn = get_conn()
    try:
        result = chat_mod.handle(conn, sid, text)
        result["badge"] = chat_mod.dataset_badge(conn)
    finally:
        conn.close()
    return JSONResponse(result)


@app.get("/api/chat/meta")
def api_chat_meta():
    conn = get_conn()
    badge = chat_mod.dataset_badge(conn)
    conn.close()
    return badge


def run(host: str = "127.0.0.1", port: int = 8000, reload: bool = False) -> None:
    import uvicorn

    uvicorn.run("medsafe.app:app", host=host, port=port, reload=reload)
