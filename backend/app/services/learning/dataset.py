"""Build versioned, leak-free training/evaluation datasets from OWNER-VERIFIED feedback only.

This creates files. It does not train anything, and never claims it did.

Guarantees (each covered by a test):
* Only rows with verification_status = owner_verified (never raw model predictions).
* Cleaned: invalid labels or unknown rule codes are excluded and counted.
* De-duplicated: identical features + label appear once.
* Leakage-safe: rows are grouped by their feature hash, so identical cases can never sit in train and test at
  the same time. The split is deterministic (seeded hash), so a rebuild gives the same files.
* Anonymised: customers appear only as a salted hash; no names, notes or free text are exported.
* Immutable and versioned: the same verified data always yields the same content hash (stored once).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
from typing import Any

from app.services.repository import Repository

from .common import (FINAL_OUTCOMES, ROOT, LearningNotAllowedError, LearningNotFoundError, LearningStateError,
                     is_agent_identity, now, stable_hash)
from .store import KNOWN_CODES, LearningStore

SYSTEM_INSTRUCTION = ("You classify supplier invoices from structured features. Reply with JSON: "
                      '{"outcome": "valid" | "discrepancy", "codes": [rule codes]}. Never approve or release invoices.')
SPLITS = ("train", "validation", "test")


def split_name(seed: int, group: str) -> str:
    bucket = int(hashlib.sha256(f"{seed}|{group}".encode()).hexdigest()[:8], 16) % 100
    return "train" if bucket < 70 else "validation" if bucket < 85 else "test"


def check_leakage(splits: dict[str, list[dict[str, Any]]]) -> list[str]:
    """Return a list of leakage problems (empty = clean): shared invoices or feature groups across splits."""
    problems: list[str] = []
    seen: dict[tuple[str, str], str] = {}
    for name, rows in splits.items():
        for row in rows:
            for kind in ("invoice_id", "group"):
                key = (kind, row[kind])
                if key in seen and seen[key] != name:
                    problems.append(f"{kind} {row[kind]} appears in both {seen[key]} and {name}")
                seen.setdefault(key, name)
    return problems


def _customer_ref(customer_id: str, salt: str) -> str:
    return hmac.new(salt.encode(), customer_id.encode(), hashlib.sha256).hexdigest()[:12]


def build_dataset(repository: Repository, *, created_by: str, seed: int = 1337, min_per_split: int = 3,
                  output_dir: Path | None = None, store: LearningStore | None = None) -> dict[str, Any]:
    """Create a dataset version from verified feedback; returns the stored dataset (with its manifest)."""
    if is_agent_identity(created_by):
        raise LearningNotAllowedError("Datasets are built by a person, not by an agent.")
    salt = os.getenv("LEARNING_DATASET_SALT", "").strip()
    if len(salt) < 16:
        raise LearningStateError("Set LEARNING_DATASET_SALT (16+ random characters) so customer references stay anonymous.")
    store = store or LearningStore(repository)
    excluded = {"invalid_label": 0, "unknown_code": 0, "duplicate": 0}
    examples: dict[str, dict[str, Any]] = {}
    for row in store.verified_rows():
        codes = row["corrected_codes"]
        if row["final_outcome"] not in FINAL_OUTCOMES or (row["final_outcome"] == "valid") == bool(codes):
            excluded["invalid_label"] += 1
            continue
        if any(c not in KNOWN_CODES for c in codes):
            excluded["unknown_code"] += 1
            continue
        label = {"outcome": row["final_outcome"], "codes": sorted(codes)}
        content = stable_hash([row["features"], label], 24)
        if content in examples:
            excluded["duplicate"] += 1
            continue
        examples[content] = {"content": content, "invoice_id": row["invoice_id"], "group": row["feature_hash"],
                             "features": {**row["features"], "customer_ref": _customer_ref(row["customer_id"], salt)},
                             "label": label}
    splits: dict[str, list[dict[str, Any]]] = {name: [] for name in SPLITS}
    for example in sorted(examples.values(), key=lambda e: e["content"]):
        splits[split_name(seed, example["group"])].append(example)
    sizes = {k: len(v) for k, v in splits.items()}
    if min(sizes.values()) < min_per_split:
        raise LearningStateError(f"Not enough owner-verified examples to split safely: {sizes} "
                                 f"(need at least {min_per_split} per split). Collect more owner feedback.")
    problems = check_leakage(splits)
    if problems:
        raise LearningStateError("Leakage check failed: " + "; ".join(problems[:3]))
    content_hash = stable_hash({"seed": seed, "splits": {k: [e["content"] for e in v] for k, v in splits.items()}}, 32)
    with repository.connection() as conn:
        existing = conn.execute("SELECT dataset_id FROM invoice_training_datasets WHERE content_hash=?", (content_hash,)).fetchone()
    if existing:
        return get_dataset(repository, existing["dataset_id"])
    version = f"ds-{content_hash[:10]}"
    manifest = {"version": version, "content_hash": content_hash, "seed": seed, "created_by": created_by, "created_at": now(),
                "label_provenance": "owner_verified", "excluded": excluded, "counts": sizes,
                "label_counts": {k: {o: sum(1 for e in v if e["label"]["outcome"] == o) for o in FINAL_OUTCOMES} for k, v in splits.items()},
                "split_invoice_ids": {k: sorted({e["invoice_id"] for e in v}) for k, v in splits.items()},
                "split_rule": "group = feature hash; bucket = sha256(seed|group) % 100; <70 train, <85 validation, else test",
                "note": "A dataset only. No model was trained and none was deployed."}
    target = (output_dir or Path(os.getenv("LEARNING_DATASET_DIR") or ROOT / "output" / "learning" / "datasets")) / version
    target.mkdir(parents=True, exist_ok=True)
    for name, rows in splits.items():
        with (target / f"{name}.jsonl").open("w", encoding="utf-8") as handle:
            for e in rows:
                handle.write(json.dumps({"messages": [
                    {"role": "system", "content": SYSTEM_INSTRUCTION},
                    {"role": "user", "content": json.dumps(e["features"], sort_keys=True)},
                    {"role": "assistant", "content": json.dumps(e["label"], sort_keys=True)}]}) + "\n")
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    dataset_id = f"dataset-{content_hash[:16]}"
    with repository.connection() as conn:
        conn.execute("INSERT INTO invoice_training_datasets(dataset_id, version, content_hash, manifest_json, label_provenance, "
                     "train_count, validation_count, test_count, location, created_by, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     (dataset_id, version, content_hash, json.dumps(manifest), "owner_verified", sizes["train"],
                      sizes["validation"], sizes["test"], str(target), created_by, now()))
        Repository._audit(conn, created_by, "training_dataset_built", "training_dataset", dataset_id,
                          {"version": version, "counts": sizes})
    return get_dataset(repository, dataset_id)


def get_dataset(repository: Repository, dataset_id: str) -> dict[str, Any]:
    with repository.connection() as conn:
        row = conn.execute("SELECT * FROM invoice_training_datasets WHERE dataset_id=?", (dataset_id,)).fetchone()
    if row is None:
        raise LearningNotFoundError("Dataset not found.")
    out = dict(row)
    out["manifest"] = json.loads(out.pop("manifest_json"))
    return out


def list_datasets(repository: Repository) -> list[dict[str, Any]]:
    with repository.connection() as conn:
        ids = [r["dataset_id"] for r in conn.execute("SELECT dataset_id FROM invoice_training_datasets ORDER BY created_at DESC").fetchall()]
    return [get_dataset(repository, i) for i in ids]
