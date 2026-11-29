"""Forensic zone check: measure a passage against the two reference reports.

Agent note (intent). The voice MCP enforces the technical-writing rules
(R1 to R18, G1 to G5) that were derived from the forensic linguistic profile.
Some of those rules can be measured without a model. This module measures them.
It never calls a model, so the same text always yields the same result.

What the "zone" is. For every metric below, the zone is the closed interval
[low, high] spanned by the reference reports in ``references/active/`` (today the
ledger-filtered text of ``Lab1.tex`` and ``ascexmpl-CPH.tex``). The zone is
descriptive. With two references it is not a statistical interval, and no result
here supports an authorship claim (rule G5 in the skill).

When a passage is flagged. A passage's value is a point estimate from a finite
sample, so a value just outside the zone is usually sampling noise, and short
passages are noisier. A metric is flagged only when the passage's count is
improbable at its own length if the true rate sat on the nearest zone edge:
  above: P(count >= observed | rate = high) < ALPHA
  below: P(count <= observed | rate = low)  < ALPHA
Rates (per word) use the exact Poisson tail. Shares (per sentence) use the exact
binomial tail. Where high is 0 (no reference ever shows the feature), any single
occurrence is flagged at any length. Absence is never flagged where low is 0.
ALPHA is 0.01 because ten metrics are tested together.

What it measures (``METRICS``). Each metric names the rule it serves:
  R3  share of short sentences, share of long sentences
  R4  hedge density (may, might, could, suggest)
  R5  contrast-marker density (rather than, however, whereas, ...)
  R6  restriction density (not, no, cannot, without, only, ...)
  R9  demonstrative density (this, that, these, those, the same, ...)
  G1  chat artifacts: first and second person, question marks, fragments

Inputs are plain Markdown. Headings, tables, code fences, images, and lines with
no letters are skipped, because they are not sentences. ``Eqn.``, ``Fig.``,
``Table 1.``, and ``et al.`` do not end a sentence. A bare ``where`` is an
equation lead-in left after extraction, and it is not counted.

Public API: ``measure(text)``, ``derive_zone(reference_texts)``,
``check_passage(text, reference_texts, path)``. ``FORENSICS_VERSION`` goes into
the review cache key, so change it whenever a definition below changes.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Callable

# Bump when any definition, word list, or threshold below changes.
FORENSICS_VERSION = "2"

# Significance level for one metric. See the module note for the reason.
ALPHA = 0.01

# Sentence-length class boundaries, in words.
# FRAGMENT_MAX: the profile's elliptical fragments run 2 to 3 words ("In iOS").
# LONG_MIN: measured, not quoted. The synthesized brief claims the damper report
# "often runs past 40 words", but its longest sentence is 37 words and none of
# either report reaches 40. 30 is about the 95th percentile of both reports
# (Lab1: 3 of 155 sentences, CPH: 11 of 247), so both have a nonzero share.
FRAGMENT_MAX = 3
SHORT_MAX = 8
LONG_MIN = 30

_ABBREV = re.compile(
    r"\b(Eqns?|Figs?|Eq|Sec|Refs?|et al|e\.g|i\.e|vs|approx|cf)\.", re.IGNORECASE
)
# "Table 1." and "Appendix II." label a caption or a pointer. They do not end a sentence.
_LABEL = re.compile(r"\b((?:Tables?|Figures?|Appendix|Section)\s+(?:\d+|[IVX]+))\.")
# Equation lead-ins whose equation was dropped at extraction. Not authored sentences.
_LEAD_IN = re.compile(r"(?:where|here)\s*:?", re.IGNORECASE)
_PLACEHOLDER = "\u0000"
_SPLIT = re.compile(r"(?<=[.!?])[\"')\]]?\s+(?=[A-Z0-9(\[])")
_WORD = re.compile(r"[A-Za-z0-9]+(?:[\u2019'_./-][A-Za-z0-9]+)*")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


@dataclass(frozen=True)
class Sentence:
    """One prose sentence with the 1-based source line it came from."""

    text: str
    line: int
    words: int


def prose_sentences(text: str) -> list[Sentence]:
    """Split Markdown into prose sentences, skipping non-prose lines."""
    out: list[Sentence] = []
    in_code = False
    for lineno, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not stripped:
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


# --- metric definitions ------------------------------------------------------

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
# Capital I is a Roman numeral after a label word ("Appendix I"), not a pronoun.
_PERSON_I = re.compile(
    r"(?<!Appendix )(?<!Section )(?<!Part )(?<!Table )(?<!Figure )(?<!Step )"
    r"\bI(?:[\u2019']m|[\u2019']ve|[\u2019']d|[\u2019']ll)?\b"
)
_PERSON_OTHER = re.compile(r"\b(?:my|me|mine|you|your|yours)\b", re.IGNORECASE)

# One hit: (line, sentence text). A metric's count is the number of hits.
Hits = list[tuple[int, str]]


def _pattern_hits(sentences: list[Sentence], *patterns: re.Pattern[str]) -> Hits:
    """One hit per regex match across the sentences."""
    hits: Hits = []
    for s in sentences:
        for pat in patterns:
            hits.extend([(s.line, s.text)] * len(pat.findall(s.text)))
    return hits


def _length_hits(sentences: list[Sentence], pred: Callable[[int], bool]) -> Hits:
    """One hit per sentence whose word count satisfies ``pred``."""
    return [(s.line, s.text) for s in sentences if pred(s.words)]


@dataclass(frozen=True)
class Metric:
    """A measurable feature and the skill rule a breach is reported under.

    ``kind`` "rate" counts hits per word (Poisson). ``kind`` "share" counts
    sentences in a class (binomial). ``one_sided`` metrics are flagged only
    above the zone, because absence of a chat artifact is not an error.
    """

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


# --- exact tails -------------------------------------------------------------


def poisson_sf(k: int, lam: float) -> float:
    """P(X >= k) for X ~ Poisson(lam). Exact. 0 when lam is 0 and k >= 1."""
    if k <= 0:
        return 1.0
    if lam <= 0:
        return 0.0
    cdf = 0.0
    for i in range(k):
        cdf += math.exp(-lam + i * math.log(lam) - math.lgamma(i + 1))
    return max(0.0, 1.0 - cdf)


def poisson_cdf(k: int, lam: float) -> float:
    """P(X <= k) for X ~ Poisson(lam). Exact."""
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
    """P(X >= k) for X ~ Binomial(n, p). Exact."""
    if k <= 0:
        return 1.0
    return min(1.0, sum(_binom_pmf(i, n, p) for i in range(k, n + 1)))


def binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k) for X ~ Binomial(n, p). Exact."""
    return min(1.0, sum(_binom_pmf(i, n, p) for i in range(0, min(k, n) + 1)))


