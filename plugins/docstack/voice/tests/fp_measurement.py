"""False-positive and power measurement for forensic zone v4.

Agent note. Hold-out validation builds empirical zones from one reference half
only, then tests contiguous slices of the other half at fixed word targets.
Power measurement applies controlled metric distortions at 300 words and
reports the smallest multiplier k that flags at least 80% of draws (k80).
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
    return forensics._section_halves(body)


def _refs_with_half(refs: dict[str, str], held_out_name: str, *, use_test_half: bool) -> dict[str, str]:
    """One reference replaced by its test or fit half; others stay full length."""
    out: dict[str, str] = {}
    for name, body in refs.items():
        if name == held_out_name:
            fit, test = _section_halves(body)
            out[name] = test if use_test_half else fit
        else:
            out[name] = body
    return out


def holdout_fp_rates(
    refs: dict[str, str],
    *,
    draws: int = 200,
    seed: int = 0,
    legacy: bool = False,
    word_targets: tuple[int, ...] = (150, 300, 600),
) -> dict[str, Any]:
    """Alternating-section holdout: zone from train half, slices from test half."""
    rng = random.Random(seed)
    per_metric: dict[str, int] = defaultdict(int)
    any_flags = 0
    total = 0
    per_metric_totals: dict[str, int] = defaultdict(int)
    for name, body in refs.items():
        fit, test = _section_halves(body)
        for reverse in (False, True):
            # Fit half on held-out ref plus full partner ref (v4 resolution limit with n=2).
            train = _refs_with_half(
                refs, name, use_test_half=True if reverse else False
            )
            hold_body = test if not reverse else fit
            for wt in word_targets:
                per_draw = max(1, draws // (len(refs) * len(word_targets) * 2))
                for _ in range(per_draw):
                    total += 1
                    text = contiguous_slice_words({name: hold_body}, wt, rng)
                    if len(_WORD.findall(text)) < forensics.MIN_PASSAGE_WORDS:
                        continue
                    if legacy:
                        r = forensics.check_passage_legacy(text, train)
                    else:
                        r = forensics.check_passage(text, train, root=None)
                    flagged_metrics = {v["metric"] for v in r["violations"]}
                    for mid in flagged_metrics:
                        per_metric[mid] += 1
                        per_metric_totals[mid] += 1
                    if r["violations"]:
                        any_flags += 1
    per_metric_rates = {
        mid: per_metric[mid] / max(total, 1) for mid in per_metric
    }
    return {
        "any_fp_rate": any_flags / max(total, 1),
        "any_flags": any_flags,
        "draws": total,
        "per_metric": dict(per_metric),
        "per_metric_rates": per_metric_rates,
    }


def _distort_passage(text: str, metric_id: str, k: float, rng: random.Random) -> str:
    """Apply a controlled distortion targeting one metric (approximate multiplier k)."""
    if metric_id == "hedge_per_1k":
        insert = " The result may suggest a limit."
        n = max(1, int(k))
        return text + insert * n
    if metric_id == "contrast_per_1k":
        insert = " However, the alternative model differs rather than matches."
        n = max(1, int(k))
        return text + insert * n
    if metric_id == "restriction_per_1k":
        insert = " This is not established without further work."
        n = max(1, int(k * 2))
        return text + insert * n
    if metric_id == "short_sentence_share":
        short = "The value holds. " * max(1, int(k * 3))
        return short + text
    if metric_id == "long_sentence_share":
        long_sent = " ".join(["Term"] * max(30, int(30 * k))) + ". "
        return long_sent * max(1, int(k)) + text
    if metric_id == "demonstrative_per_1k":
        insert = " This value and that table show the same effect."
        return text + insert * max(1, int(k))
    return text


def power_k80_table(
    refs: dict[str, str],
    *,
    bucket: int = 300,
    draws: int = 50,
    seed: int = 0,
) -> dict[str, Any]:
    """Smallest distortion multiplier k with >=80% flag rate per metric."""
    rng = random.Random(seed)
    k_grid = [1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0]
    rows: dict[str, float | None] = {}
    for m in forensics.METRICS:
        if m.one_sided:
            continue
        k80: float | None = None
        for k in k_grid:
            flags = 0
            for _ in range(draws):
                text = contiguous_slice_words(refs, bucket, rng)
                if len(_WORD.findall(text)) < forensics.MIN_PASSAGE_WORDS:
                    continue
                bad = _distort_passage(text, m.id, k, rng)
                r = forensics.check_passage(bad, refs)
                if any(v["metric"] == m.id for v in r["violations"]):
                    flags += 1
            if flags / draws >= 0.80:
                k80 = k
                break
        rows[m.id] = k80
    return {"bucket": bucket, "k80": rows, "draws": draws}


if __name__ == "__main__":
    root = Path(__import__("os").environ.get("CURSOR_VOICE_ROOT", "/tmp/swarm-d-zone-root"))
    refs = load_references(root)
    print("defect_a", defect_a_rates(refs))
    print("holdout_before", holdout_fp_rates(refs, legacy=True, draws=400))
    print("holdout_after", holdout_fp_rates(refs, legacy=False, draws=400))
    print("power_k80", power_k80_table(refs, draws=40))