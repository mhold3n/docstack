"""False-positive rate measurement helper for forensic zone v2 vs v3.

Agent note. Reproduces defect A (random slices of references flag too often)
and runs alternating-section holdout validation at ~150/300/600 words.
Import from tests; not part of the unittest discovery contract.
"""

from __future__ import annotations

import random
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import sys

LIB = Path(__file__).resolve().parents[1] / "lib"
sys.path.insert(0, str(LIB))

import forensics  # noqa: E402

_WORD = re.compile(r"[A-Za-z0-9]+")


def load_references(root: Path) -> dict[str, str]:
    active = root / "references" / "active"
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(active.glob("*.md"))}


def _sentences_from_refs(refs: dict[str, str]) -> list[tuple[str, int, str]]:
    """Flatten (ref_name, line, sentence_text) in document order."""
    out: list[tuple[str, int, str]] = []
    for name, body in refs.items():
        for s in forensics.prose_sentences(body):
            out.append((name, s.line, s.text))
    return out


def mashup_slice_sentences(
    refs: dict[str, str], n_sentences: int, rng: random.Random
) -> str:
    pool = _sentences_from_refs(refs)
    if not pool:
        return ""
    pick = [pool[rng.randrange(len(pool))] for _ in range(n_sentences)]
    return " ".join(t for _, _, t in pick)


def contiguous_slice_words(
    refs: dict[str, str], target_words: int, rng: random.Random
) -> str:
    pool = _sentences_from_refs(refs)
    if not pool:
        return ""
    start = rng.randrange(len(pool))
    parts: list[str] = []
    words = 0
    i = start
    while words < target_words and len(parts) < len(pool) * 2:
        parts.append(pool[i % len(pool)][2])
        words = len(_WORD.findall(" ".join(parts)))
        i += 1
    return " ".join(parts)


def defect_a_rates(refs: dict[str, str], draws: int = 400, seed: int = 0) -> dict[str, Any]:
    """Reproduce v2-style FP on random 15-40 sentence slices and mashups."""
    rng = random.Random(seed)
    contiguous_flags = 0
    mashup_flags = 0
    per_metric: dict[str, int] = defaultdict(int)
    for _ in range(draws):
        n = rng.randint(15, 40)
        name = rng.choice(list(refs))
        sents = forensics.prose_sentences(refs[name])
        if len(sents) < n:
            continue
        i = rng.randint(0, len(sents) - n)
        text = " ".join(s.text for s in sents[i : i + n])
        r = forensics.check_passage_legacy(text, refs)
        if r["violations"]:
            contiguous_flags += 1
            for v in r["violations"]:
                per_metric[v["metric"]] += 1
        text2 = mashup_slice_sentences(refs, n, rng)
        r2 = forensics.check_passage_legacy(text2, refs)
        if r2["violations"]:
            mashup_flags += 1
    return {
        "contiguous_fp_rate": contiguous_flags / draws,
        "mashup_fp_rate": mashup_flags / draws,
        "contiguous_flags": contiguous_flags,
        "mashup_flags": mashup_flags,
        "per_metric_contiguous": dict(per_metric),
    }


def _section_halves(body: str) -> tuple[str, str]:
    lines = body.splitlines()
    sections: list[list[str]] = []
    cur: list[str] = []
    for line in lines:
        if line.strip().startswith("## ") and cur:
            sections.append(cur)
            cur = [line]
        else:
            cur.append(line)
    if cur:
        sections.append(cur)
    if len(sections) < 2:
        mid = len(lines) // 2
        return ("\n".join(lines[:mid]), "\n".join(lines[mid:]))
    mid = len(sections) // 2
    return ("\n".join("\n".join(s) for s in sections[:mid]), "\n".join("\n".join(s) for s in sections[mid:]))


def holdout_fp_rates(
    refs: dict[str, str],
    *,
    draws: int = 200,
    seed: int = 0,
    legacy: bool = False,
    word_targets: tuple[int, ...] = (150, 300, 600),
) -> dict[str, Any]:
    rng = random.Random(seed)
    per_metric: dict[str, int] = defaultdict(int)
    any_flags = 0
    total = 0
    for name, body in refs.items():
        fit_text, test_text = _section_halves(body)
        fit_refs = {k: (fit_text if k == name else v) for k, v in refs.items()}
        test_refs = {k: (test_text if k == name else v) for k, v in refs.items()}
        for reverse in (False, True):
            train = test_refs if reverse else fit_refs
            hold = fit_refs if reverse else test_refs
            hold_body = hold[name]
            hold_sents = forensics.prose_sentences(hold_body)
            for wt in word_targets:
                for _ in range(draws // (len(refs) * len(word_targets) * 2) or 1):
                    total += 1
                    if len(hold_sents) >= 5:
                        n = max(3, wt // 15)
                        i = rng.randint(0, max(0, len(hold_sents) - n))
                        text = " ".join(s.text for s in hold_sents[i : i + n])
                    else:
                        text = contiguous_slice_words({name: hold_body}, wt, rng)
                    if legacy:
                        r = forensics.check_passage_legacy(text, train)
                    else:
                        r = forensics.check_passage(text, train, root=None)
                    if r["violations"]:
                        any_flags += 1
                        for v in r["violations"]:
                            per_metric[v.get("metric", v.get("rule_id", "?"))] += 1
    return {
        "any_fp_rate": any_flags / max(total, 1),
        "any_flags": any_flags,
        "draws": total,
        "per_metric": dict(per_metric),
    }


if __name__ == "__main__":
    root = Path(__import__("os").environ.get("CURSOR_VOICE_ROOT", "/tmp/swarm-d-zone-root"))
    refs = load_references(root)
    print("defect_a", defect_a_rates(refs))
    print("holdout_before", holdout_fp_rates(refs, legacy=True))
    print("holdout_after", holdout_fp_rates(refs, legacy=False))