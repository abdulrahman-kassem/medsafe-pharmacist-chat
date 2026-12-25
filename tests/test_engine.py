import os
import tempfile
import unittest
from pathlib import Path

from medsafe import alerts, db, engine, extract, seed


class MedSafeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.db_file = Path(cls.tmp) / "test.db"
        cls.conn = db.bootstrap(cls.db_file)
        cls.lexicon = seed.build_lexicon(cls.conn)

    def extract_one(self, text):
        result = extract.extract(text, self.lexicon)
        return result["items"][0]

    # --- dataset -----------------------------------------------------------
    def test_dataset_loaded(self):
        counts = {k: self.conn.execute(f"SELECT COUNT(*) FROM {k}").fetchone()[0]
                  for k in ("drugs", "brands", "interaction_rules", "duplicate_rules", "allergy_rules")}
        self.assertEqual(counts["drugs"], 59)
        self.assertEqual(counts["brands"], 75)
        self.assertGreaterEqual(counts["interaction_rules"], 45)

    def test_every_brand_points_at_a_drug(self):
        orphans = self.conn.execute(
            "SELECT b.brand_id FROM brands b LEFT JOIN drugs d ON d.drug_id = b.drug_id"
            " WHERE d.drug_id IS NULL").fetchall()
        self.assertEqual(orphans, [])

    def test_severities_are_valid(self):
        bad = self.conn.execute(
            "SELECT rule_id FROM interaction_rules WHERE severity NOT IN"
            " ('contraindicated','major','moderate','minor')").fetchall()
        self.assertEqual(bad, [])

    # --- extraction --------------------------------------------------------
    def test_arabic_brand_dose_frequency(self):
        item = self.extract_one("ماريفان 5 مجم قرص مرة يوميا")
        self.assertEqual(item.drug_id, "warfarin")
        self.assertEqual(item.dose, "5 mg")
        self.assertEqual(item.form, "tablet")
        self.assertEqual(item.frequency, "once daily")
        self.assertEqual(item.route, "oral")
        self.assertFalse(item.needs_review)

    def test_english_brand_and_interval(self):
        item = self.extract_one("Tramal 50 mg capsule every 8 hours for 5 days")
        self.assertEqual(item.drug_id, "tramadol")
        self.assertEqual(item.dose, "50 mg")
        self.assertIn("every 8 hours", item.frequency)
        self.assertEqual(item.duration, "5 days")

    def test_arabic_indic_digits(self):
        item = self.extract_one("بانادول ٥٠٠ مجم قرص عند اللزوم")
        self.assertEqual(item.drug_id, "paracetamol")
        self.assertEqual(item.dose, "500 mg")
        self.assertEqual(item.frequency, "as needed")

    def test_spelling_variant_is_matched(self):
        item = self.extract_one("بانادول 500 مجم قرص مرة يوميا")
        self.assertEqual(item.drug_id, "paracetamol")

    def test_unknown_line_is_flagged_not_dropped(self):
        result = extract.extract("نيوروتون امبول مرة يوميا", self.lexicon)
        self.assertEqual(len(result["items"]), 1)
        self.assertIsNone(result["items"][0].drug_id)
        self.assertEqual(result["items"][0].needs_review, 1)
        self.assertEqual(result["unmatched_lines"], ["نيوروتون امبول مرة يوميا"])

    def test_two_brands_on_one_line_are_split(self):
        result = extract.extract("Concor 5 mg once daily and Panadol 500 mg as needed", self.lexicon)
        ids = [i.drug_id for i in result["items"]]
        self.assertEqual(ids, ["bisoprolol", "paracetamol"])

    def test_duration_in_arabic(self):
        item = self.extract_one("كلاسيد 500 مجم قرص كل 12 ساعة لمدة 7 أيام")
        self.assertEqual(item.duration, "7 days")

    # --- checking ----------------------------------------------------------
    def test_warfarin_nsaid_is_major_with_mechanism(self):
        findings = engine.check_patient(self.conn, "p-1001")
        hit = [f for f in findings if f.rule_id == "ix_warfarin_nsaid"]
        self.assertEqual(len(hit), 1)
        self.assertEqual(hit[0].severity, "major")
        self.assertTrue(hit[0].mechanism)
        self.assertTrue(hit[0].management)

    def test_class_rule_fires_for_class_member(self):
        # enalapril + spironolactone comes from a class:ACE inhibitor rule
        findings = engine.check_patient(self.conn, "p-1002")
        self.assertIn("ix_acei_spironolactone", {f.rule_id for f in findings})

    def test_allergy_same_substance(self):
        findings = engine.check_patient(self.conn, "p-1008")
        allergy = [f for f in findings if f.kind == "allergy"]
        self.assertTrue(allergy)
        self.assertEqual(allergy[0].severity, "contraindicated")
        self.assertEqual(allergy[0].drug_a, "diclofenac")

    def test_duplicate_same_substance(self):
        findings = engine.check_patient(self.conn, "p-1001")
        dup = [f for f in findings if f.kind == "duplicate"]
        self.assertEqual(len(dup), 1)
        self.assertIn("diclofenac", dup[0].title.lower())

    def test_duplicate_class(self):
        findings = engine.check_patient(self.conn, "p-1007")
        self.assertIn("dup_ppi", {f.rule_id for f in findings})

    def test_renal_rule(self):
        findings = engine.check_patient(self.conn, "p-1002")
        renal = [f for f in findings if f.kind == "renal" and f.drug_a == "metformin"]
        self.assertEqual(renal[0].severity, "contraindicated")

    def test_candidate_screen_does_not_persist(self):
        before = self.conn.execute("SELECT COUNT(*) FROM patient_medications").fetchone()[0]
        findings = engine.check_patient(self.conn, "p-1002", extra_drug_ids=["ibuprofen"])
        after = self.conn.execute("SELECT COUNT(*) FROM patient_medications").fetchone()[0]
        self.assertEqual(before, after)
        self.assertIn("ibuprofen", {f.drug_a for f in findings} | {f.drug_b for f in findings})

    def test_severity_ordering(self):
        findings = engine.check_patient(self.conn, "p-1002")
        ranks = [f.severity_rank for f in findings]
        self.assertEqual(ranks, sorted(ranks, reverse=True))

    # --- alert lifecycle ---------------------------------------------------
    def test_acknowledged_survives_resync(self):
        findings = engine.check_patient(self.conn, "p-1003")
        alerts.sync_patient(self.conn, "p-1003")
        target = findings[0]
        alert = self.conn.execute("SELECT * FROM alerts WHERE trigger_key = ?",
                                  (target.trigger_key,)).fetchone()
        alerts.acknowledge(self.conn, alert["alert_id"], "Dr Test", "reviewed")
        alerts.sync_patient(self.conn, "p-1003")
        after = self.conn.execute("SELECT * FROM alerts WHERE alert_id = ?",
                                  (alert["alert_id"],)).fetchone()
        self.assertEqual(after["status"], "acknowledged")
        self.assertEqual(after["acknowledged_by"], "Dr Test")

    def test_resolved_when_drug_stops_and_reopens(self):
        alerts.sync_patient(self.conn, "p-1005")
        keys = [r["trigger_key"] for r in self.conn.execute(
            "SELECT trigger_key FROM alerts WHERE patient_id='p-1005' AND status='open'")]
        self.assertTrue(keys)
        self.conn.execute(
            "UPDATE patient_medications SET status='stopped' WHERE patient_id='p-1005'"
            " AND drug_id='calcium_carbonate'")
        self.conn.commit()
        alerts.sync_patient(self.conn, "p-1005")
        statuses = [r["status"] for r in self.conn.execute(
            "SELECT status FROM alerts WHERE trigger_key = ?", (keys[0],))]
        self.assertEqual(statuses, ["resolved"])
        self.conn.execute(
            "UPDATE patient_medications SET status='active' WHERE patient_id='p-1005'"
            " AND drug_id='calcium_carbonate'")
        self.conn.commit()
        alerts.sync_patient(self.conn, "p-1005")
        statuses = [r["status"] for r in self.conn.execute(
            "SELECT status FROM alerts WHERE trigger_key = ?", (keys[0],))]
        self.assertEqual(statuses, ["open"])

    def test_import_prescription_creates_meds_and_alerts(self):
        rx = self.conn.execute(
            "SELECT prescription_id FROM prescriptions WHERE patient_id='p-1004'"
            " AND status='received'").fetchone()
        before = self.conn.execute(
            "SELECT COUNT(*) FROM patient_medications WHERE patient_id='p-1004'"
            " AND status='active'").fetchone()[0]
        result = seed.import_prescription(self.conn, rx["prescription_id"], "test")
        after = self.conn.execute(
            "SELECT COUNT(*) FROM patient_medications WHERE patient_id='p-1004'"
            " AND status='active'").fetchone()[0]
        self.assertEqual(after - before, result["added"])
        rules = {r["rule_id"] for r in self.conn.execute(
            "SELECT rule_id FROM alerts WHERE patient_id='p-1004' AND status='open'")}
        self.assertIn("ix_simvastatin_clarithromycin", rules)
        self.assertIn("allergy_direct", rules)


if __name__ == "__main__":
    unittest.main()
