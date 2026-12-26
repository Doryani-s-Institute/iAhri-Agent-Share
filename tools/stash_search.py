"""Standalone item tooltip stash search query builder and local verifier."""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any
from stash_csv import select_terms
from stash_pack import pack, literal as escape_literal

_BAD_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
_MATCH_MODE = "line_case_insensitive_literal"


def validate_term(term: Any, field: str, index: int) -> str:
    """Validate a search term, rejecting control chars, double quotes, and leading '!'."""
    if not isinstance(term, str):
        raise ValueError(f"{field}[{index}] must be a string")
    if not term or not term.strip():
        raise ValueError(f"{field}[{index}] must not be empty or whitespace-only")
    if term.startswith("!"):
        raise ValueError(f"{field}[{index}] must not start with '!'")
    if '"' in term:
        raise ValueError(f"{field}[{index}] must not contain double quotes")
    for ch in term:
        if ord(ch) < 0x20 or ord(ch) == 0x7F or unicodedata.category(ch) in _BAD_CATEGORIES:
            raise ValueError(f"{field}[{index}] contains disallowed control character {ch!r}")
    return term


def _read_str_list(data: dict[str, Any], field: str) -> list[str]:
    raw = data.get(field, [])
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise ValueError(f"'{field}' must be a list of strings")
    return raw


def _parse_limit(data: dict[str, Any]) -> int | None:
    limit = data.get("limit")
    if limit is None:
        return None
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("'limit' must be a positive integer")
    return limit


def build_queries(all_terms, any_terms, none_terms, limit):
    if not (all_terms or any_terms or none_terms):
        raise ValueError("At least one search term is required")
    for key, terms in (("all", all_terms), ("any", any_terms), ("none", none_terms)):
        for i, value in enumerate(terms):
            validate_term(value, key, i)
    required = [escape_literal(t) for t in dict.fromkeys(all_terms)]
    excluded = [escape_literal(t) for t in dict.fromkeys(none_terms)]
    left = [f'"{t}"' for t in required]
    right = [f'"!{t}"' for t in excluded]
    if any_terms:
        overhead = sum(len(t) + 1 for t in left + right) + 2
        patterns = pack(any_terms, None if limit is None else limit - overhead)
    else:
        patterns = [None]
    queries = [" ".join(left + ([f'"{p}"'] if p else []) + right) for p in patterns]
    def compile_all(terms):
        return [re.compile(t, re.IGNORECASE) for t in terms if t]
    return queries, compile_all(required), compile_all(patterns), compile_all(excluded)


def _matches_any_line(pattern: re.Pattern[str], lines: list[str]) -> bool:
    return any(pattern.search(line) is not None for line in lines)


def matches_item(
    text: str, all_pats: list[re.Pattern[str]], any_pats: list[re.Pattern[str]], none_pats: list[re.Pattern[str]]
) -> bool:
    """Match multi-line item tooltip text line-by-line, case-insensitively on raw text."""
    lines = text.splitlines()
    if not all(_matches_any_line(p, lines) for p in all_pats):
        return False
    if any_pats and not any(_matches_any_line(p, lines) for p in any_pats):
        return False
    return not any(_matches_any_line(p, lines) for p in none_pats)


def _validation_payload(
    within_limit: bool, pos_total: int = 0, pos_failed: list[int] | None = None,
    neg_total: int = 0, neg_failed: list[int] | None = None,
) -> dict[str, Any]:
    pf, nf = pos_failed or [], neg_failed or []
    return {
        "client_tested": False,
        "match_mode": _MATCH_MODE,
        "within_limit": within_limit,
        "positive": {"total": pos_total, "passed": pos_total - len(pf), "failed_indices": pf},
        "negative": {"total": neg_total, "passed": neg_total - len(nf), "failed_indices": nf},
    }


def evaluate_spec(spec: Any, base=Path(".")) -> dict[str, Any]:
    """Validate input object, build query, and run local positive/negative verification."""
    if not isinstance(spec, dict):
        raise ValueError("Input JSON root must be an object")

    all_terms, any_terms, none_terms = _read_str_list(spec, "all"), _read_str_list(spec, "any"), _read_str_list(spec, "none")
    positives, negatives = _read_str_list(spec, "positive"), _read_str_list(spec, "negative")
    limit = _parse_limit(spec)

    unknown = spec.keys() - {"all", "any", "none", "positive", "negative", "limit", "csv", "groups", "field", "tiers", "classes", "words"}
    if unknown:
        raise ValueError(f"Unknown fields: {sorted(unknown)}")
    if "words" in spec:
        word_file = spec["words"]
        if not isinstance(word_file, str) or not word_file.strip():
            raise ValueError("words must be a text file path")
        words = [t.strip() for t in (base / word_file).read_text(encoding="utf-8-sig").splitlines() if t.strip()]
        if not words:
            raise ValueError("Empty word file")
        any_terms = any_terms + words
    if spec.keys() & {"csv", "groups", "field", "tiers", "classes"}:
        if not all(isinstance(spec.get(k), str) and spec[k].strip() for k in ("csv", "groups")):
            raise ValueError("Specify both csv and groups files")
        any_terms = any_terms + select_terms(base / spec["csv"], base / spec["groups"],
            spec.get("field", "Tier_Name"), _read_str_list(spec, "tiers"), _read_str_list(spec, "classes"))
    queries, all_pats, any_pats, none_pats = build_queries(all_terms, any_terms, none_terms, limit)
    length = max(map(len, queries))
    within_limit = limit is None or length <= limit
    pos_failed = [i for i, s in enumerate(positives) if not matches_item(s, all_pats, any_pats, none_pats)]
    neg_failed = [i for i, s in enumerate(negatives) if matches_item(s, all_pats, any_pats, none_pats)]

    errors: list[str] = []
    if not within_limit:
        errors.append(f"Query length {length} exceeds limit {limit}")
    if pos_failed:
        errors.append(f"Positive sample(s) failed to match: {pos_failed}")
    if neg_failed:
        errors.append(f"Negative sample(s) matched unexpectedly: {neg_failed}")

    return {
        "ok": not errors,
        "query": queries[0] if len(queries) == 1 else None,
        "queries": queries,
        "alternatives": len(set(any_terms)),
        "length": length,
        "limit": limit,
        "validation": _validation_payload(within_limit, len(positives), pos_failed, len(negatives), neg_failed),
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint: python tools/stash_search.py INPUT.json"""
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    args = sys.argv[1:] if argv is None else argv
    try:
        if len(args) != 1:
            raise ValueError("Usage: python tools/stash_search.py INPUT.json")
        spec = json.loads(Path(args[0]).read_text(encoding="utf-8-sig"))
        result = evaluate_spec(spec, Path(args[0]).parent)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        result = {
            "ok": False, "query": "", "queries": [], "alternatives": 0, "length": 0, "limit": None,
            "validation": _validation_payload(False), "errors": [str(exc)],
        }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
