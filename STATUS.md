# Status note

**Built:** a running local app (`python -m medsafe`), FastAPI + Jinja2 + SQLite, seeded on first start.

## Works

- Patient medication profile: brand, substance, dose, route, frequency, start date, prescriber, high-alert
  flag, stop action.
- Prescriptions and allergies as first-class tables, with prescription items stored per line.
- Interaction checking with severity, onset, mechanism, management and an evidence line — substance,
  substance/class and class/class rules.
- Allergy checking: same substance, same class, and cross-reactivity (penicillin → cephalosporin, NSAID ↔
  aspirin, and so on).
- Duplicate therapy: same substance twice, and class duplicates (two NSAIDs, two PPIs, two SSRIs, …).
- Free-text extraction from Arabic and English prescription text: brand → substance, dose, form, frequency,
  route, duration, with per-item confidence and review flags. Unresolved lines are kept and shown.
- Pharmacist dashboard: patient list ranked by worst open alert, severity breakdown, newest alerts.
- Patient view with the interaction panel, candidate-drug screening, and acknowledge/reopen on each alert
  with a note, an actor and an audit-log entry. Acknowledgement survives re-checks.
- Dataset page: file rows and SHA-256 for what is actually loaded, full rule list, brand dictionary.
- JSON API for health, patients, candidate check and extraction.
- 22 unit tests over the dataset, extractor, checks and alert lifecycle.

## Stubbed or thin

- The clinical data is a hand-built sample (58 substances, 65 Egyptian brands, 49 interaction rules), not a
  licensed interaction database. It is labelled as such on every page.
- Renal checking is three explicit rules on the recorded eGFR, not a dosing engine.
- No dose-range or weight-based/paediatric dose checking.
- No authentication; the actor on acknowledgements is a free-text field. One pharmacist, one machine.
- Drug–disease and drug–food interactions are not modelled.
- Candidate screening is a what-if and is not persisted.
- `audit_log` is written but has no page yet.
- A wrong extraction can be excluded at import but not corrected inline.

## Next step

Swap `data/` for a licensed interaction source and a real Egyptian brand catalogue — same five file shapes,
validated on load — then add dose-range checking, an audit-log page, and a per-patient sign-off state.

## Chat layer (25 Dec, 03:45)

Added `/chat`: an Arabic, right-to-left conversation window in front of the same
engine. `medsafe/chat.py` holds the conversation logic; `templates/chat.html`,
`static/chat.css`, `static/chat.js` hold the interface; `data/interactions_ar.psv`,
`data/duplicate_ar.psv` and `data/alternatives.psv` hold the Arabic wording and
the substitute list.

- 59 substances, 75 Egyptian brand names, 49 interaction rules, 13 duplicate rules.
- All 21 engine tests pass (`python -m unittest discover -s tests`).
- Every one of the 1,711 drug pairs runs without an error; 134 pairs (8%) have a
  rule, and the other 92% get an explicit "no rule for these two, which is not
  the same as safe".
- Arabic rule text is a translation of the English rule text, not new clinical
  content. It needs a pharmacist's review before anyone relies on it.
- Brand names are sample data. They need checking against a real Egyptian
  catalogue before use, and the app says so on the page.

Not in the chat on purpose: patient records, allergies, renal dosing. Those stay
on the patient pages, where there is a patient to apply them to.
