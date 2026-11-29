"""Orthographic variation ledger and deterministic seeding (no model calls).

Agent note (intent). The writer's reference reports preserve intentional surface
variants (misspellings) recorded in provenance ledgers. This module parses those
ledgers, measures variant rates in the active references, scores under-variation
in a passage, and can inject recorded variants into draft text for human review.
All functions are pure and deterministic.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Colloquial evaluation phrases (R7 forensic profile section 5.1 + Lab1 report).
COLLOQUIAL_LEXICON: tuple[str, ...] = (
    "whip up",
    "sweet spot",
    "wildly different",
    "nitpicking",
    "home grown",
    "perfect mix of simplicity and accuracy",
    "home grown rootfinding",
)

_LEDGER_TABLE_HEAD = re.compile(
    r"^##\s+Recorded orthographic variants\s*$", re.IGNORECASE | re.MULTILINE
)
_TABLE_ROW = re.compile(r"^\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|\s*$")
_FENCE = re.compile(r"^```")
_HEADING = re.compile(r"^#{1,6}\s")
_QUOTE = re.compile(r"^>\s?")


@dataclass(frozen=True)
class VariantRecord:
    """One row from a provenance orthographic-variant table."""

    variant: str
    standard: str
    reference: str


def _parse_table_section(body: str) -> list[VariantRecord]:
    """Return variant rows under the recorded-variants heading, if present."""
    m = _LEDGER_TABLE_HEAD.search(body)
    if not m:
        return []
    rest = body[m.end() :]
    rows: list[VariantRecord] = []
    for line in rest.splitlines():
        if line.strip().startswith("## "):
            break
        if not line.strip().startswith("|"):
            continue
        if re.match(r"^\|\s*[-:]+\s*\|", line):
            continue
        parts = _TABLE_ROW.match(line)
        if not parts:
            continue
        variant, standard, reference = (parts.group(i).strip() for i in (1, 2, 3))
        if variant.lower() in ("variant", "form"):
            continue
        rows.append(VariantRecord(variant, standard, reference))
    return rows


def load_ledger_variants(root: str | Path) -> dict[str, Any]:
    """Parse all ``provenance/*.ledger.md`` files for orthographic variant tables."""
    prov = Path(root) / "provenance"
    if not prov.is_dir():
        return {
            "status": "unavailable",
            "variants": [],
            "reason": "provenance directory missing",
        }
    all_rows: list[VariantRecord] = []
    for path in sorted(prov.glob("*.ledger.md")):
        all_rows.extend(_parse_table_section(path.read_text(encoding="utf-8")))
    if not all_rows:
        return {
            "status": "unavailable",
            "variants": [],
            "reason": "no Recorded orthographic variants table in any ledger",
        }
    return {
        "status": "ok",
        "variants": [
            {"variant": r.variant, "standard": r.standard, "reference": r.reference}
            for r in all_rows
        ],
    }


def _word_pat(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)


def variant_rate(root: str | Path) -> dict[str, Any]:
    """Occurrences of recorded variants per 1000 words in active references."""
    led = load_ledger_variants(root)
    if led["status"] != "ok":
        return {"status": led["status"], "rate_per_1k": 0.0, "per_variant": {}, "words": 0}
    active = Path(root) / "references" / "active"
    texts: list[str] = []
    for p in sorted(active.glob("*.md")):
        texts.append(p.read_text(encoding="utf-8"))
    corpus = "\n".join(texts)
    words = len(re.findall(r"[A-Za-z0-9]+", corpus))
    per: dict[str, int] = {}
    total = 0
    for row in led["variants"]:
        n = len(_word_pat(row["variant"]).findall(corpus))
        per[row["variant"]] = n
        total += n
    rate = (total / words * 1000.0) if words else 0.0
    return {
        "status": "ok",
        "rate_per_1k": rate,
        "per_variant": per,
        "words": words,
        "total_occurrences": total,
    }


def under_variation(words: int, rate_per_1k: float, alpha: float) -> dict[str, float]:
    """Exact Poisson P(zero observed variants) and words needed to prove scarcity."""
    lam = rate_per_1k * words / 1000.0
    p_zero = math.exp(-lam) if lam >= 0 else 1.0
    if rate_per_1k <= 0:
        words_needed = float("inf")
    else:
        words_needed = math.ceil(-1000.0 * math.log(alpha) / rate_per_1k)
    return {"p_zero": p_zero, "words_needed_for_flag": words_needed}


def seed_budget(words: int, rate_per_1k: float) -> int:
    """Round half up of expected variant occurrences (rate * words / 1000)."""
    raw = rate_per_1k * words / 1000.0
    return int(math.floor(raw + 0.5))


def _protected_spans(text: str) -> list[tuple[int, int]]:
    """Ranges to skip: fenced code, headings, blockquotes."""
    spans: list[tuple[int, int]] = []
    offset = 0
    in_code = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
        if in_code or _QUOTE.match(line) or _HEADING.match(stripped):
            spans.append((offset, offset + len(line)))
        offset += len(line)
    return spans


def _in_spans(pos: int, spans: list[tuple[int, int]]) -> bool:
    return any(a <= pos < b for a, b in spans)


def choose_seeds(
    text: str,
    variants: list[dict[str, str]],
    budget: int,
    key: str,
) -> tuple[str, list[dict[str, Any]]]:
    """Deterministically replace ``budget`` standard forms with recorded variants."""
    if budget <= 0 or not variants:
        return text, []
    digest = hashlib.sha256(key.encode()).digest()
    out = text
    log: list[dict[str, Any]] = []
    used: set[int] = set()
    for pick_idx in range(budget):
        spans = _protected_spans(out)
        candidates: list[tuple[int, int, str, str, str]] = []
        for row in variants:
            standard, variant, ref = row["standard"], row["variant"], row["reference"]
            for m in _word_pat(standard).finditer(out):
                if m.start() in used or _in_spans(m.start(), spans):
                    continue
                line = 1 + out[: m.start()].count("\n")
                candidates.append((m.start(), line, m.group(0), variant, ref))
        if not candidates:
            break
        candidates.sort(key=lambda t: t[0])
        h = int.from_bytes(
            digest[pick_idx % len(digest) : (pick_idx % len(digest)) + 4], "big"
        )
        choice = candidates[h % len(candidates)]
        pos, line, original, variant, ref = choice
        pat = _word_pat(original)
        m = pat.search(out, pos)
        if not m:
            continue
        used.add(m.start())
        log.append(
            {
                "offset": m.start(),
                "line": line,
                "original": original,
                "variant": variant,
                "source_reference": ref,
            }
        )
        out = out[: m.start()] + variant + out[m.end() :]
    return out, log


def revert_seeds(text: str, log: list[dict[str, Any]]) -> str:
    """Reverse ``choose_seeds`` using the variation log."""
    out = text
    for entry in sorted(log, key=lambda e: e["offset"], reverse=True):
        v, orig = entry["variant"], entry["original"]
        m = _word_pat(v).search(out)
        if m:
            out = out[: m.start()] + orig + out[m.end() :]
    return out


def colloquial_evaluation_count(text: str) -> dict[str, Any]:
    """Count restrained colloquial evaluation phrases (descriptive, not zoned)."""
    lowered = text.lower()
    hits: list[tuple[str, int]] = []
    for phrase in COLLOQUIAL_LEXICON:
        start = 0
        while True:
            i = lowered.find(phrase, start)
            if i < 0:
                break
            hits.append((phrase, 1 + text[:i].count("\n")))
            start = i + len(phrase)
    return {"count": len(hits), "hits": hits}