from __future__ import annotations

import csv
import os
from collections.abc import Iterable, Mapping
from pathlib import Path

__all__ = ["StashCSVError", "select_terms"]

_CANONICAL_ALIASES: dict[str, tuple[str, ...]] = {
    "Mod_Group": ("Mod_Group", "group_key"),
    "Tier": ("Tier", "tier"),
    "Item_Class": ("Item_Class", "item_class"),
    "Tier_Name": ("Tier_Name", "tier_name"),
    "Mod_Text": ("Mod_Text", "text"),
}

_ALIAS_TO_CANONICAL: dict[str, str] = {
    alias: canonical
    for canonical, aliases in _CANONICAL_ALIASES.items()
    for alias in aliases
}


class StashCSVError(ValueError):
    """Raised when stash mod CSV/groups inputs, schema, or selection results are invalid."""


def _validate_path(path: str | os.PathLike[str], name: str) -> Path:
    if not isinstance(path, (str, os.PathLike)):
        raise StashCSVError(f"{name} must be a path")
    raw = os.fspath(path)
    if not isinstance(raw, str) or not raw.strip():
        raise StashCSVError(f"{name} must be a non-empty string path")
    return Path(raw)


def _validate_field(field: str) -> str:
    if not isinstance(field, str) or not field.strip():
        raise StashCSVError("field must be a non-empty string")
    return field.strip()


def _normalize_filter(
    values: Iterable[str] | None,
    name: str,
) -> set[str] | None:
    if values is None:
        return None
    if isinstance(values, (str, bytes, bytearray, Mapping)):
        raise StashCSVError(f"{name} must be a list of strings")
    try:
        items = list(values)
    except TypeError as exc:
        raise StashCSVError(f"{name} must be an iterable of strings") from exc
    if not items:
        return None

    normalized: set[str] = set()
    for item in items:
        if not isinstance(item, str):
            raise StashCSVError(f"{name} entries must be strings")
        cleaned = item.strip()
        if not cleaned:
            raise StashCSVError(f"{name} entries must be non-empty strings")
        normalized.add(cleaned)
    return normalized


def _read_groups(groups_file: Path) -> list[str]:
    try:
        raw_text = groups_file.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise StashCSVError(f"Groups file is not valid UTF-8: {groups_file}") from exc
    if "\x00" in raw_text:
        raise StashCSVError(f"Groups file contains NUL byte: {groups_file}")

    groups: list[str] = []
    seen: set[str] = set()
    for line in raw_text.splitlines():
        if "\ufeff" in line:
            raise StashCSVError(f"Groups file contains unexpected BOM: {groups_file}")
        name = line.strip()
        if not name:
            continue
        if name not in seen:
            seen.add(name)
            groups.append(name)

    if not groups:
        raise StashCSVError(f"Groups file contains no group names: {groups_file}")
    return groups


def _parse_header(raw_header: list[str]) -> tuple[dict[str, int], dict[str, int]]:
    if not raw_header:
        raise StashCSVError("CSV header row is empty")

    headers: list[str] = []
    seen_folded: dict[str, str] = {}
    for idx, cell in enumerate(raw_header, start=1):
        if "\x00" in cell or "\ufeff" in cell:
            raise StashCSVError(
                f"Invalid control or BOM character in CSV header column {idx}"
            )
        name = cell.strip()
        if not name:
            raise StashCSVError(f"Empty column name in CSV header at column {idx}")
        folded = name.casefold()
        if folded in seen_folded:
            raise StashCSVError(
                f"Ambiguous or duplicate CSV columns: {seen_folded[folded]}, {name}"
            )
        seen_folded[folded] = name
        headers.append(name)

    header_index = {name: i for i, name in enumerate(headers)}
    canonical_to_index: dict[str, int] = {}
    for canonical, aliases in _CANONICAL_ALIASES.items():
        present = [alias for alias in aliases if alias in header_index]
        if len(present) > 1:
            raise StashCSVError(
                f"Ambiguous CSV columns for {canonical}: {', '.join(present)}"
            )
        if len(present) == 1:
            canonical_to_index[canonical] = header_index[present[0]]

    return header_index, canonical_to_index


