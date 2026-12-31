"""Sandboxed, non-destructive annotation & rule write-back for LLMs and CLIs.

Only ever writes to local `annotations.json` and `rules.json` (mode 0600, symlink-safe)
and refreshes `normalized.transaction_annotations` via `apply_rules()`. Raw payloads,
normalized bank transactions, balances, bank keys, and sessions are never modified.
"""

import json
import os
from pathlib import Path
import re
import secrets
from typing import Any, Dict, List, Optional

from warehouse.ingest import WarehouseError, open_warehouse
from warehouse.rules import apply_rules, load_annotations_file, load_rules_file

ALLOWED_MATCH_KEYS = {
    "provider",
    "direction",
    "currency",
    "bank_transaction_code",
    "min_amount",
    "max_amount",
    "counterparty_contains",
    "remittance_contains",
    "text_contains",
    "regex",
}
ALLOWED_SET_KEYS = {
    "category",
    "merchant_alias",
    "tags",
    "note",
    "is_tax_relevant",
}


def _clean_opt_str(value: Any, label: str, max_len: int) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise WarehouseError(f"{label} must be a string.")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise WarehouseError(f"{label} exceeds maximum length of {max_len} characters.")
    return cleaned


def _clean_tags(tags: Any) -> Optional[List[str]]:
    if tags is None:
        return None
    if isinstance(tags, str):
        raw_list = [tags]
    elif isinstance(tags, list):
        raw_list = tags
    else:
        raise WarehouseError("tags must be a list of strings.")
    cleaned: List[str] = []
    for item in raw_list:
        if not isinstance(item, str):
            raise WarehouseError("Each tag must be a string.")
        t = item.strip()
        if not t:
            continue
        if len(t) > 48:
            raise WarehouseError("Each tag must be <= 48 characters.")
        if t not in cleaned:
            cleaned.append(t)
    if len(cleaned) > 20:
        raise WarehouseError("At most 20 tags are allowed per transaction or rule.")
    return cleaned


