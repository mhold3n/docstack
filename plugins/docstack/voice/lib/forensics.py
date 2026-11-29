"""Forensic zone check: measure a passage against the two reference reports.

Agent note (intent). The voice MCP enforces the technical-writing rules
(R1 to R18, G1 to G5) from the forensic linguistic profile. This module measures
what can be scored without a model. It never calls a model.

Zone v5 compares a passage to scale-matched empirical ranges from two reference
reports only. With two references, overlapping sliding windows are strongly
dependent; effective independent window count is small. v5 therefore flags only
statistical metrics whose hold-out false-positive rate and distortion power (k80)
were measured as sufficient at the passage length bucket. Weaker metrics appear as
``weak_resolution`` or ``resolution_unmeasured`` notes in ``metrics`` and never in
``violations``. Nothing here is evidence of authorship or identity.

Passages shorter than MIN_PASSAGE_WORDS get status insufficient_reference_length.
Passages longer than the largest bucket are split into consecutive chunks; a
flaggable metric flags when the fraction of chunks outside the empirical range is
improbable under a binomial with p = the held-out window exceedance rate (no bound
widening). G1 zero-bound metrics (first/second person, question marks) are not
statistical and always flag on any occurrence. Sentence-length uniformity (R3) uses
the same resolution gate as rate/share metrics when measured.

Resolution data lives in ``zone_resolution.json`` beside this module; regenerate via
the command stored in that file when references change.

Public API: ``measure(text)``, ``derive_zone(reference_texts)``,
``check_passage(text, reference_texts, path, root=None)``.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

from variation import (  # noqa: E402 — sibling import under voice/lib on sys.path
    colloquial_evaluation_count,
    load_ledger_variants,
    under_variation,
    variant_rate,
)

FORENSICS_VERSION = "5"

# Reference comparison length buckets (words); nearest bucket is chosen per passage.
WINDOW_BUCKETS: tuple[int, ...] = (150, 300, 450, 600, 750)
RESOLUTION_BUCKETS: tuple[int, ...] = (150, 300, 600)
ZONE_RESOLUTION_PATH = Path(__file__).with_name("zone_resolution.json")

# G1 metrics with zero reference upper bound; never gated by resolution table.
G1_ALWAYS_FLAGGABLE: frozenset[str] = frozenset(
    {"first_second_person_per_1k", "question_marks_per_1k"}
)

MIN_PASSAGE_WORDS = 100
MAX_PASSAGE_SINGLE_CHUNK = max(WINDOW_BUCKETS)

# Binomial family-wise alpha for multi-chunk long-passage tests (one test per metric).
ALPHA = 0.01

FRAGMENT_MAX = 3
SHORT_MAX = 8
LONG_MIN = 30

GENRE_NOTE = (
    "Bounds come from a lab report and a damping report only; treat departures "
    "as stylistic signals, not identity evidence."
)

# Honorifics and abbreviations that must not end a sentence when followed by a name.
_ABBREV = re.compile(
    r"\b(?:"
    r"Eqns?|Figs?|Eq|Sec|Refs?|et al|e\.g|i\.e|vs|approx|cf|No|Dr|Mr|Mrs|Ms|Prof"
    r")\.",
    re.IGNORECASE,
)
_LABEL = re.compile(r"\b((?:Tables?|Figures?|Appendix|Section)\s+(?:\d+|[IVX]+))\.")
_LEAD_IN = re.compile(r"(?:where|here)\s*:?", re.IGNORECASE)
_PLACEHOLDER = "\u0000"
# ASCII and full-width sentence terminators.
_SPLIT = re.compile(
    r"(?<=[.!?。！？])[\"')\]]?\s*(?=[A-Z0-9(\[])"
)
_WORD = re.compile(r"[A-Za-z0-9]+(?:[\u2019'_./-][A-Za-z0-9]+)*")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_QUOTE_LINE = re.compile(r"^\s*>")

_DEICTIC = re.compile(
    r"\b(?:this|that|these|those|here|where|the same|the other|the last)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Sentence:
    text: str
    line: int
    words: int


def prose_sentences(text: str) -> list[Sentence]:
    """Split Markdown into prose sentences; skip code, headings, tables, quotes."""
    out: list[Sentence] = []
    in_code = False
    for lineno, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not stripped:
            continue
        if _QUOTE_LINE.match(raw):
            continue
        if stripped.startswith(("#", "|", "![")) or re.fullmatch(r"[-=_*\s]{3,}", stripped):
            continue
        line = _BULLET.sub("", raw)
        line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
        line = re.sub(r"(\*\*|__|`)", "", line).replace("*", "").strip()
        if not re.search(r"[A-Za-z]", line):
            continue
        line = _ABBREV.sub(lambda m: m.group(0).replace(".", _PLACEHOLDER), line)
        line = _LABEL.sub(lambda m: m.group(1) + _PLACEHOLDER, line)
        for part in _SPLIT.split(line):
            sent = part.replace(_PLACEHOLDER, ".").strip()
            if _LEAD_IN.fullmatch(sent):
                continue
            n = len(_WORD.findall(sent))
            if n:
                out.append(Sentence(sent, lineno, n))
    return out


_HEDGE = re.compile(r"\b(?:may|might|could|suggest(?:s|ed)?)\b", re.IGNORECASE)
_CONTRAST = re.compile(
    r"\b(?:rather than|conversely|in contrast|however|whereas|although|but|while)\b",
    re.IGNORECASE,
)
_RESTRICT = re.compile(
    r"\b(?:not|no|cannot|without|only|neither|nor)\b|n[\u2019']t\b", re.IGNORECASE
)
_DEMONSTRATIVE = re.compile(
    r"\b(?:this|that|these|those|the same|the other|the last)\b", re.IGNORECASE
)
_PERSON_I = re.compile(
    r"(?<!Appendix )(?<!Section )(?<!Part )(?<!Table )(?<!Figure )(?<!Step )"
    r"\bI(?:[\u2019']m|[\u2019']ve|[\u2019']d|[\u2019']ll)?\b"
)
_PERSON_OTHER = re.compile(r"\b(?:my|me|mine|you|your|yours)\b", re.IGNORECASE)

Hits = list[tuple[int, str]]


def _pattern_hits(sentences: list[Sentence], *patterns: re.Pattern[str]) -> Hits:
    hits: Hits = []
    for s in sentences:
        for pat in patterns:
            hits.extend([(s.line, s.text)] * len(pat.findall(s.text)))
    return hits


def _length_hits(sentences: list[Sentence], pred: Callable[[int], bool]) -> Hits:
    return [(s.line, s.text) for s in sentences if pred(s.words)]


@dataclass(frozen=True)
class Metric:
    id: str
    rule: str
    kind: str
    unit: str
    hits: Callable[[list[Sentence]], Hits]
    above: str
    below: str
    one_sided: bool = False


METRICS: tuple[Metric, ...] = (
    Metric(
        "short_sentence_share", "R3", "share",
        f"share of sentences of {SHORT_MAX} words or fewer",
        lambda ss: _length_hits(ss, lambda n: n <= SHORT_MAX),
        "More short sentences than the references. Join fragments that restate a neighbour into the sentence they qualify.",
        "Fewer short sentences than the references. Add a short direct statement after a long one where a point must land.",
    ),
    Metric(
        "long_sentence_share", "R3", "share",
        f"share of sentences of {LONG_MIN} words or more",
        lambda ss: _length_hits(ss, lambda n: n >= LONG_MIN),
        "More very long sentences than the references. Split where a reader must reread, and keep each condition visible.",
        "Fewer long sentences than the references. Build at least one sentence by accretion, adding conditions one at a time.",
    ),
    Metric(
        "hedge_per_1k", "R4", "rate", "hedges per 1000 words",
        lambda ss: _pattern_hits(ss, _HEDGE),
        "More hedging than the references. Keep may, could, and suggest on unresolved mechanisms and state measured results flatly.",
        "Less hedging than the references. Hedge any mechanism that has not been tested.",
    ),
    Metric(
        "contrast_per_1k", "R5", "rate", "contrast markers per 1000 words",
        lambda ss: _pattern_hits(ss, _CONTRAST),
        "More contrast markers than the references. Keep a contrast only where it carries a distinction a reader could overlook.",
        "Fewer contrast markers than the references. State the distinction as X rather than Y, or X under condition Y.",
    ),
    Metric(
        "restriction_per_1k", "R6", "rate", "restriction words per 1000 words",
        lambda ss: _pattern_hits(ss, _RESTRICT),
        "More restriction wording than the references. State each restriction once where the procedure changes.",
        "Fewer restrictions than the references. State what the method excludes and what the analysis does not establish.",
    ),
    Metric(
        "demonstrative_per_1k", "R9", "rate", "demonstratives per 1000 words",
        lambda ss: _pattern_hits(ss, _DEMONSTRATIVE),
        "More demonstratives than the references. Name the equation, table, or figure instead of pointing at it.",
        "Fewer demonstratives than the references. Refer back with the same, the other, or this where the antecedent is adjacent.",
    ),
    Metric(
        "first_second_person_per_1k", "G1", "rate", "I or you words per 1000 words",
        lambda ss: _pattern_hits(ss, _PERSON_I, _PERSON_OTHER),
        "First or second person appears. Report prose uses the study, the engineer, or the researchers as subject.",
        "", one_sided=True,
    ),
    Metric(
        "question_marks_per_1k", "G1", "rate", "question marks per 1000 words",
        lambda ss: _pattern_hits(ss, re.compile(r"\?")),
        "A question mark appears. State the point, or the open question as a declarative with its condition.",
        "", one_sided=True,
    ),
    Metric(
        "fragment_share", "G1", "share",
        f"share of sentences of {FRAGMENT_MAX} words or fewer",
        lambda ss: _length_hits(ss, lambda n: n <= FRAGMENT_MAX),
        "Fragments appear. Restore the full sentence with its subject and verb.",
        "", one_sided=True,
    ),
)

STATISTICAL_METRIC_IDS: frozenset[str] = frozenset(
    m.id for m in METRICS if m.id not in G1_ALWAYS_FLAGGABLE
) | frozenset({"sentence_length_dispersion", "deictic_rate"})

# Orthographic tail still uses Holm-style alpha share among descriptive tails.
HOLM_COUNT = 1


def reference_corpus_sha256(reference_texts: dict[str, str]) -> str:
    """SHA-256 of sorted reference bodies (filename then text, newline-separated)."""
    payload = "\n".join(
        f"{name}\0{reference_texts[name]}" for name in sorted(reference_texts)
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _resolution_bucket(word_count: int) -> int:
    """Nearest resolution bucket for flaggability lookup (150, 300, 600)."""
    return min(RESOLUTION_BUCKETS, key=lambda b: abs(b - word_count))


@dataclass(frozen=True)
class ResolutionState:
    """Loaded resolution table and whether it matches the active references."""

    status: Literal["ok", "stale", "missing"]
    table: dict[str, Any] | None
    regenerate_command: str
    corpus_hash: str
    flaggable_by_bucket: dict[int, frozenset[str]]


def _default_regenerate_command() -> str:
    return (
        "cd plugins/docstack && CURSOR_VOICE_ROOT=${CURSOR_VOICE_ROOT:-/tmp/swarm-d-zone-root} "
        "/Users/maxholden/.cursor/voice/.venv/bin/python -m voice.tests.fp_measurement --write"
    )


def load_resolution_state(reference_texts: dict[str, str]) -> ResolutionState:
    """Read zone_resolution.json and verify corpus hash against reference_texts."""
    corpus_hash = reference_corpus_sha256(reference_texts)
    regen = _default_regenerate_command()
    if not ZONE_RESOLUTION_PATH.is_file():
        return ResolutionState("missing", None, regen, corpus_hash, {})
    try:
        table = json.loads(ZONE_RESOLUTION_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return ResolutionState("missing", None, regen, corpus_hash, {})
    regen = str(table.get("regenerate_command", regen))
    if table.get("reference_corpus_sha256") != corpus_hash:
        return ResolutionState("stale", table, regen, corpus_hash, {})
    flaggable: dict[int, frozenset[str]] = {}
    metrics = table.get("metrics", {})
    for bucket in RESOLUTION_BUCKETS:
        live: set[str] = set(G1_ALWAYS_FLAGGABLE)
        for mid in STATISTICAL_METRIC_IDS:
            row = metrics.get(mid, {}).get(str(bucket), {})
            if row.get("flaggable"):
                live.add(mid)
        flaggable[bucket] = frozenset(live)
    return ResolutionState("ok", table, regen, corpus_hash, flaggable)


def _metric_resolution_row(
    resolution: ResolutionState, metric_id: str, bucket: int
) -> dict[str, Any] | None:
    if resolution.table is None:
        return None
    return resolution.table.get("metrics", {}).get(metric_id, {}).get(str(bucket))


def _metric_may_flag(
    metric_id: str,
    resolution: ResolutionState,
    res_bucket: int,
    *,
    power_measure: bool,
) -> bool:
    """Whether a statistical metric may enter violations (power mode bypasses gating)."""
    if metric_id in G1_ALWAYS_FLAGGABLE:
        return True
    if metric_id not in STATISTICAL_METRIC_IDS:
        return True
    if power_measure:
        return True
    if resolution.status != "ok":
        return False
    return metric_id in resolution.flaggable_by_bucket.get(res_bucket, frozenset())


def poisson_sf(k: int, lam: float) -> float:
    if k <= 0:
        return 1.0
    if lam <= 0:
        return 0.0
    cdf = sum(
        math.exp(-lam + i * math.log(lam) - math.lgamma(i + 1)) for i in range(k)
    )
    return max(0.0, 1.0 - cdf)


def poisson_cdf(k: int, lam: float) -> float:
    if lam <= 0:
        return 1.0
    return min(
        1.0,
        sum(math.exp(-lam + i * math.log(lam) - math.lgamma(i + 1)) for i in range(k + 1)),
    )


def _binom_pmf(i: int, n: int, p: float) -> float:
    if p <= 0.0:
        return 1.0 if i == 0 else 0.0
    if p >= 1.0:
        return 1.0 if i == n else 0.0
    log_c = math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
    return math.exp(log_c + i * math.log(p) + (n - i) * math.log(1.0 - p))


def binom_sf(k: int, n: int, p: float) -> float:
    if k <= 0:
        return 1.0
    return min(1.0, sum(_binom_pmf(i, n, p) for i in range(k, n + 1)))


def binom_cdf(k: int, n: int, p: float) -> float:
    return min(1.0, sum(_binom_pmf(i, n, p) for i in range(0, min(k, n) + 1)))


def _nb_pmf(i: int, r: float, p: float) -> float:
    if r <= 0 or p <= 0 or p >= 1:
        return 0.0
    return math.exp(
        math.lgamma(i + r) - math.lgamma(r) - math.lgamma(i + 1) + r * math.log(p) + i * math.log(1 - p)
    )


def negbin_sf(k: int, mean: float, phi: float) -> float:
    """P(X >= k) for NB with mean and Var = phi*mean (phi>=1). Poisson when phi~1."""
    if k <= 0:
        return 1.0
    if mean <= 0:
        return 0.0
    if phi < 1.05:
        return poisson_sf(k, mean)
    var = phi * mean
    r = mean * mean / max(var - mean, 1e-9)
    p = r / (r + mean)
    return min(1.0, sum(_nb_pmf(i, r, p) for i in range(k, k + 500)))


def negbin_cdf(k: int, mean: float, phi: float) -> float:
    if mean <= 0:
        return 1.0
    if phi < 1.05:
        return poisson_cdf(k, mean)
    var = phi * mean
    r = mean * mean / max(var - mean, 1e-9)
    p = r / (r + mean)
    return min(1.0, sum(_nb_pmf(i, r, p) for i in range(0, min(k, 5000) + 1)))


def _betabin_sf(k: int, n: int, p: float, phi: float) -> float:
    """Upper tail with beta-binomial overdispersion (phi = var/mean ratio on p(1-p)n)."""
    if k <= 0:
        return 1.0
    if phi < 1.05 or n <= 0:
        return binom_sf(k, n, p)
    var = phi * p * (1 - p) / n if n else p * (1 - p)
    if var <= p * (1 - p) / (n + 1):
        return binom_sf(k, n, p)
    s = p * (1 - p) / var - 1.0
    if s <= 0:
        return binom_sf(k, n, p)
    alpha = p * s
    beta = (1 - p) * s
    total = 0.0
    for i in range(k, n + 1):
        log_c = math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
        log_b = (
            math.lgamma(i + alpha)
            + math.lgamma(n - i + beta)
            - math.lgamma(n + alpha + beta)
            - math.lgamma(alpha)
            - math.lgamma(beta)
        )
        total += math.exp(log_c + log_b)
    return min(1.0, total)


def _betabin_cdf(k: int, n: int, p: float, phi: float) -> float:
    if phi < 1.05 or n <= 0:
        return binom_cdf(k, n, p)
    return 1.0 - _betabin_sf(k + 1, n, p, phi) if k < n else 1.0


def reference_windows(text: str) -> list[str]:
    """Split a reference into section (##) and paragraph windows (v3 helper; legacy tooling)."""
    windows: list[str] = []
    current: list[str] = []
    for raw in text.splitlines():
        if raw.strip().startswith("## "):
            if current:
                windows.append("\n".join(current))
                current = []
        current.append(raw)
    if current:
        windows.append("\n".join(current))
    expanded: list[str] = []
    for block in windows:
        paras = re.split(r"\n\s*\n", block)
        for para in paras:
            if re.search(r"[A-Za-z]", para) and len(_WORD.findall(para)) >= 20:
                expanded.append(para)
        if len(_WORD.findall(block)) >= 20:
            expanded.append(block)
    seen: set[str] = set()
    uniq: list[str] = []
    for w in expanded:
        key = w.strip()
        if key in seen:
            continue
        seen.add(key)
        uniq.append(w)
    if not uniq:
        uniq = [text]
    return uniq


def _percentile(vals: list[float], q: float) -> float:
    if not vals:
        return 0.0
    ordered = sorted(vals)
    if len(ordered) == 1:
        return ordered[0]
    pos = q * (len(ordered) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(ordered) - 1)
    frac = pos - lo
    return ordered[lo] * (1 - frac) + ordered[hi] * frac


def _nearest_bucket(word_count: int) -> int:
    """Pick the WINDOW_BUCKETS entry closest to passage length."""
    return min(WINDOW_BUCKETS, key=lambda b: abs(b - word_count))


def sliding_word_windows(text: str, target_words: int) -> list[str]:
    """Sentence-aligned sliding windows of approximately target_words prose words."""
    sentences = prose_sentences(text)
    if not sentences:
        return []
    min_words = max(40, target_words // 3)
    out: list[str] = []
    for start in range(len(sentences)):
        parts: list[str] = []
        words = 0
        idx = start
        while idx < len(sentences) and words < target_words:
            parts.append(sentences[idx].text)
            words += sentences[idx].words
            idx += 1
        if words >= min_words:
            out.append(" ".join(parts))
    return out


def _reference_word_total(reference_texts: dict[str, str]) -> int:
    return sum(len(_WORD.findall(body)) for body in reference_texts.values())


def _section_halves(body: str) -> tuple[str, str]:
    """Split a reference on ## sections into first/second half (or line mid)."""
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
        mid = max(1, len(lines) // 2)
        return ("\n".join(lines[:mid]), "\n".join(lines[mid:]))
    mid = len(sections) // 2
    return (
        "\n".join("\n".join(s) for s in sections[:mid]),
        "\n".join("\n".join(s) for s in sections[mid:]),
    )


def _window_values_at_bucket(
    reference_texts: dict[str, str],
    bucket: int,
) -> tuple[dict[str, list[float]], dict[str, list[float]], list[float], int]:
    """Collect per-metric values from sliding windows; return CV and deictic lists too."""
    per_metric: dict[str, list[float]] = {m.id: [] for m in METRICS}
    cv_values: list[float] = []
    deictic_values: list[float] = []
    window_n = 0
    per_ref: dict[str, list[int]] = {}
    for name, body in reference_texts.items():
        wins = sliding_word_windows(body, bucket)
        per_ref[name] = [len(wins)]
        for w in wins:
            window_n += 1
            wm = measure(w)
            for m in METRICS:
                per_metric[m.id].append(wm["metrics"][m.id]["value"])
            extra = wm["_extra"]
            if wm["sentences"] >= 3 and extra["sentence_length_cv"] > 0:
                cv_values.append(extra["sentence_length_cv"])
            if wm["words"] >= 30:
                deictic_values.append(extra["deictic_per_1k"])
    return per_metric, {"cv": cv_values, "deictic": deictic_values}, per_metric.get("short_sentence_share", []), window_n


def _iqr(vals: list[float]) -> float:
    if len(vals) < 2:
        return max(abs(vals[0]) * 0.25, 0.01) if vals else 0.01
    q1 = _percentile(vals, 0.25)
    q3 = _percentile(vals, 0.75)
    return max(q3 - q1, 1e-6)


def _empirical_bounds(values: list[float]) -> tuple[float, float]:
    if not values:
        return (0.0, 0.0)
    return (min(values), max(values))


def _holdout_exceedance_rates(
    reference_texts: dict[str, str],
    bucket: int,
) -> dict[str, float]:
    """Per-metric fraction of held-out windows outside zone built on the other half."""
    tallies = {m.id: {"outside": 0, "total": 0} for m in METRICS}
    for name, body in reference_texts.items():
        fit, test = _section_halves(body)
        fit_refs = {k: (fit if k == name else v) for k, v in reference_texts.items()}
        per_fit, _, _, _ = _window_values_at_bucket(fit_refs, bucket)
        bounds = {m.id: _empirical_bounds(per_fit[m.id]) for m in METRICS}
        for w in sliding_word_windows(test, bucket):
            wm = measure(w)
            for m in METRICS:
                tallies[m.id]["total"] += 1
                val = wm["metrics"][m.id]["value"]
                lo, hi = bounds[m.id]
                if val < lo or val > hi:
                    tallies[m.id]["outside"] += 1
    rates: dict[str, float] = {}
    for m in METRICS:
        t = tallies[m.id]["total"]
        if t == 0:
            rates[m.id] = 0.03
        else:
            rates[m.id] = max(tallies[m.id]["outside"] / t, 1.0 / (t + 1))
    return rates


def _refs_fingerprint(reference_texts: dict[str, str]) -> tuple[tuple[str, int, int], ...]:
    return tuple(sorted((k, len(v), hash(v)) for k, v in reference_texts.items()))


_ZONE_BUILD_CACHE: dict[tuple[tuple[tuple[str, int, int], ...], int], dict[str, Any]] = {}


def build_bucket_zone(
    reference_texts: dict[str, str],
    bucket: int,
) -> dict[str, Any]:
    """Empirical [min,max] zone at bucket length and calibration metadata."""
    if len(reference_texts) < 2:
        raise ValueError(
            f"zone needs at least 2 reference reports, found {len(reference_texts)}"
        )
    cache_key = (_refs_fingerprint(reference_texts), bucket)
    cached = _ZONE_BUILD_CACHE.get(cache_key)
    if cached is not None:
        return cached
    per_metric, extra, _, window_n = _window_values_at_bucket(reference_texts, bucket)
    ref_words = _reference_word_total(reference_texts)
    effective_n = max(1, int(ref_words / max(bucket, 1)))
    zone: dict[str, Any] = {}
    exceedance = _holdout_exceedance_rates(reference_texts, bucket)
    weak: set[str] = set()
    per_ref_whole = {name: measure(body) for name, body in reference_texts.items()}
    for m in METRICS:
        vals = per_metric[m.id]
        low, high = _empirical_bounds(vals)
        whole = {name: per_ref_whole[name]["metrics"][m.id]["value"] for name in per_ref_whole}
        low_name = min(whole, key=lambda k: whole[k])
        high_name = max(whole, key=lambda k: whole[k])
        median = statistics.median(vals) if vals else 0.0
        iqr = _iqr(vals)
        zone[m.id] = {
            "low": low,
            "high": high,
            "low_ref": low_name,
            "high_ref": high_name,
            "per_reference": whole,
            "window_n": len(vals),
            "effective_n": effective_n,
            "iqr": iqr,
            "median": median,
            "exceedance_p": exceedance[m.id],
            "weak_resolution": m.id in weak,
        }
    cv_vals = extra["cv"]
    deictic_vals = extra["deictic"]
    cv_low, cv_high = _empirical_bounds(cv_vals)
    d_low, d_high = _empirical_bounds(deictic_vals)
    zone["_variation"] = {
        "sentence_length_cv_low": cv_low,
        "sentence_length_cv_high": cv_high,
        "deictic_low": d_low,
        "deictic_high": d_high,
        "deictic_values_n": len(deictic_vals),
        "cv_values_n": len(cv_vals),
    }
    window_counts: dict[str, int] = {str(bucket): window_n}
    for b in WINDOW_BUCKETS:
        if str(b) not in window_counts:
            window_counts[str(b)] = sum(
                len(sliding_word_windows(body, b)) for body in reference_texts.values()
            )
    built = {
        "metrics": zone,
        "exceedance": exceedance,
        "weak_metrics": weak,
        "window_counts": window_counts,
        "bucket": bucket,
        "effective_n": effective_n,
        "window_n": window_n,
    }
    _ZONE_BUILD_CACHE[cache_key] = built
    return built


def _derive_zone_full(
    reference_texts: dict[str, str],
    *,
    windows_by_ref: dict[str, list[str]] | None = None,
    bucket: int | None = None,
) -> dict[str, Any]:
    """v4 empirical zone at default or specified bucket (ignores v3 windows_by_ref)."""
    _ = windows_by_ref
    b = bucket if bucket is not None else 450
    return build_bucket_zone(reference_texts, b)


def derive_zone(
    reference_texts: dict[str, str],
    *,
    windows_by_ref: dict[str, list[str]] | None = None,
    bucket: int | None = None,
) -> dict[str, dict[str, Any]]:
    """Per-metric empirical intervals at the chosen word-length bucket."""
    full = _derive_zone_full(reference_texts, windows_by_ref=windows_by_ref, bucket=bucket)
    out: dict[str, Any] = {k: v for k, v in full["metrics"].items() if not k.startswith("_")}
    out["_variation"] = full["metrics"].get("_variation", {})
    return out


def derive_zone_legacy(reference_texts: dict[str, str]) -> dict[str, dict[str, Any]]:
    """v2 zone: [min,max] of whole-document values only (for before/after FP studies)."""
    if len(reference_texts) < 2:
        raise ValueError("zone needs at least 2 reference reports")
    per_ref = {name: measure(body) for name, body in reference_texts.items()}
    zone: dict[str, Any] = {}
    for m in METRICS:
        vals = {name: per_ref[name]["metrics"][m.id]["value"] for name in per_ref}
        low_name = min(vals, key=lambda k: vals[k])
        high_name = max(vals, key=lambda k: vals[k])
        zone[m.id] = {
            "low": vals[low_name],
            "high": vals[high_name],
            "low_ref": low_name,
            "high_ref": high_name,
            "per_reference": vals,
        }
    return zone


def measure(text: str) -> dict[str, Any]:
    sentences = prose_sentences(text)
    words = sum(s.words for s in sentences)
    out: dict[str, Any] = {}
    for m in METRICS:
        hits = m.hits(sentences)
        denom = len(sentences) if m.kind == "share" else words / 1000.0
        out[m.id] = {
            "count": len(hits),
            "value": (len(hits) / denom) if denom else 0.0,
            "hits": hits,
        }
    lengths = [s.words for s in sentences if s.words]
    cv = (
        (statistics.pstdev(lengths) / statistics.mean(lengths))
        if len(lengths) >= 2 and statistics.mean(lengths) > 0
        else 0.0
    )
    deictic_hits = _pattern_hits(sentences, _DEICTIC)
    deictic_rate = (len(deictic_hits) / (words / 1000.0)) if words else 0.0
    extra = {
        "sentence_length_cv": cv,
        "deictic_per_1k": deictic_rate,
        "deictic_hits": deictic_hits,
        "lengths": lengths,
    }
    return {"words": words, "sentences": len(sentences), "metrics": out, "_extra": extra}


def _fmt(x: float) -> str:
    return f"{x:.3f}".rstrip("0").rstrip(".") if x else "0"


def _outside_distance(value: float, low: float, high: float, iqr: float) -> tuple[str, float, float]:
    """Return (side, distance_in_iqr, nearest_boundary)."""
    if value > high:
        return ("above", (value - high) / iqr, high)
    if value < low:
        return ("below", (low - value) / iqr, low)
    return ("", 0.0, value)


def _consecutive_chunks(text: str, chunk_words: int) -> list[str]:
    """Non-overlapping sentence-aligned chunks of about chunk_words."""
    sentences = prose_sentences(text)
    chunks: list[str] = []
    parts: list[str] = []
    words = 0
    for s in sentences:
        parts.append(s.text)
        words += s.words
        if words >= chunk_words:
            chunks.append(" ".join(parts))
            parts = []
            words = 0
    if parts and words >= chunk_words // 2:
        chunks.append(" ".join(parts))
    return chunks if chunks else [" ".join(s.text for s in sentences)]


def _variant_count_in_passage(text: str, variants: list[dict[str, str]]) -> int:
    total = 0
    for row in variants:
        pat = re.compile(rf"(?<!\w){re.escape(row['variant'])}(?!\w)", re.IGNORECASE)
        total += len(pat.findall(text))
    return total


def check_passage_for_power(
    text: str,
    reference_texts: dict[str, str],
    path: str = "<stdin>",
    root: str | None = None,
) -> dict[str, Any]:
    """Passage check without resolution gating (for measuring FP and k80 only)."""
    return _check_passage_impl(
        text, reference_texts, path, root, power_measure=True
    )


def check_passage(
    text: str,
    reference_texts: dict[str, str],
    path: str = "<stdin>",
    root: str | None = None,
) -> dict[str, Any]:
    return _check_passage_impl(
        text, reference_texts, path, root, power_measure=False
    )


def _resolution_note_fields(
    resolution: ResolutionState,
    metric_id: str,
    res_bucket: int,
) -> dict[str, Any]:
    """Resolution metadata attached to each zone.metrics row."""
    if metric_id in G1_ALWAYS_FLAGGABLE:
        return {"resolution": "flaggable"}
    row = _metric_resolution_row(resolution, metric_id, res_bucket)
    if resolution.status != "ok":
        return {"resolution": "unmeasured"}
    if row and row.get("flaggable"):
        return {
            "resolution": "flaggable",
            "measured_holdout_fp": row.get("holdout_fp_rate"),
            "measured_k80": row.get("k80"),
        }
    return {
        "resolution": "weak",
        "measured_holdout_fp": row.get("holdout_fp_rate") if row else None,
        "measured_k80": row.get("k80") if row else None,
        "note": (
            "Hold-out false-positive rate or k80 exceeds resolution thresholds; not flagged."
        ),
    }


def _check_passage_impl(
    text: str,
    reference_texts: dict[str, str],
    path: str,
    root: str | None,
    *,
    power_measure: bool,
) -> dict[str, Any]:
    got = measure(text)
    words = got["words"]
    bucket = _nearest_bucket(words)
    res_bucket = _resolution_bucket(words)
    resolution = load_resolution_state(reference_texts)
    derived = build_bucket_zone(reference_texts, bucket)
    zone = derived["metrics"]
    total_lines = max(1, len(text.splitlines()))
    colloquial = colloquial_evaluation_count(text)

    too_short = words < MIN_PASSAGE_WORDS

    chunk_texts = _consecutive_chunks(text, bucket) if words > MAX_PASSAGE_SINGLE_CHUNK else [text]
    use_chunks = words > MAX_PASSAGE_SINGLE_CHUNK and len(chunk_texts) >= 3
    violations: list[dict[str, Any]] = []
    table: list[dict[str, Any]] = []
    zero_bound: list[tuple[Metric, Hits, float, dict[str, Any]]] = []

    for m in METRICS:
        z = zone[m.id]
        if too_short and not m.one_sided:
            meas = got["metrics"][m.id]
            table.append(
                {
                    "metric": m.id,
                    "rule": m.rule,
                    "unit": m.unit,
                    "passage": meas["value"],
                    "count": meas["count"],
                    "zone": [z["low"], z["high"]],
                    "per_reference": z["per_reference"],
                    "p_value": None,
                    "status": "insufficient_reference_length",
                    "bucket": bucket,
                    "effective_window_n": z["effective_n"],
                }
            )
            continue
        if (
            not power_measure
            and m.id in STATISTICAL_METRIC_IDS
            and resolution.status != "ok"
        ):
            meas = got["metrics"][m.id]
            row = {
                "metric": m.id,
                "rule": m.rule,
                "unit": m.unit,
                "passage": meas["value"],
                "count": meas["count"],
                "zone": [z["low"], z["high"]],
                "per_reference": z["per_reference"],
                "p_value": None,
                "status": "resolution_unmeasured",
                "bucket": bucket,
                "effective_window_n": z["effective_n"],
                "exceedance_p": z["exceedance_p"],
                **_resolution_note_fields(resolution, m.id, res_bucket),
            }
            table.append(row)
            continue

        if (
            not power_measure
            and m.id in STATISTICAL_METRIC_IDS
            and not _metric_may_flag(m.id, resolution, res_bucket, power_measure=False)
        ):
            meas = got["metrics"][m.id]
            outside = (
                meas["value"] > z["high"]
                or (meas["value"] < z["low"] and not m.one_sided)
                or (z["high"] == 0.0 and m.one_sided and meas["count"] > 0)
            )
            table.append(
                {
                    "metric": m.id,
                    "rule": m.rule,
                    "unit": m.unit,
                    "passage": meas["value"],
                    "count": meas["count"],
                    "zone": [z["low"], z["high"]],
                    "per_reference": z["per_reference"],
                    "p_value": None,
                    "status": "weak_resolution" if outside else "in_zone",
                    "bucket": bucket,
                    "effective_window_n": z["effective_n"],
                    "exceedance_p": z["exceedance_p"],
                    **_resolution_note_fields(resolution, m.id, res_bucket),
                }
            )
            continue

        if use_chunks and not m.one_sided:
            chunk_outside = 0
            chunk_vals: list[float] = []
            for ch in chunk_texts:
                cm = measure(ch)
                val = cm["metrics"][m.id]["value"]
                chunk_vals.append(val)
                if val < z["low"] or val > z["high"]:
                    chunk_outside += 1
            k = len(chunk_texts)
            p_ex = z["exceedance_p"]
            p_binom = binom_sf(chunk_outside, k, p_ex) if k > 0 else 1.0
            agg_val = statistics.mean(chunk_vals) if chunk_vals else 0.0
            side, iqr_dist, nearest = _outside_distance(
                agg_val, z["low"], z["high"], z["iqr"]
            )
            status = "in_zone"
            if chunk_outside > 0 and p_binom <= ALPHA:
                status = "outside_observed_range"
            elif chunk_outside > 0:
                status = "outside_but_within_sampling_noise"
            meas = got["metrics"][m.id]
            table.append(
                {
                    "metric": m.id,
                    "rule": m.rule,
                    "unit": m.unit,
                    "passage": meas["value"],
                    "count": meas["count"],
                    "zone": [z["low"], z["high"]],
                    "per_reference": z["per_reference"],
                    "p_value": p_binom if chunk_outside else None,
                    "status": status,
                    "bucket": bucket,
                    "chunks_outside": chunk_outside,
                    "chunks_total": k,
                    "exceedance_p": p_ex,
                    "iqr_outside": iqr_dist if status == "outside_observed_range" else None,
                    "nearest_zone_value": nearest,
                    "effective_window_n": z["effective_n"],
                    **_resolution_note_fields(resolution, m.id, res_bucket),
                }
            )
            if status == "outside_observed_range" and _metric_may_flag(
                m.id, resolution, res_bucket, power_measure=power_measure
            ):
                direction = m.above if side == "above" or agg_val > z["high"] else m.below
                violations.append(
                    _violation_dict(
                        m, path, meas["hits"], meas["value"], z, direction,
                        p_binom, total_lines, bucket, iqr_dist, nearest,
                    )
                )
            continue

        meas = got["metrics"][m.id]
        count, value, hits = meas["count"], meas["value"], meas["hits"]
        status = "in_zone"
        p_value = None
        side, iqr_dist, nearest = _outside_distance(value, z["low"], z["high"], z["iqr"])

        if z["high"] == 0.0 and m.one_sided and count > 0:
            status = "above"
            p_value = 0.0
            zero_bound.append((m, hits, value, z))
        elif value > z["high"] or (value < z["low"] and not m.one_sided):
            status = "outside_observed_range"
            p_value = z["exceedance_p"]
        table.append(
            {
                "metric": m.id,
                "rule": m.rule,
                "unit": m.unit,
                "passage": value,
                "count": count,
                "zone": [z["low"], z["high"]],
                "per_reference": z["per_reference"],
                "p_value": p_value,
                "status": status,
                "bucket": bucket,
                "effective_window_n": z["effective_n"],
                "exceedance_p": z["exceedance_p"],
                "iqr_outside": iqr_dist if status == "outside_observed_range" else None,
                "nearest_zone_value": nearest if status == "outside_observed_range" else None,
                **_resolution_note_fields(resolution, m.id, res_bucket),
            }
        )
        if status == "outside_observed_range" and _metric_may_flag(
            m.id, resolution, res_bucket, power_measure=power_measure
        ):
            direction = m.above if value > z["high"] else m.below
            violations.append(
                _violation_dict(
                    m, path, hits, value, z, direction,
                    p_value or 0.0, total_lines, bucket, iqr_dist, nearest,
                )
            )

    extra = got["_extra"]
    cv = extra["sentence_length_cv"]
    vz = zone["_variation"]
    cv_low = vz["sentence_length_cv_low"]
    cv_high = vz["sentence_length_cv_high"]
    cv_status = "note"
    cv_p = None
    cv_res = _resolution_note_fields(resolution, "sentence_length_dispersion", res_bucket)
    if (
        not too_short
        and cv < cv_low
        and cv_low > 0
        and len(extra["lengths"]) >= 3
        and _metric_may_flag(
            "sentence_length_dispersion", resolution, res_bucket, power_measure=power_measure
        )
    ):
        cv_status = "outside_observed_range"
        cv_p = derived["exceedance"].get("short_sentence_share", 0.03)
        violations.append(
            {
                "tool": "voice",
                "kind": "zone",
                "metric": "sentence_length_dispersion",
                "file": path,
                "span": {"start_line": 1, "end_line": total_lines},
                "rule_id": "R3",
                "severity": "warning",
                "confidence": 1.0,
                "p_value": cv_p,
                "message": (
                    f"Sentence lengths are unusually uniform (CV={_fmt(cv)}); "
                    f"reference window CV at {bucket} words spans "
                    f"{_fmt(cv_low)} to {_fmt(cv_high)}."
                ),
                "evidence_quote": "",
                "suggested_fix": "Vary sentence length; use short statements after long ones.",
            }
        )
    if (
        not power_measure
        and resolution.status != "ok"
        and not too_short
    ):
        cv_status = "resolution_unmeasured"
    elif (
        not power_measure
        and cv_status == "outside_observed_range"
        and not _metric_may_flag(
            "sentence_length_dispersion", resolution, res_bucket, power_measure=False
        )
    ):
        cv_status = "weak_resolution"
    elif cv_status == "outside_observed_range" and cv_p is None:
        cv_status = "weak_resolution"
    table.append(
        {
            "metric": "sentence_length_dispersion",
            "rule": "R3",
            "unit": "coefficient of variation of sentence length",
            "passage": cv,
            "count": len(extra["lengths"]),
            "zone": [cv_low, cv_high],
            "per_reference": {},
            "p_value": cv_p,
            "status": cv_status,
            "note": "Flag only when CV is below the lowest reference window CV at this length.",
            "bucket": bucket,
            **cv_res,
        }
    )

    deictic = extra["deictic_per_1k"]
    deictic_count = len(extra["deictic_hits"])
    d_low, d_high = vz["deictic_low"], vz["deictic_high"]
    deictic_status = "in_zone"
    deictic_p = None
    d_res = _resolution_note_fields(resolution, "deictic_rate", res_bucket)
    if not too_short and (deictic > d_high or deictic < d_low):
        deictic_status = "outside_observed_range"
        deictic_p = derived["exceedance"].get("demonstrative_per_1k", 0.03)
        if deictic > d_high and _metric_may_flag(
            "deictic_rate", resolution, res_bucket, power_measure=power_measure
        ):
            violations.append(
                {
                    "tool": "voice",
                    "kind": "zone",
                    "metric": "deictic_rate",
                    "file": path,
                    "span": {
                        "start_line": extra["deictic_hits"][0][0] if extra["deictic_hits"] else 1,
                        "end_line": total_lines,
                    },
                    "rule_id": "R9",
                    "severity": "warning",
                    "confidence": 1.0,
                    "p_value": deictic_p,
                    "message": (
                        f"Deictic density {_fmt(deictic)} per 1k is outside the observed "
                        f"window range {_fmt(d_low)}–{_fmt(d_high)} at {bucket} words."
                    ),
                    "evidence_quote": extra["deictic_hits"][0][1][:160] if extra["deictic_hits"] else "",
                    "suggested_fix": "Name the antecedent instead of pointing.",
                }
            )
    if (
        not power_measure
        and resolution.status != "ok"
        and not too_short
    ):
        deictic_status = "resolution_unmeasured"
    elif (
        not power_measure
        and deictic_status == "outside_observed_range"
        and not _metric_may_flag("deictic_rate", resolution, res_bucket, power_measure=False)
    ):
        deictic_status = "weak_resolution"
    table.append(
        {
            "metric": "deictic_rate",
            "rule": "R9",
            "unit": "deictics per 1000 words",
            "passage": deictic,
            "count": deictic_count,
            "zone": [d_low, d_high],
            "per_reference": {},
            "p_value": deictic_p,
            "status": deictic_status,
            "bucket": bucket,
            **d_res,
        }
    )

    table.append(
        {
            "metric": "colloquial_evaluation_count",
            "rule": "R7",
            "unit": "restrained colloquial phrases per passage",
            "passage": float(colloquial["count"]),
            "count": colloquial["count"],
            "zone": None,
            "per_reference": {},
            "p_value": None,
            "status": "note",
            "note": "References hold about two such phrases; descriptive only.",
            "hits": colloquial["hits"],
        }
    )

    ledger = load_ledger_variants(root) if root else {"status": "unavailable", "variants": []}
    ortho_p = None
    ortho_status = "note"
    rate_info = variant_rate(root) if root else {"status": "unavailable", "rate_per_1k": 0.0}
    rate = rate_info.get("rate_per_1k", 0.0)
    vcount = (
        _variant_count_in_passage(text, ledger.get("variants", []))
        if ledger.get("status") == "ok"
        else None
    )
    uv = under_variation(got["words"], rate, ALPHA)
    if ledger.get("status") == "ok" and vcount == 0:
        ortho_p = uv["p_zero"]
        if ortho_p < ALPHA:
            ortho_status = "outside_but_within_sampling_noise"
            violations.append(
                {
                    "tool": "voice",
                    "kind": "zone",
                    "metric": "orthographic_deviation",
                    "file": path,
                    "span": {"start_line": 1, "end_line": total_lines},
                    "rule_id": "R8",
                    "severity": "warning",
                    "confidence": 1.0,
                    "p_value": ortho_p,
                    "message": (
                        f"No recorded surface variants in {got['words']} words "
                        f"(P(0)={ortho_p:.4f}); references show about {rate:.2f} per 1k."
                    ),
                    "evidence_quote": "",
                    "suggested_fix": "Allow occasional recorded spellings where appropriate.",
                }
            )
    table.append(
        {
            "metric": "orthographic_deviation",
            "rule": "R8",
            "unit": "recorded surface variants",
            "passage": float(vcount if vcount is not None else 0),
            "count": vcount if vcount is not None else 0,
            "zone": [rate, rate] if rate else None,
            "per_reference": {},
            "p_value": ortho_p,
            "status": ortho_status,
            "p_zero": uv["p_zero"],
            "words_needed_for_flag": uv["words_needed_for_flag"],
            "ledger_variants": ledger.get("status", "unavailable"),
        }
    )

    for m, hits, value, z in zero_bound:
        line_level = m.rule == "G1" and bool(hits)
        start = hits[0][0] if line_level else 1
        end = start if line_level else total_lines
        violations.append(
            {
                "tool": "voice",
                "kind": "zone",
                "metric": m.id,
                "file": path,
                "span": {"start_line": start, "end_line": end},
                "rule_id": m.rule,
                "severity": "warning",
                "confidence": 1.0,
                "p_value": 0.0,
                "message": (
                    f"{m.id} is {_fmt(value)} ({m.unit}, {len(hits)} counted). "
                    f"Reference reports show none. {m.above}"
                ),
                "evidence_quote": hits[0][1][:160] if hits else "",
                "suggested_fix": m.above,
            }
        )

    if power_measure:
        live_flaggable = sorted(STATISTICAL_METRIC_IDS | G1_ALWAYS_FLAGGABLE)
        res_status = "power_measure"
        regen_cmd = None
    elif resolution.status == "ok":
        live_flaggable = sorted(resolution.flaggable_by_bucket.get(res_bucket, frozenset()))
        res_status = "ok"
        regen_cmd = None
    else:
        live_flaggable = sorted(G1_ALWAYS_FLAGGABLE)
        res_status = resolution.status
        regen_cmd = resolution.regenerate_command

    out: dict[str, Any] = {
        "forensics_version": FORENSICS_VERSION,
        "alpha": ALPHA,
        "holm_m": HOLM_COUNT,
        "passage_words": got["words"],
        "passage_sentences": got["sentences"],
        "references": sorted(reference_texts),
        "genre_note": GENRE_NOTE,
        "window_counts": derived["window_counts"],
        "bucket": bucket,
        "resolution_bucket": res_bucket,
        "effective_window_n": derived["effective_n"],
        "holdout_exceedance": derived["exceedance"],
        "metrics": table,
        "violations": violations,
        "ledger_variants": ledger.get("status", "unavailable"),
        "flaggable_metrics": live_flaggable,
        "resolution": res_status,
        "reference_corpus_sha256": resolution.corpus_hash,
    }
    if regen_cmd:
        out["regenerate_resolution_command"] = regen_cmd
    if too_short:
        out["status"] = "insufficient_reference_length"
    return out


def _violation_dict(
    m: Metric,
    path: str,
    hits: Hits,
    value: float,
    z: dict[str, Any],
    direction: str,
    p_value: float,
    total_lines: int,
    bucket: int,
    iqr_dist: float,
    nearest: float,
) -> dict[str, Any]:
    line_level = m.rule == "G1" and bool(hits)
    start = hits[0][0] if line_level else 1
    end = start if line_level else total_lines
    return {
        "tool": "voice",
        "kind": "zone",
        "metric": m.id,
        "file": path,
        "span": {"start_line": start, "end_line": end},
        "rule_id": m.rule,
        "severity": "warning",
        "confidence": 1.0,
        "p_value": p_value,
        "message": (
            f"{m.id} is {_fmt(value)} ({m.unit}, {len(hits)} counted). "
            f"At {bucket} words the reference windows span {_fmt(z['low'])} to "
            f"{_fmt(z['high'])} ({iqr_dist:.2f} IQR outside nearest {_fmt(nearest)}). "
            f"{direction}"
        ),
        "evidence_quote": hits[0][1][:160] if hits else "",
        "suggested_fix": direction,
    }


def _p_above_legacy(m: Metric, count: int, got: dict[str, Any], high: float) -> float:
    if m.kind == "rate":
        return poisson_sf(count, high * got["words"] / 1000.0)
    return binom_sf(count, got["sentences"], high)


def _p_below_legacy(m: Metric, count: int, got: dict[str, Any], low: float) -> float:
    if m.kind == "rate":
        return poisson_cdf(count, low * got["words"] / 1000.0)
    return binom_cdf(count, got["sentences"], low)


def check_passage_legacy(
    text: str, reference_texts: dict[str, str], path: str = "<stdin>"
) -> dict[str, Any]:
    """v2 passage check: whole-document zone, Poisson/binomial tails, unadjusted ALPHA."""
    zone = derive_zone_legacy(reference_texts)
    got = measure(text)
    violations: list[dict[str, Any]] = []
    for m in METRICS:
        z = zone[m.id]
        meas = got["metrics"][m.id]
        count, value, hits = meas["count"], meas["value"], meas["hits"]
        if z["high"] == 0.0 and m.one_sided and count > 0:
            violations.append({"metric": m.id, "rule_id": m.rule})
        elif value > z["high"]:
            p = _p_above_legacy(m, count, got, z["high"])
            if p < ALPHA:
                violations.append({"metric": m.id, "rule_id": m.rule})
        elif value < z["low"] and not m.one_sided:
            p = _p_below_legacy(m, count, got, z["low"])
            if p < ALPHA:
                violations.append({"metric": m.id, "rule_id": m.rule})
    return {"violations": violations, "passage_words": got["words"]}


def mark_weak_from_power(
    reference_texts: dict[str, str],
    bucket: int,
    k80_by_metric: dict[str, float],
) -> set[str]:
    """Label metrics weak when k80 exceeds 3× the window median at bucket."""
    derived = build_bucket_zone(reference_texts, bucket)
    weak: set[str] = set()
    for m in METRICS:
        z = derived["metrics"][m.id]
        med = z.get("median", 0.0)
        k80 = k80_by_metric.get(m.id, 0.0)
        if med > 0 and k80 > 3.0 * med:
            weak.add(m.id)
    return weak