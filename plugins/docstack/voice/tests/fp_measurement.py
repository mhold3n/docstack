"""False-positive and power measurement for forensic zone resolution table.

Agent note. Hold-out validation builds empirical zones from one reference half
only, then tests contiguous slices of the other half at fixed word targets.
Power measurement applies controlled metric distortions and reports the smallest
multiplier k that flags at least 80% of draws (k80). The ``--write`` mode emits
``voice/lib/zone_resolution.json`` consumed by forensics v5 at check time.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

LIB = Path(__file__).resolve().parents[1] / "lib"
sys.path.insert(0, str(LIB))

import forensics  # noqa: E402

_WORD = re.compile(r"[A-Za-z0-9]+")

RESOLUTION_BUCKETS: tuple[int, ...] = (150, 300, 600)
DEFAULT_FP_DRAWS = 400
DEFAULT_POWER_DRAWS = 200
DEFAULT_SEED = 0
FP_FLAGGABLE_MAX = 0.03
K80_FLAGGABLE_MAX = 3.0

ZONE_RESOLUTION_PATH = LIB / "zone_resolution.json"

# Metrics whose resolution is measured; G1 zero-bound person/question are excluded.
STATISTICAL_METRIC_IDS: tuple[str, ...] = tuple(
    m.id
    for m in forensics.METRICS
    if m.id not in forensics.G1_ALWAYS_FLAGGABLE
) + ("sentence_length_dispersion", "deictic_rate")


def load_references(root: Path) -> dict[str, str]:
    active = root / "references" / "active"
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(active.glob("*.md"))}


def reference_corpus_sha256(refs: dict[str, str]) -> str:
    """SHA-256 of sorted reference bodies (filename then text, newline-separated)."""
    payload = "\n".join(f"{name}\0{refs[name]}" for name in sorted(refs)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def regenerate_command() -> str:
    """Shell command other agents should print when resolution data is stale."""
    return (
        "cd plugins/docstack && CURSOR_VOICE_ROOT=${CURSOR_VOICE_ROOT:-/tmp/swarm-d-zone-root} "
        "/Users/maxholden/.cursor/voice/.venv/bin/python -m voice.tests.fp_measurement --write"
    )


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
    power_measure: bool = False,
    word_targets: tuple[int, ...] = RESOLUTION_BUCKETS,
) -> dict[str, Any]:
    """Alternating-section holdout: zone from train half, slices from test half."""
    rng = random.Random(seed)
    per_metric: dict[str, int] = defaultdict(int)
    any_flags = 0
    total = 0
    per_bucket_metric: dict[int, dict[str, int]] = {
        b: defaultdict(int) for b in word_targets
    }
    per_bucket_total: dict[int, int] = {b: 0 for b in word_targets}
    for name, body in refs.items():
        fit, test = _section_halves(body)
        for reverse in (False, True):
            train = _refs_with_half(
                refs, name, use_test_half=True if reverse else False
            )
            hold_body = test if not reverse else fit
            for wt in word_targets:
                per_draw = max(1, draws // (len(refs) * len(word_targets) * 2))
                for _ in range(per_draw):
                    total += 1
                    per_bucket_total[wt] += 1
                    text = contiguous_slice_words({name: hold_body}, wt, rng)
                    if len(_WORD.findall(text)) < forensics.MIN_PASSAGE_WORDS:
                        continue
                    if legacy:
                        r = forensics.check_passage_legacy(text, train)
                    elif power_measure:
                        r = forensics.check_passage_for_power(text, train)
                    else:
                        r = forensics.check_passage(text, train, root=None)
                    flagged_metrics = {v["metric"] for v in r["violations"]}
                    for mid in flagged_metrics:
                        per_metric[mid] += 1
                        per_bucket_metric[wt][mid] += 1
                    if r["violations"]:
                        any_flags += 1
    per_metric_rates = {
        mid: per_metric[mid] / max(total, 1) for mid in per_metric
    }
    per_bucket_rates: dict[str, dict[str, float]] = {}
    for b in word_targets:
        denom = max(per_bucket_total[b], 1)
        per_bucket_rates[str(b)] = {
            mid: per_bucket_metric[b][mid] / denom for mid in per_bucket_metric[b]
        }
    return {
        "any_fp_rate": any_flags / max(total, 1),
        "any_flags": any_flags,
        "draws": total,
        "per_metric": dict(per_metric),
        "per_metric_rates": per_metric_rates,
        "per_bucket_fp_rates": per_bucket_rates,
        "per_bucket_draws": per_bucket_total,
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
    if metric_id == "fragment_share":
        frag = "Value holds. " * max(1, int(k * 2))
        return frag + text
    if metric_id == "deictic_rate":
        insert = " This here and those there show the same place."
        return text + insert * max(1, int(k))
    if metric_id == "sentence_length_dispersion":
        uniform = " ".join(["Word"] * 20) + ". "
        return uniform * max(3, int(k * 5)) + text
    return text


def power_k80_table(
    refs: dict[str, str],
    *,
    bucket: int = 300,
    draws: int = DEFAULT_POWER_DRAWS,
    seed: int = 0,
    metric_ids: tuple[str, ...] = STATISTICAL_METRIC_IDS,
) -> dict[str, Any]:
    """Smallest distortion multiplier k with >=80% flag rate per metric at bucket."""
    rng = random.Random(seed + bucket)
    k_grid = [1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0]
    rows: dict[str, float | None] = {}
    attempts = 0
    for metric_id in metric_ids:
        k80: float | None = None
        for k in k_grid:
            flags = 0
            tries = 0
            for _ in range(draws):
                text = contiguous_slice_words(refs, bucket, rng)
                if len(_WORD.findall(text)) < forensics.MIN_PASSAGE_WORDS:
                    continue
                tries += 1
                bad = _distort_passage(text, metric_id, k, rng)
                r = forensics.check_passage_for_power(bad, refs)
                if any(v["metric"] == metric_id for v in r["violations"]):
                    flags += 1
            attempts = max(attempts, tries)
            if tries > 0 and flags / tries >= 0.80:
                k80 = k
                break
        rows[metric_id] = k80
    return {"bucket": bucket, "k80": rows, "draws": attempts or draws}


def build_resolution_table(
    refs: dict[str, str],
    *,
    fp_draws: int = DEFAULT_FP_DRAWS,
    power_draws: int = DEFAULT_POWER_DRAWS,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    """Assemble the full zone_resolution document for the given reference corpus."""
    corpus_hash = reference_corpus_sha256(refs)
    holdout = holdout_fp_rates(
        refs, draws=fp_draws, seed=seed, legacy=False, power_measure=True
    )
    power_by_bucket = {
        bucket: power_k80_table(
            refs, bucket=bucket, draws=power_draws, seed=seed
        )
        for bucket in RESOLUTION_BUCKETS
    }
    metrics_out: dict[str, dict[str, Any]] = {}
    for metric_id in STATISTICAL_METRIC_IDS:
        per_bucket: dict[str, Any] = {}
        for bucket in RESOLUTION_BUCKETS:
            fp_rates = holdout["per_bucket_fp_rates"].get(str(bucket), {})
            fp_rate = fp_rates.get(metric_id, 0.0)
            power = power_by_bucket[bucket]
            k80 = power["k80"].get(metric_id)
            flaggable = (
                fp_rate <= FP_FLAGGABLE_MAX
                and k80 is not None
                and k80 <= K80_FLAGGABLE_MAX
            )
            per_bucket[str(bucket)] = {
                "holdout_fp_rate": round(fp_rate, 6),
                "k80": k80,
                "draws_fp": holdout["per_bucket_draws"].get(bucket, 0),
                "draws_power": power["draws"],
                "flaggable": flaggable,
            }
        metrics_out[metric_id] = per_bucket
    return {
        "_doc": (
            "Measured forensic metric resolution for two reference reports. "
            "A metric is flaggable at a word-length bucket only when hold-out "
            f"false-positive rate <= {FP_FLAGGABLE_MAX:.0%} and k80 <= {K80_FLAGGABLE_MAX}. "
            "Regenerate when reference files change."
        ),
        "forensics_resolution_version": 1,
        "seed": seed,
        "reference_corpus_sha256": corpus_hash,
        "regenerate_command": regenerate_command(),
        "buckets": list(RESOLUTION_BUCKETS),
        "thresholds": {"holdout_fp_max": FP_FLAGGABLE_MAX, "k80_max": K80_FLAGGABLE_MAX},
        "metrics": metrics_out,
    }


def write_resolution_table(
    refs: dict[str, str],
    path: Path = ZONE_RESOLUTION_PATH,
    **kwargs: Any,
) -> dict[str, Any]:
    """Compute and write zone_resolution.json; returns the document."""
    doc = build_resolution_table(refs, **kwargs)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return doc


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description="Forensic zone FP/power measurement")
  parser.add_argument("--write", action="store_true", help="Write voice/lib/zone_resolution.json")
  parser.add_argument("--draws-fp", type=int, default=DEFAULT_FP_DRAWS)
  parser.add_argument("--draws-power", type=int, default=DEFAULT_POWER_DRAWS)
  parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
  args = parser.parse_args(argv)
  root = Path(__import__("os").environ.get("CURSOR_VOICE_ROOT", "/tmp/swarm-d-zone-root"))
  refs = load_references(root)
  if args.write:
      doc = write_resolution_table(refs, fp_draws=args.draws_fp, power_draws=args.draws_power, seed=args.seed)
      print(f"wrote {ZONE_RESOLUTION_PATH} corpus={doc['reference_corpus_sha256'][:16]}…")
      return 0
  print("defect_a", defect_a_rates(refs))
  print("holdout_before", holdout_fp_rates(refs, legacy=True, draws=400))
  print("holdout_after", holdout_fp_rates(refs, legacy=False, draws=400))
  print("power_k80", power_k80_table(refs, draws=args.draws_power))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())