_NESTED_QUANTIFIER_RE = re.compile(r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)[+*{]")


def _write_private_json(path: Path, payload: Dict[str, Any]) -> None:
    os.umask(0o077)
    target = Path(path).expanduser()
    if target.is_symlink():
        raise WarehouseError(f"Refusing to write symlink: {target.name}")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if target.parent.is_symlink() or (os.name == "posix" and (target.parent.stat().st_mode & 0o077)):
        raise WarehouseError(f"Private directory permissions must be 700: {target.parent.name}")
    tmp_path = target.with_name(f".{target.name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    if os.name == "posix":
        os.chmod(tmp_path, 0o600)
    tmp_path.replace(target)


def _validate_rule_payload(
    name: str,
    match: Dict[str, Any],
    set_values: Dict[str, Any],
    continue_matching: bool = False,
) -> Dict[str, Any]:
    clean_name = _clean_opt_str(name, "name", 120)
    if not clean_name:
        raise WarehouseError("Rule name must not be empty.")
    if not isinstance(match, dict) or not match:
        raise WarehouseError("Rule 'match' must be a non-empty JSON object.")
    unknown_match = sorted(set(match.keys()) - ALLOWED_MATCH_KEYS)
    if unknown_match:
        raise WarehouseError(f"Unsupported rule match keys: {', '.join(unknown_match)}")
    if match.get("regex"):
        raw_rx = str(match["regex"])
        if len(raw_rx) > 256:
            raise WarehouseError(f"Regex in rule {clean_name!r} exceeds maximum length of 256 characters.")
        if _NESTED_QUANTIFIER_RE.search(raw_rx):
            raise WarehouseError(f"Regex in rule {clean_name!r} contains potentially unsafe nested quantifiers.")
        try:
            re.compile(raw_rx)
        except re.error as exc:
            raise WarehouseError(f"Invalid regex in rule {clean_name!r}: {exc}") from exc

    if not isinstance(set_values, dict) or not set_values:
        raise WarehouseError("Rule 'set' must be a non-empty JSON object.")
    unknown_set = sorted(set(set_values.keys()) - ALLOWED_SET_KEYS)
    if unknown_set:
        raise WarehouseError(f"Unsupported rule set keys: {', '.join(unknown_set)}")

    clean_set: Dict[str, Any] = {}
    if "category" in set_values and set_values["category"] is not None:
        val = _clean_opt_str(set_values["category"], "category", 120)
        if val:
            clean_set["category"] = val
    if "merchant_alias" in set_values and set_values["merchant_alias"] is not None:
        val = _clean_opt_str(set_values["merchant_alias"], "merchant_alias", 120)
        if val:
            clean_set["merchant_alias"] = val
    if "note" in set_values and set_values["note"] is not None:
        val = _clean_opt_str(set_values["note"], "note", 500)
        if val:
            clean_set["note"] = val
    if "tags" in set_values and set_values["tags"] is not None:
        tags = _clean_tags(set_values["tags"])
        if tags:
            clean_set["tags"] = tags
    if "is_tax_relevant" in set_values and set_values["is_tax_relevant"] is not None:
        clean_set["is_tax_relevant"] = bool(set_values["is_tax_relevant"])

    if not clean_set:
        raise WarehouseError("Rule 'set' must include at least one non-empty target field.")

    out: Dict[str, Any] = {"name": clean_name, "match": match, "set": clean_set}
    if continue_matching:
        out["continue_matching"] = True
    return out


def save_transaction_annotation(
    db_path: str,
    annotations_path: Path,
    tx_key: str,
    *,
    category: Optional[str] = None,
    merchant_alias: Optional[str] = None,
    tags: Optional[List[str]] = None,
    note: Optional[str] = None,
    is_tax_relevant: Optional[bool] = None,
    rules_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Validates tx_key, updates annotations.json atomically (0600), and refreshes DuckDB annotations."""
    clean_key = _clean_opt_str(tx_key, "tx_key", 200)
    if not clean_key:
        raise WarehouseError("tx_key must not be empty.")

    clean_cat = _clean_opt_str(category, "category", 120) if category is not None else None
    clean_alias = (
        _clean_opt_str(merchant_alias, "merchant_alias", 120)
        if merchant_alias is not None
        else None
    )
    clean_note = _clean_opt_str(note, "note", 500) if note is not None else None
    clean_tag_list = _clean_tags(tags) if tags is not None else None

    if (
        category is None
        and merchant_alias is None
        and tags is None
        and note is None
        and is_tax_relevant is None
    ):
        raise WarehouseError("At least one annotation field must be provided.")

    ann_file = Path(annotations_path).expanduser()
    existing = load_annotations_file(ann_file) if ann_file.is_file() else {}
    entry = dict(existing.get(clean_key) or {})

    if category is not None:
        entry["category"] = clean_cat
    if merchant_alias is not None:
        entry["merchant_alias"] = clean_alias
    if tags is not None:
        entry["tags"] = clean_tag_list
    if note is not None:
        entry["note"] = clean_note
    if is_tax_relevant is not None:
        entry["is_tax_relevant"] = bool(is_tax_relevant)

    con = open_warehouse(db_path)
    try:
        found = con.execute(
            "SELECT 1 FROM normalized.transactions WHERE tx_key = ?", [clean_key]
        ).fetchone()
        if found is None:
            raise WarehouseError(f"Unknown tx_key: {clean_key}")

        existing[clean_key] = entry
        _write_private_json(ann_file, {"annotations": existing})
        stats = apply_rules(con, rules_path=rules_path, annotations_path=ann_file)
    finally:
        con.close()

    return {
        "tx_key": clean_key,
        "annotation": entry,
        "annotations_file": str(ann_file),
        "apply_stats": stats,
    }


def upsert_merchant_rule(
    db_path: str,
    rules_path: Path,
    *,
    name: str,
    match: Dict[str, Any],
    set_values: Dict[str, Any],
    continue_matching: bool = False,
    annotations_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Validates and upserts a declarative rule in rules.json (0600) and reapplies rules to DuckDB."""
    validated_rule = _validate_rule_payload(
        name=name,
        match=match,
        set_values=set_values,
        continue_matching=continue_matching,
    )
    r_file = Path(rules_path).expanduser()
    raw_rules: List[Dict[str, Any]] = []
    if r_file.is_file():
        loaded = load_rules_file(r_file)
        for item in loaded:
            rebuilt = {"name": item["name"], "match": item["match"], "set": item["set"]}
            if item.get("continue_matching"):
                rebuilt["continue_matching"] = True
            raw_rules.append(rebuilt)

    replaced = False
    for idx, existing_rule in enumerate(raw_rules):
        if existing_rule["name"] == validated_rule["name"]:
            raw_rules[idx] = validated_rule
            replaced = True
            break
    if not replaced:
        raw_rules.append(validated_rule)

    con = open_warehouse(db_path)
    try:
        _write_private_json(r_file, {"rules": raw_rules})
        stats = apply_rules(con, rules_path=r_file, annotations_path=annotations_path)
    finally:
        con.close()

    return {
        "rule": validated_rule,
        "replaced_existing": replaced,
        "rules_file": str(r_file),
        "apply_stats": stats,
    }


def apply_annotation_batch(
    db_path: str,
    payload: Dict[str, Any],
    *,
    annotations_path: Path,
    rules_path: Path,
) -> Dict[str, Any]:
    """Applies a validated batch of `{rules: [...], annotations: {tx_key: {...}}}` from an LLM or script."""
    if not isinstance(payload, dict):
        raise WarehouseError("Batch payload must be a JSON object.")

    ann_updates = payload.get("annotations") or {}
    rule_updates = payload.get("rules") or []
    if not isinstance(ann_updates, dict) or not isinstance(rule_updates, list):
        raise WarehouseError("'annotations' must be an object and 'rules' must be a list.")

    validated_rules = [
        _validate_rule_payload(
            name=str(r.get("name") or f"rule_{i}"),
            match=r.get("match"),
            set_values=r.get("set"),
            continue_matching=bool(r.get("continue_matching", False)),
        )
        for i, r in enumerate(rule_updates, start=1)
        if isinstance(r, dict)
    ]
    if len(validated_rules) != len(rule_updates):
        raise WarehouseError("Every entry in 'rules' must be a JSON object.")

    ann_file = Path(annotations_path).expanduser()
    r_file = Path(rules_path).expanduser()

    con = open_warehouse(db_path)
    try:
        # Validate every tx_key exists before modifying files
        existing_ann = load_annotations_file(ann_file) if ann_file.is_file() else {}
        for tx_key, raw_entry in ann_updates.items():
            if not isinstance(raw_entry, dict):
                raise WarehouseError(f"Annotation for {tx_key!r} must be a JSON object.")
            found = con.execute(
                "SELECT 1 FROM normalized.transactions WHERE tx_key = ?", [tx_key]
            ).fetchone()
            if found is None:
                raise WarehouseError(f"Unknown tx_key in batch: {tx_key}")
            merged = dict(existing_ann.get(tx_key) or {})
            if "category" in raw_entry:
                merged["category"] = _clean_opt_str(raw_entry["category"], "category", 120)
            if "merchant_alias" in raw_entry:
                merged["merchant_alias"] = _clean_opt_str(
                    raw_entry["merchant_alias"], "merchant_alias", 120
                )
            if "note" in raw_entry:
                merged["note"] = _clean_opt_str(raw_entry["note"], "note", 500)
            if "tags" in raw_entry:
                merged["tags"] = _clean_tags(raw_entry["tags"])
            if "is_tax_relevant" in raw_entry:
                merged["is_tax_relevant"] = bool(raw_entry["is_tax_relevant"])
            existing_ann[tx_key] = merged

        if ann_updates:
            _write_private_json(ann_file, {"annotations": existing_ann})

        if validated_rules:
            existing_rules: List[Dict[str, Any]] = []
            if r_file.is_file():
                for item in load_rules_file(r_file):
                    rebuilt = {"name": item["name"], "match": item["match"], "set": item["set"]}
                    if item.get("continue_matching"):
                        rebuilt["continue_matching"] = True
                    existing_rules.append(rebuilt)
            by_name = {r["name"]: idx for idx, r in enumerate(existing_rules)}
            for vr in validated_rules:
                if vr["name"] in by_name:
                    existing_rules[by_name[vr["name"]]] = vr
                else:
                    by_name[vr["name"]] = len(existing_rules)
                    existing_rules.append(vr)
            _write_private_json(r_file, {"rules": existing_rules})

        stats = apply_rules(con, rules_path=r_file, annotations_path=ann_file)
    finally:
        con.close()

    return {
        "annotations_updated": len(ann_updates),
        "rules_upserted": len(validated_rules),
        "apply_stats": stats,
    }
