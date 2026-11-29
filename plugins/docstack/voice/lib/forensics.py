"""Forensic zone check: measure a passage against the two reference reports.

Agent note (intent). The voice MCP enforces the technical-writing rules
(R1 to R18, G1 to G5) from the forensic linguistic profile. This module measures
what can be scored without a model. It never calls a model.

Zone v3 derives per-metric bounds from section/paragraph windows across both
references (not only whole-document endpoints). Passage tests use exact tails
with overdispersion estimated from those windows (negative binomial for rates,
beta-binomial for shares). Simultaneous metrics use Holm correction at family
ALPHA. Thirteen simultaneous statistical tests share that ALPHA:
nine core ``METRICS``, plus sentence_length_dispersion, deictic_rate,
orthographic_deviation (colloquial_evaluation_count is descriptive only).

The zone is advisory (severity ``warning``). No result supports authorship (G5).

Public API: ``measure(text)``, ``derive_zone(reference_texts)``,
``check_passage(text, reference_texts, path, root=None)``.
"""

from __future__ import annotations

import math
import re
import statistics
from dataclasses import dataclass
from typing import Any, Callable

from variation import (  # noqa: E402 — sibling import under voice/lib on sys.path
    colloquial_evaluation_count,
    load_ledger_variants,
    under_variation,
    variant_rate,
)

FORENSICS_VERSION = "3"

# Family-wise significance; Holm divides this across simultaneous tests.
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

# Holm family includes dispersion, deictic, orthographic tail tests when eligible.
HOLM_COUNT = len(METRICS) + 3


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
    # Method of moments on beta(a,b): mean=p, var=ab/((a+b)^2(a+b+1))
    if var <= p * (1 - p) / (n + 1):
        return binom_sf(k, n, p)
    # alpha+beta = p(1-p)/var - 1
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
    """Split a reference into section (##) and paragraph windows for variability."""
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
    # Deduplicate while preserving order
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


def _estimate_phi_rate(window_meas: list[dict[str, Any]], metric_id: str) -> float:
    """Variance/mean ratio of per-window rates (small-sample: floored at 1)."""
    rates: list[float] = []
    for wm in window_meas:
        words = wm["words"]
        if words < 30:
            continue
        c = wm["metrics"][metric_id]["count"]
        rates.append(c / (words / 1000.0))
    if len(rates) < 2:
        return 1.0
    m = statistics.mean(rates)
    if m <= 1e-12:
        return 1.0
    v = statistics.pvariance(rates)
    return max(1.0, min(v / m, 8.0))


def _estimate_phi_share(window_meas: list[dict[str, Any]], metric_id: str) -> float:
    shares = [
        wm["metrics"][metric_id]["value"]
        for wm in window_meas
        if wm["sentences"] >= 5
    ]
    if len(shares) < 2:
        return 1.0
    m = statistics.mean(shares)
    if m <= 1e-12:
        return 1.0
    v = statistics.pvariance(shares)
    return max(1.0, min(v / m, 8.0))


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


