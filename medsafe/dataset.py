"""Load the knowledge files that drive the checker.

Everything clinical lives in ``data/`` as plain files so the sample can be
replaced by a real catalogue without touching code:

    drugs.csv          one row per active substance
    brands.csv         Egyptian brand names -> substance
    interactions.psv   substance/class pair rules (pipe delimited)
    duplicate_rules.psv  therapeutic duplication rules
    allergy_rules.psv    cross-reactivity rules for recorded allergies

A key in interactions.psv is either a drug_id from drugs.csv or ``class:<label>``
matching a label in the ``classes`` column.
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass, field
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SAMPLE_VERSION = "v0.1-sample"


class DatasetError(Exception):
    """Raised when a knowledge file is missing or malformed."""


REQUIRED = {
    "drugs.csv": ["drug_id", "generic_name", "name_ar", "atc_code", "classes", "high_alert"],
    "brands.csv": ["brand_id", "brand_name_en", "brand_name_ar", "drug_id", "form", "strength"],
    "interactions.psv": ["rule_id", "key_a", "key_b", "severity", "mechanism", "management"],
    "duplicate_rules.psv": ["rule_id", "class", "severity", "message", "management"],
    "allergy_rules.psv": ["allergen_class", "drug_class", "severity", "label", "note"],
}

SEVERITIES = {"contraindicated", "major", "moderate", "minor"}


@dataclass
class Dataset:
    drugs: list[dict] = field(default_factory=list)
    brands: list[dict] = field(default_factory=list)
    interactions: list[dict] = field(default_factory=list)
    duplicate_rules: list[dict] = field(default_factory=list)
    allergy_rules: list[dict] = field(default_factory=list)
    files: list[dict] = field(default_factory=list)
    version: str = SAMPLE_VERSION

    @property
    def counts(self) -> dict:
        return {
            "drugs": len(self.drugs),
            "brands": len(self.brands),
            "interaction_rules": len(self.interactions),
            "duplicate_rules": len(self.duplicate_rules),
            "allergy_rules": len(self.allergy_rules),
        }


def _read(path: Path) -> list[dict]:
    if not path.exists():
        raise DatasetError(f"missing data file: {path.name}")
    delim = "|" if path.suffix == ".psv" else ","
    with path.open(newline="", encoding="utf-8-sig") as fh:
        rows = [dict(r) for r in csv.DictReader(fh, delimiter=delim)]
    if not rows:
        raise DatasetError(f"{path.name} has a header but no rows")
    for col in REQUIRED.get(path.name, []):
        if col not in rows[0]:
            raise DatasetError(f"{path.name} is missing the column '{col}'")
    return rows


def load_dataset(data_dir: Path | str = DATA_DIR) -> Dataset:
    data_dir = Path(data_dir)
    ds = Dataset()
    ds.drugs = _read(data_dir / "drugs.csv")
    ds.brands = _read(data_dir / "brands.csv")
    ds.interactions = _read(data_dir / "interactions.psv")
    ds.duplicate_rules = _read(data_dir / "duplicate_rules.psv")
    ds.allergy_rules = _read(data_dir / "allergy_rules.psv")

    for row in ds.drugs:
        row["drug_id"] = row["drug_id"].strip()
        row["classes"] = [c.strip() for c in (row.get("classes") or "").split("|") if c.strip()]
        row["high_alert"] = 1 if str(row.get("high_alert", "0")).strip() in ("1", "true", "yes") else 0

    known_drugs = {d["drug_id"] for d in ds.drugs}
    known_classes = {c for d in ds.drugs for c in d["classes"]}

    for row in ds.brands:
        row["drug_id"] = row["drug_id"].strip()
        row["search_terms"] = [t.strip() for t in (row.get("search_terms") or "").split("|") if t.strip()]
        if row["drug_id"] not in known_drugs:
            raise DatasetError(f"brand {row['brand_id']} points at unknown drug {row['drug_id']}")

    for row in ds.interactions:
        row["severity"] = row["severity"].strip().lower()
        if row["severity"] not in SEVERITIES:
            raise DatasetError(f"{row['rule_id']}: unknown severity '{row['severity']}'")
        for side in ("key_a", "key_b"):
            key = row[side].strip()
            if key.startswith("class:"):
                if key[6:] not in known_classes:
                    raise DatasetError(f"{row['rule_id']}: unknown class '{key[6:]}'")
            elif key not in known_drugs:
                raise DatasetError(f"{row['rule_id']}: unknown drug '{key}'")

    for row in ds.duplicate_rules:
        row["severity"] = row["severity"].strip().lower()
        if row["class"].strip() not in known_classes:
            raise DatasetError(f"{row['rule_id']}: unknown class '{row['class']}'")

    for name in REQUIRED:
        p = data_dir / name
        raw = p.read_bytes()
        with p.open(encoding="utf-8-sig") as fh:
            rows = sum(1 for _ in fh) - 1
        ds.files.append(
            {
                "name": name,
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest()[:12],
                "rows": rows,
            }
        )
    return ds