def _resolve_canonical_column(
    canonical: str,
    canonical_to_index: dict[str, int],
) -> int:
    if canonical not in canonical_to_index:
        aliases = "/".join(_CANONICAL_ALIASES[canonical])
        raise StashCSVError(f"Missing required CSV column: {aliases}")
    return canonical_to_index[canonical]


def _resolve_field_column(
    field_name: str,
    header_index: dict[str, int],
    canonical_to_index: dict[str, int],
) -> int:
    canonical = _ALIAS_TO_CANONICAL.get(field_name)
    if canonical is not None:
        return _resolve_canonical_column(canonical, canonical_to_index)
    if field_name not in header_index:
        raise StashCSVError(f"Missing requested CSV column: {field_name}")
    return header_index[field_name]


def select_terms(
    csv_path: str | os.PathLike[str],
    groups_path: str | os.PathLike[str],
    field: str = "Tier_Name",
    tiers: Iterable[str] | None = None,
    classes: Iterable[str] | None = None,
) -> list[str]:
    """Select sorted, deduplicated literal terms from a UTF-8 mod CSV."""
    csv_file = _validate_path(csv_path, "csv_path")
    groups_file = _validate_path(groups_path, "groups_path")
    field_name = _validate_field(field)
    tier_filter = _normalize_filter(tiers, "tiers")
    class_filter = _normalize_filter(classes, "classes")

    requested_groups = _read_groups(groups_file)
    requested_group_set = set(requested_groups)

    try:
        with csv_file.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.reader(fh, strict=True)
            try:
                raw_header = next(reader, None)
            except csv.Error as exc:
                raise StashCSVError(f"Malformed CSV header: {exc}") from exc

            if raw_header is None:
                raise StashCSVError(f"CSV file is empty: {csv_file}")

            header_index, canonical_to_index = _parse_header(raw_header)
            group_idx = _resolve_canonical_column("Mod_Group", canonical_to_index)
            tier_idx = (
                _resolve_canonical_column("Tier", canonical_to_index)
                if tier_filter is not None
                else None
            )
            class_idx = (
                _resolve_canonical_column("Item_Class", canonical_to_index)
                if class_filter is not None
                else None
            )
            field_idx = _resolve_field_column(
                field_name, header_index, canonical_to_index
            )

            expected_cols = len(raw_header)
            seen_groups: set[str] = set()
            terms: set[str] = set()
            matched_tiers, matched_classes = set(), set()
            row_count = 0

            try:
                for row_num, row in enumerate(reader, start=2):
                    if len(row) != expected_cols:
                        raise StashCSVError(
                            f"Malformed CSV row {row_num}: "
                            f"expected {expected_cols} columns, got {len(row)}"
                        )
                    row_count += 1

                    group_val = row[group_idx].strip()
                    if not group_val:
                        raise StashCSVError(f"Empty group value at CSV row {row_num}")
                    seen_groups.add(group_val)

                    if group_val not in requested_group_set:
                        continue
                    if (
                        tier_idx is not None
                        and row[tier_idx].strip() not in tier_filter
                    ):
                        continue
                    if (
                        class_idx is not None
                        and row[class_idx].strip() not in class_filter
                    ):
                        continue

                    selected_val = row[field_idx].strip()
                    if not selected_val:
                        raise StashCSVError(
                            f"Empty value in selected field '{field_name}' at CSV row {row_num}"
                        )
                    if tier_idx is not None:
                        matched_tiers.add(row[tier_idx].strip())
                    if class_idx is not None:
                        matched_classes.add(row[class_idx].strip())
                    terms.add(selected_val)
            except csv.Error as exc:
                raise StashCSVError(f"Malformed CSV content: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise StashCSVError(f"CSV file is not valid UTF-8: {csv_file}") from exc

    if row_count == 0:
        raise StashCSVError(f"CSV file contains no data rows: {csv_file}")

    missing_groups = [g for g in requested_groups if g not in seen_groups]
    if missing_groups:
        raise StashCSVError(f"Missing groups in CSV: {', '.join(missing_groups)}")

    if not terms:
        raise StashCSVError("No matching terms found for the given filters")

    for key, wanted, found in (("tiers", tier_filter, matched_tiers),
                               ("classes", class_filter, matched_classes)):
        missing = (wanted or set()) - found
        if missing:
            raise StashCSVError(f"No matching rows for {key}: {sorted(missing)}")
    return sorted(terms)