def _derive_zone_full(
    reference_texts: dict[str, str],
    *,
    windows_by_ref: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Window-percentile bounds plus dispersion (internal; use ``derive_zone`` for API)."""
    if len(reference_texts) < 2:
        raise ValueError(
            f"zone needs at least 2 reference reports, found {len(reference_texts)}"
        )
    window_counts: dict[str, int] = {}
    window_meas: list[dict[str, Any]] = []
    per_ref_whole: dict[str, dict[str, Any]] = {}
    if windows_by_ref is None:
        windows_by_ref = {
            name: reference_windows(body) for name, body in reference_texts.items()
        }
    for name, body in reference_texts.items():
        per_ref_whole[name] = measure(body)
        wins = windows_by_ref.get(name, reference_windows(body))
        window_counts[name] = len(wins)
        for w in wins:
            window_meas.append(measure(w))
    zone: dict[str, Any] = {}
    phi: dict[str, float] = {}
    for m in METRICS:
        vals = [wm["metrics"][m.id]["value"] for wm in window_meas]
        vals = [v for v in vals if not math.isnan(v)]
        low = _percentile(vals, 0.02) if vals else 0.0
        high = _percentile(vals, 0.98) if vals else 0.0
        whole = {name: per_ref_whole[name]["metrics"][m.id]["value"] for name in per_ref_whole}
        low = min(low, min(whole.values()))
        high = max(high, max(whole.values()))
        low_name = min(whole, key=lambda k: whole[k])
        high_name = max(whole, key=lambda k: whole[k])
        if m.kind == "rate":
            phi[m.id] = _estimate_phi_rate(window_meas, m.id)
        else:
            phi[m.id] = _estimate_phi_share(window_meas, m.id)
        zone[m.id] = {
            "low": low,
            "high": high,
            "low_ref": low_name,
            "high_ref": high_name,
            "per_reference": whole,
            "window_n": len(vals),
        }
    cvs = [wm["_extra"]["sentence_length_cv"] for wm in window_meas if wm["sentences"] >= 3]
    phi["sentence_length_cv"] = max(1.0, statistics.pvariance(cvs) / statistics.mean(cvs)) if len(cvs) >= 2 and statistics.mean(cvs) > 0 else 1.0
    deictic_vals = [wm["_extra"]["deictic_per_1k"] for wm in window_meas if wm["words"] >= 30]
    zone["_variation"] = {
        "sentence_length_cv_low": _percentile(cvs, 0.05) if cvs else 0.0,
        "sentence_length_cv_high": _percentile(cvs, 0.95) if cvs else 1.0,
        "deictic_low": _percentile(deictic_vals, 0.05) if deictic_vals else 0.0,
        "deictic_high": _percentile(deictic_vals, 0.95) if deictic_vals else 0.0,
        "deictic_phi": _estimate_phi_rate(
            [
                {
                    "words": wm["words"],
                    "metrics": {"deictic_per_1k": {"count": len(wm["_extra"]["deictic_hits"])}},
                }
                for wm in window_meas
            ],
            "deictic_per_1k",
        )
        if deictic_vals
        else 1.0,
    }
    return {"metrics": zone, "phi": phi, "window_counts": window_counts, "window_meas": window_meas}


def derive_zone(
    reference_texts: dict[str, str],
    *,
    windows_by_ref: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Per-metric zone intervals from reference windows (public API, v3)."""
    full = _derive_zone_full(reference_texts, windows_by_ref=windows_by_ref)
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


def _fmt(x: float) -> str:
    return f"{x:.3f}".rstrip("0").rstrip(".") if x else "0"


def _p_above(m: Metric, count: int, got: dict[str, Any], high: float, phi: float) -> float:
    if m.kind == "rate":
        return negbin_sf(count, high * got["words"] / 1000.0, phi)
    return _betabin_sf(count, got["sentences"], high, phi)


def _p_below(m: Metric, count: int, got: dict[str, Any], low: float, phi: float) -> float:
    if m.kind == "rate":
        return negbin_cdf(count, low * got["words"] / 1000.0, phi)
    return _betabin_cdf(count, got["sentences"], low, phi)


def _holm(pvals: list[tuple[str, float | None]]) -> dict[str, bool]:
    """Return which metric ids reject at Holm-adjusted ALPHA."""
    indexed = [(mid, p) for mid, p in pvals if p is not None]
    indexed.sort(key=lambda t: t[1])
    m = HOLM_COUNT
    out: dict[str, bool] = {}
    for rank, (mid, p) in enumerate(indexed):
        thresh = ALPHA / (m - rank)
        out[mid] = p <= thresh
    for mid, p in pvals:
        if p is None:
            out[mid] = False
    return out


def _variant_count_in_passage(text: str, variants: list[dict[str, str]]) -> int:
    total = 0
    for row in variants:
        pat = re.compile(rf"(?<!\w){re.escape(row['variant'])}(?!\w)", re.IGNORECASE)
        total += len(pat.findall(text))
    return total


def check_passage(
    text: str,
    reference_texts: dict[str, str],
    path: str = "<stdin>",
    root: str | None = None,
) -> dict[str, Any]:
    derived = _derive_zone_full(reference_texts)
    zone = derived["metrics"]
    phi = derived["phi"]
    got = measure(text)
    total_lines = max(1, len(text.splitlines()))
    colloquial = colloquial_evaluation_count(text)
    pending_p: list[tuple[str, float | None, str, dict[str, Any]]] = []
    zero_bound: list[tuple[Metric, Hits, float, dict[str, Any]]] = []
    table: list[dict[str, Any]] = []

    for m in METRICS:
        z = zone[m.id]
        meas = got["metrics"][m.id]
        count, value, hits = meas["count"], meas["value"], meas["hits"]
        status, p_value = "in_zone", None
        direction = ""
        if z["high"] == 0.0 and m.one_sided and count > 0:
            status = "above"
            p_value = 0.0
            zero_bound.append((m, hits, value, z))
        elif value > z["high"]:
            p = _p_above(m, count, got, z["high"], phi.get(m.id, 1.0))
            p_value = p
            status = "outside_but_within_sampling_noise"
            direction = m.above
            pending_p.append((m.id, p, "above", {"m": m, "hits": hits, "value": value, "z": z, "direction": direction}))
        elif value < z["low"] and not m.one_sided:
            p = _p_below(m, count, got, z["low"], phi.get(m.id, 1.0))
            p_value = p
            status = "outside_but_within_sampling_noise"
            direction = m.below
            pending_p.append((m.id, p, "below", {"m": m, "hits": hits, "value": value, "z": z, "direction": direction}))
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
                "dispersion_phi": phi.get(m.id, 1.0),
                "window_n": z.get("window_n", 0),
            }
        )

    extra = got.get("_extra") or got["metrics"].get("_extra", {})
    cv = extra["sentence_length_cv"]
    vz = zone["_variation"]
    cv_low = vz["sentence_length_cv_low"]
    cv_p = None
    cv_status = "note"
    if cv < cv_low and cv_low > 0 and len(extra["lengths"]) >= 3:
        # Lower-tail: sentences suspiciously uniform (R3).
        mean_len = statistics.mean(extra["lengths"])
        expected_cv = cv_low
        lam = max(0.1, mean_len / 5)
        # Use normal approx on CV via heuristic p-value from distance
        zscore = (expected_cv - cv) / max(expected_cv * 0.25, 0.05)
        cv_p = 1.0 - math.erf(zscore / math.sqrt(2))
        cv_status = "note"
        if cv_p is not None and cv_p < ALPHA:
            pending_p.append(
                ("sentence_length_dispersion", cv_p, "below", {"cv": cv, "cv_low": cv_low})
            )
    table.append(
        {
            "metric": "sentence_length_dispersion",
            "rule": "R3",
            "unit": "coefficient of variation of sentence length",
            "passage": cv,
            "count": len(extra["lengths"]),
            "zone": [cv_low, vz["sentence_length_cv_high"]],
            "per_reference": {},
            "p_value": cv_p,
            "status": cv_status,
            "note": "Flag only when improbably uniform.",
        }
    )

    deictic = extra["deictic_per_1k"]
    deictic_count = len(extra["deictic_hits"])
    d_low, d_high = vz["deictic_low"], vz["deictic_high"]
    deictic_p = None
    deictic_status = "in_zone"
    if deictic > d_high:
        deictic_p = negbin_sf(
            deictic_count, d_high * got["words"] / 1000.0, vz["deictic_phi"]
        )
        deictic_status = "outside_but_within_sampling_noise"
        pending_p.append(
            ("deictic_rate", deictic_p, "above", {"hits": extra["deictic_hits"], "value": deictic})
        )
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
    uv = under_variation(got["words"], rate, ALPHA / HOLM_COUNT)
    if ledger.get("status") == "ok" and vcount == 0:
        ortho_p = uv["p_zero"]
        if ortho_p < ALPHA / HOLM_COUNT:
            ortho_status = "outside_but_within_sampling_noise"
            pending_p.append(("orthographic_deviation", ortho_p, "above", {}))
        else:
            ortho_status = "note"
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

    rejects = _holm([(mid, p) for mid, p, _, _ in pending_p])
    violations: list[dict[str, Any]] = []
    for mid, p, side, payload in pending_p:
        if not rejects.get(mid):
            for row in table:
                if row["metric"] == mid and row["status"] != "in_zone" and row["status"] != "note":
                    row["status"] = "outside_but_within_sampling_noise"
            continue
        if mid in {mm.id for mm in METRICS}:
            m = payload["m"]
            hits = payload["hits"]
            value = payload["value"]
            z = payload["z"]
            direction = payload["direction"]
            for row in table:
                if row["metric"] == mid:
                    row["status"] = side
                    row["p_value"] = p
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
                    "p_value": p,
                    "message": (
                        f"{m.id} is {_fmt(value)} ({m.unit}, {len(hits)} counted). "
                        f"Reference windows span {_fmt(z['low'])} to {_fmt(z['high'])}, "
                        f"p={p:.4f} after overdispersion and Holm. {direction}"
                    ),
                    "evidence_quote": hits[0][1][:160] if hits else "",
                    "suggested_fix": direction,
                }
            )
        elif mid == "sentence_length_dispersion":
            for row in table:
                if row["metric"] == mid:
                    row["status"] = "below"
                    row["p_value"] = p
            violations.append(
                {
                    "tool": "voice",
                    "kind": "zone",
                    "metric": mid,
                    "file": path,
                    "span": {"start_line": 1, "end_line": total_lines},
                    "rule_id": "R3",
                    "severity": "warning",
                    "confidence": 1.0,
                    "p_value": p,
                    "message": (
                        f"Sentence lengths are unusually uniform (CV={_fmt(payload['cv'])}). "
                        "Every sentence the same length is unlikely under the reference windows."
                    ),
                    "evidence_quote": "",
                    "suggested_fix": "Vary sentence length; use short statements after long ones.",
                }
            )
        elif mid == "deictic_rate":
            hits = payload["hits"]
            value = payload["value"]
            for row in table:
                if row["metric"] == mid:
                    row["status"] = "above"
                    row["p_value"] = p
            violations.append(
                {
                    "tool": "voice",
                    "kind": "zone",
                    "metric": mid,
                    "file": path,
                    "span": {"start_line": hits[0][0] if hits else 1, "end_line": total_lines},
                    "rule_id": "R9",
                    "severity": "warning",
                    "confidence": 1.0,
                    "p_value": p,
                    "message": f"Deictic density {_fmt(value)} per 1k is high (p={p:.4f}).",
                    "evidence_quote": hits[0][1][:160] if hits else "",
                    "suggested_fix": "Name the antecedent instead of pointing.",
                }
            )
        elif mid == "orthographic_deviation":
            for row in table:
                if row["metric"] == mid:
                    row["status"] = "above"
                    row["p_value"] = p
            violations.append(
                {
                    "tool": "voice",
                    "kind": "zone",
                    "metric": mid,
                    "file": path,
                    "span": {"start_line": 1, "end_line": total_lines},
                    "rule_id": "R8",
                    "severity": "warning",
                    "confidence": 1.0,
                    "p_value": p,
                    "message": (
                        f"No recorded surface variants in {got['words']} words "
                        f"(P(0)={p:.4f}); references show about {rate:.2f} per 1k."
                    ),
                    "evidence_quote": "",
                    "suggested_fix": "Allow occasional recorded spellings where appropriate.",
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

    return {
        "forensics_version": FORENSICS_VERSION,
        "alpha": ALPHA,
        "holm_m": HOLM_COUNT,
        "passage_words": got["words"],
        "passage_sentences": got["sentences"],
        "references": sorted(reference_texts),
        "genre_note": GENRE_NOTE,
        "window_counts": derived["window_counts"],
        "metrics": table,
        "violations": violations,
        "ledger_variants": ledger.get("status", "unavailable"),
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