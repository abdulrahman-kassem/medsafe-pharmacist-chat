# MedSafe — medication safety and interaction review

A working local web app for a pharmacist: patient medication profiles, prescriptions and allergies as
structured data, interaction checking that explains itself (severity + mechanism + management), allergy and
duplicate-therapy alerts, free-text prescription extraction in Arabic and English, and a review/acknowledge
workflow on every alert.

Built as the platform for the medication-safety graduation project. It runs on Python with SQLite, seeds
itself with demo data, and opens with real content to click.

**The clinical data is a sample.** 58 substances, 65 Egyptian brand names, 49 interaction rules. It is
enough to demonstrate every check honestly, and it is not a validated reference. See
[Sample data](#sample-data) before you show it to anyone who might treat it as clinical advice.

---

## The Arabic chat (مساعد الصيدلي)

`/chat` is a conversation window in front of the same engine. The pharmacist
types two drug names — Arabic, English or Franco — or pastes a prescription
line, and gets back: whether there is an interaction, how severe, the
mechanism, what to do, and a catalogue alternative.

    ./start.sh          # or: python -m medsafe
    http://127.0.0.1:8000/chat

How it answers:

* Names are resolved through the same brand lexicon the rest of the app uses,
  with a fuzzy pass for spelling variation and a transliteration pass so
  "banadol" and "بنادول" reach the same drug.
* The pair goes through `engine.check_interactions` and
  `engine.check_duplicates` — the rules in `data/`, nothing else.
* The Arabic wording for every rule lives in `data/interactions_ar.psv` and
  `data/duplicate_ar.psv`, keyed by rule id, so a translator can revise it
  without touching code.
* Alternatives come from `data/alternatives.psv` (class → substitute). A
  substitute is only offered if it does not itself trigger a rule against the
  partner drug.
* When a name is not in the catalogue, or no rule covers the pair, the answer
  says so in plain Arabic and says what that means: no rule is not the same as
  safe.

The session keeps the drugs the pharmacist has entered, so a third drug is
checked against the ones already there. `امسح` starts over, `شيل <name>`
removes one.

### What it does not do

No patient record, no allergies, no renal dosing in the chat: those live on the
patient pages. No dose advice beyond what the rule text says. The data is a
sample — 59 substances, 75 Egyptian brand names, 49 interaction rules — and the
interface says so on every screen.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m medsafe
```

Then open <http://127.0.0.1:8000>. The database is created and seeded on first start
(`var/medsafe.db`).

Useful flags:

```bash
python -m medsafe --port 9000      # different port
python -m medsafe --reload         # reload on code change
python -m medsafe --reset          # delete var/medsafe.db and rebuild from data/
```

Tests:

```bash
python -m unittest discover -s tests -v
```

## What to click first

1. **Dashboard** — 8 patients, 21 open alerts, broken down by severity and by check type.
2. **Mahmoud El-Sayed** (`/patients/p-1002`) — CKD stage 4 with seven medications. Eight findings: a
   contraindicated renal flag on metformin, amiodarone + digoxin, spironolactone + enalapril, two more
   digoxin findings and a diuretic interaction. Each one shows its mechanism and the management step.
3. **Screen a candidate** on any patient page — pick a drug from the dropdown and press *Check*. Nothing is
   saved; it answers "what happens if I add this?".
4. **Ahmed Kamal → Prescriptions → the unprocessed prescription** (`كلاسيد` + `ديفلوكان`). The extractor
   resolves both Arabic brand names, and confirming the import adds them and raises two contraindicated
   alerts: clarithromycin against his recorded clarithromycin allergy, and clarithromycin with simvastatin.
5. **Acknowledge** an alert with a note. It moves to *Acknowledged*, stays acknowledged when the checks
   re-run, and is written to the audit log.
6. **Prescriptions → Extract a prescription** — paste anything. `ماريفان 5 مجم قرص مرة يوميا`,
   `Concor 5 mg tab once daily`, `سيبتريم فورت قرص كل 12 ساعة لمدة 5 أيام` all resolve; a line with an
   unknown name is kept and flagged instead of being dropped.
7. **Data** — every loaded file with its row count and SHA-256, the full rule list, and the brand
   dictionary.

## How it is put together

```
medsafe/
  app.py            FastAPI routes: dashboard, patient view, prescriptions, alerts, JSON API
  engine.py         the three checks: interactions, allergies, duplicates (+ a small renal rule set)
  extract.py        free-text prescription extraction (Arabic + English)
  terminology.py    Arabic normalisation and fuzzy matching helpers
  alerts.py         persists findings as alerts, acknowledge/reopen, audit log
  seed.py           demo patients, prescriptions, and the prescription import action
  dataset.py        loads and validates data/*.csv and data/*.psv
  db.py             SQLite schema and bootstrap
  templates/        Jinja2 pages
  static/style.css  styling
data/               the clinical knowledge files (swappable)
tests/              unit tests for the engine, the extractor and the alert lifecycle
```

Request flow for a check: `engine.check_patient()` reads the patient's active medications, allergies and
`eGFR`, produces `Finding` objects, and `alerts.sync_patient()` reconciles them into the `alerts` table.
Reconciliation is keyed on a stable `trigger_key` (`ix:<rule>:<drugA>:<drugB>`, `al:<allergy>:<drug>`,
`dup:<rule>:<a>:<b>`, `renal:<drug>:<egfr>`), so a check can be re-run as often as you like without
duplicating alerts, and an acknowledged alert is never silently reset. When a finding disappears the alert
is marked `resolved`; if the same combination comes back, it reopens.

### Severity scale

| Severity | Meaning in this app |
| --- | --- |
| contraindicated | Do not combine. The rule text says why. |
| major | Clinically significant; avoid, or use only with monitoring. |
| moderate | Manageable with a dose change, spacing or monitoring. |
| minor | Worth knowing, low risk. |

### The checks

- **Interactions** — substance/substance, substance/class and class/class. The rule index is keyed on both
  sides of each pair, so a class rule fires for every member of the class without duplicating rows.
- **Allergy** — direct match on the substance, same-class match, and cross-reactivity rules
  (`Penicillin` → `Cephalosporin`, `NSAID` ↔ `Aspirin`, and so on). The recorded allergy is matched on a
  substance or class key, with free text kept for display.
- **Duplicate therapy** — the same substance recorded twice, or two drugs sharing a class that has a
  duplicate rule (two NSAIDs, two PPIs, two SSRIs, two statins, …).
- **Renal** — three explicit rules (metformin, spironolactone, digoxin) that fire on the recorded `eGFR`.
  This is deliberately small and marked as a stub, not a renal dosing engine.

### Prescription extraction

Text is normalised first: Arabic-Indic digits to ASCII, diacritics and tatweel removed, `أ إ آ → ا`,
`ى → ي`, `ة → ه`, `ئ → ي`, `ؤ → و`, punctuation flattened, lowercased. Matching then runs longest-first
over 1–4 token n-grams against brand names (English and Arabic), aliases and generic names, with a
`difflib` fuzzy fallback above 0.86 similarity for spelling variation (`بنادول` / `بانادول`).

Per item it pulls out dose (number + unit in either script, `مجم` = mg), form (قرص، كبسولة، شراب، امبول…),
frequency (`مرة يوميا`, `مرتين`, `كل 8 ساعات`, `عند اللزوم`, `قبل النوم`, OD/BD/TDS/QID/PRN/q8h), route
(فم، وريد، عضل، تحت الجلد، موضعي، شرج، استنشاق) and duration (`لمدة 7 أيام`, `for 5 days`).

Items the extractor is unsure about are flagged with a reason rather than dropped: fuzzy match, no dose
found, matched only on a generic name, or no known drug in the line at all. Tokens it could not place are
listed next to the raw text so the pharmacist can resolve them by hand.

## Sample data

`data/` holds a hand-built sample, version `v0.1-sample`:

| File | Rows | Contents |
| --- | --- | --- |
| `drugs.csv` | 58 | substance, Arabic name, ATC code, classes, high-alert flag |
| `brands.csv` | 65 | Egyptian brand → substance, with Arabic spelling and aliases |
| `interactions.psv` | 49 | pair rule, severity, onset, mechanism, management, evidence |
| `duplicate_rules.psv` | 11 | class-level duplicate rules |
| `allergy_rules.psv` | 15 | cross-reactivity rules |

The interaction text follows standard, widely published pharmacology (warfarin + NSAID bleeding risk,
clarithromycin + simvastatin rhabdomyolysis, allopurinol + azathioprine marrow suppression, and so on),
but it was written for this project. It has not been checked against a licensed interaction database, and
the brand list is a sample of common Egyptian products, not a catalogue. **Do not use it for patient
care.** Every page carries the sample badge, and the *Data* page prints the row count and hash of each
loaded file so nobody has to guess what they are looking at.

The earlier Egyptian brand-to-interaction crosswalk from the project's earlier phase is not in this
repository. The loading path is written so it drops in without code changes: keep the column names in
[`data/`](data/), replace the rows, and run `python -m medsafe --reset`. The loader validates every key at
start-up — a brand pointing at an unknown substance, a rule naming an unknown class, or an unknown
severity stops the app with a message that names the row.

## Status

**Works end to end:** patient list and profile, medication add/stop with immediate re-check, allergies,
prescription extraction (Arabic and English), prescription import, interaction/allergy/duplicate/renal
checks with mechanism and management, candidate screening, alert list with filters, acknowledge and
reopen with audit trail, dataset provenance page, JSON API (`/api/health`, `/api/patients`,
`/api/patients/{id}/check?drug=…`, `POST /api/extract`).

**Stubbed or deliberately thin:**

- Interaction data is a sample, not a licensed database (above).
- Renal checking is three hard-coded rules, not a dosing engine.
- Dose-range checking (maximum daily dose, weight-based and paediatric doses) is not implemented.
- No authentication: the app assumes one pharmacist on a local machine, and the actor on acknowledgements
  is a free-text field.
- Drug–disease and drug–food interactions are not modelled.
- The candidate screen is not persisted; it is a what-if, recomputed per request.
- `audit_log` records actions but there is no UI to browse it yet.
- Prescription items can be included or excluded at import, but cannot be corrected inline (a wrong match
  is fixed by excluding it and adding the medication by hand).

**Next step:** replace `data/` with a licensed interaction source and a real Egyptian brand catalogue,
keeping the same five file shapes; then add dose-range checking and an audit-log page. After that, a
reviewer sign-off state per patient (reviewed / needs follow-up) is the piece a supervisor will ask for
next.

## API

```bash
curl localhost:8000/api/health
curl localhost:8000/api/patients
curl "localhost:8000/api/patients/p-1002/check?drug=ibuprofen"   # candidate screen, nothing saved
curl -X POST localhost:8000/api/extract -H 'content-type: application/json' \
     -d '{"text":"كونكور 5 مجم قرص مرة يوميا"}'
```

## Notes

- SQLite file lives in `var/medsafe.db`; delete it or use `--reset` to start clean.
- `MEDSAFE_DB=/path/to/file.db` points the app at a different database file.
- Python 3.10+.