# --- measurement, zone, and check -------------------------------------------


def measure(text: str) -> dict[str, Any]:
    """Return word and sentence counts plus every metric's count, value, and hits."""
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
    return {"words": words, "sentences": len(sentences), "metrics": out}


def derive_zone(reference_texts: dict[str, str]) -> dict[str, Any]:
    """Measure each reference and return per-metric [low, high] spans.

    Needs at least two references. One reference yields a zero-width interval,
    which would flag nearly every other text, so it is refused instead.
    """
    if len(reference_texts) < 2:
        raise ValueError(
            f"zone needs at least 2 reference reports, found {len(reference_texts)}"
        )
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


def _p_above(m: Metric, count: int, got: dict[str, Any], high: float) -> float:
    if m.kind == "rate":
        return poisson_sf(count, high * got["words"] / 1000.0)
    return binom_sf(count, got["sentences"], high)


def _p_below(m: Metric, count: int, got: dict[str, Any], low: float) -> float:
    if m.kind == "rate":
        return poisson_cdf(count, low * got["words"] / 1000.0)
    return binom_cdf(count, got["sentences"], low)


def check_passage(
    text: str, reference_texts: dict[str, str], path: str = "<stdin>"
) -> dict[str, Any]:
    """Compare a passage to the zone. Return the table and rule-tagged violations.

    Violation dicts use the same keys as model-written ones (``tool``, ``file``,
    ``span``, ``rule_id``, ``severity``, ``confidence``, ``message``,
    ``evidence_quote``, ``suggested_fix``) plus ``kind: "zone"``, ``metric``, and
    ``p_value``. Confidence is 1.0 because the measurement is exact, not because
    the rule is certain to matter. G1 metrics cite the first occurrence's line.
    """
    zone = derive_zone(reference_texts)
    got = measure(text)
    total_lines = max(1, len(text.splitlines()))
    table: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    for m in METRICS:
        z = zone[m.id]
        meas = got["metrics"][m.id]
        count, value, hits = meas["count"], meas["value"], meas["hits"]
        status, p_value = "in_zone", None
        if value > z["high"]:
            p = _p_above(m, count, got, z["high"])
            p_value = p
            if p < ALPHA:
                status = "above"
            else:
                status = "outside_but_within_sampling_noise"
        elif value < z["low"] and not m.one_sided:
            p = _p_below(m, count, got, z["low"])
            p_value = p
            if p < ALPHA:
                status = "below"
            else:
                status = "outside_but_within_sampling_noise"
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
            }
        )
        if status not in ("above", "below"):
            continue
        direction = m.above if status == "above" else m.below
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
                # Always "warning": stylectl treats "error" as block-level, and a
                # zone breach is a measurement to act on, not a gate.
                "severity": "warning",
                "confidence": 1.0,
                "p_value": p_value,
                "message": (
                    f"{m.id} is {_fmt(value)} ({m.unit}, {count} counted). The "
                    f"reference reports span {_fmt(z['low'])} ({z['low_ref']}) to "
                    f"{_fmt(z['high'])} ({z['high_ref']}), and a count this "
                    f"{'high' if status == 'above' else 'low'} has probability "
                    f"{p_value:.4f} at the nearest edge. {direction}"
                ),
                "evidence_quote": hits[0][1][:160] if hits else "",
                "suggested_fix": direction,
            }
        )
    return {
        "forensics_version": FORENSICS_VERSION,
        "alpha": ALPHA,
        "passage_words": got["words"],
        "passage_sentences": got["sentences"],
        "references": sorted(reference_texts),
        "metrics": table,
        "violations": violations,
    }
