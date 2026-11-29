---
name: technical-writing
description: "Write technical and engineering prose in the documented idiolect of its author: progressive specification, boundary-condition reasoning, contrastive and constraint-preserving clarification, exact terms with restrained colloquial evaluation, and the report structure of two engineering reports. Use for /technical-writing or when writing or editing reports, method justifications, analysis write-ups, and technical explanations."
disable-model-invocation: true
---

# Technical writing

**Intent.** This skill makes an agent write technical prose that reads like the engineer described in the forensic linguistic profile, using two of that engineer's reports (a pipe-flow lab report and a damper-modeling report) as the concrete case. It is not a generic technical-writing standard, and it does not optimize for brevity. When it works, the reader sees an argument that is built in steps, with each earlier claim still visible after a later condition narrows it. They also see constraints that rule out a plausible misreading, hedges only where a mechanism is unresolved, and flat statements where a result, a discrepancy, or an unsupported claim is established. If the output is uniformly short, uniformly polished, or silently replaces its first model with its second, the skill has not been applied. Evidence for every rule is in [`references/feature-matrix.md`](references/feature-matrix.md).

**Scope.** Three tiers, so no rule is applied to prose it was not derived from.
- **Reports, method choices, analysis write-ups, and explanations of a model.** Every rule applies, R1 to R18 and G1 to G5, and the forensic zone check applies.
- **READMEs, how-to pages, doc pages, PR descriptions, and RFCs that carry an argument.** R1 to R9 and G1 to G5 apply. R10 to R18 (report structure) and the zone check do not, except G1. **RFC_SCOPE_TIER:** RFCs that carry an argument belong in the middle scope tier (R1 through R9 and G1 through G5).
- **API reference, commit messages, and UI strings.** None of this skill applies. Follow the target's conventions plus the unslop rules kept below. No voice review runs.

**Authority.** This file outranks `unslop` where the "Unslop" section below says so, and both outrank the voice profile. The voice MCP reads R1 to R18, G1 to G5, and that section from this file at review time, so the reviewer and the drafter use the same text.

**Status of the evidence.** The profile is qualitative. It supports a description of this style, not a statistical identification of the author, and an agent must not claim otherwise. The profile describes spontaneous writing first and the formal reports second, and it says the formal correspondences are partial. Each rule below is therefore sourced in the matrix to the profile, to a report passage, or to both, and a rule with no report passage is marked "profile only".

## How to apply it

Draft the proposition first, in whatever economical form it takes. Then add the condition, the constraint, or the contrast that the first form leaves open, in the same passage, without deleting the first form. Check the draft against each rule below, and report a violation only by naming the rule. Editing existing prose by this skill means preserving its propositions, and moving the sentences rather than rewriting the author's claims.

## Variation levers (before drafting)

Variation inside the forensic pattern is allowed and used on purpose; under-variation is reported, not ignored. Before drafting, apply these levers where the deliverable length makes variation probable:

- Let a sentence grow by accretion, then cut short with a direct statement (R3).
- One restrained colloquial evaluation per section (R7).
- One interrupting qualification where a condition applies (parentheses, slashes, or commas that carry the condition without retracting the claim).
- Use "the same", "the other", or "the last" for back-reference when the antecedent sits in the same or preceding sentence (R9).

**Process.** Before drafting, read the zone table from `check_zone` on the reference or prior text when the tool exposes it. Draft, run `check_zone` on the draft, then one full review pass. The writing step may reuse deviations recorded in the writer's ledgers at the measured rate and never invents misspellings.

**Orthographic seeding policy (opt-in per deliverable).** Only when the user asks for voice-matched variation: take variants only from the table the MCP reads in the writer's ledgers (section `## Recorded orthographic variants`, columns `variant | standard | reference`). The budget is the measured rate times the word count, rounded; it is 0 below about 1,300 words. Every seeded variant is returned in a `variation_log` so it can be reverted. Seeding never touches code, headings, or quotations. G5 still applies. The writer's Lab1 and ascexmpl-CPH ledgers carry the table. Seed a deliverable only by calling the `seed_variants` MCP tool with `opt_in: true`, never by hand. If the MCP reports `ledger_variants: unavailable`, the table is missing and no seeding happens.

## Voice review step (runs in the writing turn)

After drafting and before returning prose, run the voice review step defined in [`../docs-mode/voice-review.md`](../docs-mode/voice-review.md), in the same turn. **VOICE_REVIEW_TRIGGER:** The trigger is the skill, not the channel. When prose is governed by technical-writing (reports, method justifications, analysis write-ups, RFCs and READMEs, doc pages, or PR descriptions that carry an argument, and a drafted passage a user asks for even if returned in chat) the voice review runs. Ordinary conversational replies, status messages, commit messages, API reference, and UI strings do not invoke technical-writing and get no review. The reviewer cites only the rule ids in this file, plus `voice:` notes that no rule contradicts. It measures the forensic zone of the two reference reports itself, and it lists any voice note it dropped because a rule here overrides it. Do not re-judge a dropped note. For deliberate variation before drafting, see [Variation levers (before drafting)](#variation-levers-before-drafting).

## Argument shape

### R1. Specify progressively and keep the earlier claim visible
**Do.** State the first formulation, then narrow, correct, or extend it, and leave both on the page ("A, and under B, A', rather than A"). Say that a later condition changes the earlier one.
**Violation.** A final model with no trace of the model it replaced, or a narrowing that silently swaps the original claim for the new one.

### R2. Build hypotheses through boundary conditions
**Do.** Give the initial case, name the practical or mathematical constraint that bears on it, then revise within the same passage and keep the distinction visible ("four of them, or more realistically three").
**Violation.** A hypothesis stated only in its constrained final form, or a constraint raised in a different section from the case it limits.

### R3. Accrete clauses, then cut short
**Do.** Let a sentence grow by adding requirements one at a time, including an interrupting qualification ("if not at X") that widens or narrows the range without retracting the claim. Follow a long sentence with a short, direct statement when a point needs to land.
**Violation.** Every sentence the same length, either because long ones were split by reflex or because short ones were joined to look rigorous. Maximal economy is not the goal. Over-regularization: a passage whose sentence lengths show no variation where its length makes that absence improbable (the zone measures this and says when the length is too short to tell).

### R4. Let epistemic stance follow the speech act
**Do.** Hedge a mechanism that is unresolved with "may", "could", or "suggest", the hedges both reports use. State flatly any discrepancy, violated constraint, measured result, or unsupported claim ("This is false", "do not establish"). More than one hedge is fine in a passage that is open. The profile's first-person and question forms ("I think", "does this mean") mark spontaneous dialogue, so G1 keeps them out of report prose.
**Violation.** A measured result wrapped in "may". A single hedge laid over an entire paragraph, or a confident tone on a mechanism nobody has tested.

### R5. Use contrast to carry the distinction
**Do.** Write X rather than Y, X under condition Y, and the concessive form that keeps both halves ("may be impractical, but remains useful for"). Name the distinction that a reader or reviewer might overlook.
**Violation.** A comparison given as two unrelated sentences, or a concession that drops the half it conceded.

### R6. Restrict the method and the claim
**Do.** Define a procedure partly by what it excludes, and say what the analysis does and does not establish. State a restriction whenever one plausible misreading would otherwise survive, and repeat it where the procedure changes.
**Violation.** A scope left implicit, a check described as establishing more than it does, or a restriction stated once and then contradicted by wording later.

### R7. Pair exact terms with restrained colloquial evaluation
**Do.** Use the exact technical term for the concept. Add a plain evaluative phrase when it clarifies a decision ("a perfect mix of simplicity and accuracy"), and introduce a formal term only to tell competing concepts apart. In a formal report, one such phrase in a section is plenty.
**Violation.** Slang for its own sake, a formal term used where a plain one does the same work, or a plain evaluation that replaces the number or reason it should sit beside.

### R8. Prefer propositional precision to polish
**Do.** Keep assumptions, mechanisms, conditions, and requested operations distinct, even when a sentence reads casually. A terse precise sentence beats a smooth vague one.
**Violation.** Two conditions merged because the merged sentence sounded better, or a qualification trimmed because it made the sentence longer. Over-regularization: a passage whose deictic references or recorded orthographic variants show no variation where its length makes that absence improbable (the zone measures this and says when the length is too short to tell).

### R9. Refer back by name or by the same, not by drift
**Do.** Use "the same", "the other", "the last", and "this" when the antecedent sits in the same or the preceding sentence, and point to the equation, table, or figure by label.
**Violation.** A demonstrative with no antecedent, an equation or earlier revision referred to only by position, or one thing called by two names.

## Report structure

### R10. Frame the problem and objectives first
**Do.** Open with the client or task, the problem, and numbered or named objectives that later sections can be checked against.
**Violation.** A report that starts with method, or objectives that cannot be tied to a later result.

### R11. Justify the method against the alternatives considered
**Do.** Name the method chosen and the reason. Name the methods rejected, each with a strength and a weakness, and the reason it lost. Say when a weakness does not apply here and why.
**Violation.** "X was used because it is accurate" with no alternative, or a rejected method listed without the reason.

### R12. Define symbols after the equation
**Do.** Put "where" or "here" directly after the equation, then define each symbol with its units in the order it appears.
**Violation.** A symbol used before it is defined, a definition in a different section, or units missing.

### R13. Keep results separate from interpretation
**Do.** Report numbers and observations in Results, and say they are given without interpretation. Interpret them in Discussion, and say what the interpretation covers.
**Violation.** "Confirming", "robust", or "validates" inside a results paragraph, or new numbers appearing first in the discussion.

### R14. Quantify verification and sensitivity
**Do.** State the comparison, the percent difference or threshold, and the verdict it supports. For sensitivity, give the range varied, the step, and the size of the response.
**Violation.** "The results agree", "the model is robust", or a threshold named but never reported against.

### R15. Name the sources of error and the limitations, one by one
**Do.** List each source as its own item with its mechanism, the direction or size of its effect where known, and what it limits. Say whether it is dominant.
**Violation.** A single "errors may exist" sentence, or a limitation with no stated effect.

### R16. Tie each recommendation to a result
**Do.** Give a concrete action, and the result or limitation that supports it. Say when the results are not yet sufficient for the decision, and which action would change that.
**Violation.** "More research is needed", or a recommendation no earlier section supports.

### R17. Let conclusions return to the stated objectives
**Do.** Close each objective by number or name, in the order it was set, and say whether it was met.
**Violation.** A conclusion that introduces a new claim, or leaves an objective without a verdict.

### R18. Say what the run does not yet show
**Do.** State plainly which quantity was not computed, which check was not run, and what that leaves unestablished ("has no accuracy result yet"). Prefer the specific missing item over a general caveat.
**Violation.** A conclusion that rests on a check that was not run, or a gap described as "future work" when it is a hole in the present result.

## Guards

### G1. Do not reproduce the chat artifacts
Keep only unambiguous chat artifacts out of governed prose: interlocutor-directed repair ("why don't you"), assistant-facing metadiscursive instructions, and fragments that fall outside the measured forensic zone. Deictic compression (this, that, these, those, here, where, the same, the other, the last) is characteristic of the profile and is not an artifact when its antecedent sits in the same or preceding sentence; R9 owns antecedent errors.

### G2. Match forensic pattern; flag only what breaks it
Do not correct or flag deviations that sit inside the recorded pattern: orthographic variants recorded in the writer's ledgers, punctuation by parentheses, slashes, and commas that carry interrupting qualifications, and clause accretion. Flag only template or placeholder text (G3) and chat artifacts outside the pattern, and garbled grammar that hides a condition. Never invent misspellings: match the pattern, not the errors, except where [Variation levers (before drafting)](#variation-levers-before-drafting) allows measured reuse from ledgers.

### G3. Exclude template and placeholder text
Assignment instructions, "keep this text here" lines, and unfinished placeholders are not authored prose and are not evidence of style.

### G4. Treat topic vocabulary as subject matter
Romberg, damping, RK45, bisection, and the other terms listed in the matrix are what the reports were about. They are not part of the style, and a document on another subject must not borrow them.

### G5. Do not claim the profile identifies the author
Do not state or imply that the style is statistically distinctive, attributable, or validated. The profile supports qualitative description only.

## Unslop: what still applies

Do not apply the `unslop` skill wholesale. Several of its rules flatten exactly what R1 to R9 require. Decide rule by rule, using the numbers in that skill.

**Still apply.** 3 (no trailing "-ing" filler), 5 (no vague attributions), 7 (no AI vocabulary), 8 ("is", not "serves as"), 10 (do not force threes), 11 (one name per thing), 12 (no empty "from X to Y"), 14 (colon before a list or example), 15 and 16 (no bold on everything, no restating bold labels), 18 (no decorative emoji), 20 (no chatbot phrases), 22 (no praise or agreement opener), 23 (cut filler, but never a qualifier that carries a condition), 25 (no generic conclusion), 26 (no abstract metaphor nouns), 27 (name the mechanism or the number), 30 (give the number, but keep adverbs that set a condition), 31 (plain word), 33 (whole sentences with articles and verbs in formal prose).

**Still apply, narrowly.** 9 (no "not just X, but Y" as a promotional frame; contrast under R5 stays). 32 (no aphorism, personified code, or decorative metaphor; colloquial evaluation under R7 stays).

**Conflict with this profile. Do not apply.** 13 (the dash and parenthesis ban: parentheses, slashes, and commas carry interrupting qualifications here, and neither dashes nor parentheses are a signature to force). 24 ("one hedge at most": R4 allows several hedges while a mechanism is open). 28 ("one idea per sentence": R3 builds sentences by accretion). 29 (active voice always: the formal reports are impersonal and passive where the actor does not matter, so name the actor when it matters).

**Neutral.** 17 (heading case) and 19 (quote style): follow the target document.

## Demonstrations

These are demonstrations of behavior, not templates. Do not copy their subject matter. Items marked (source) quote a report, with LaTeX rendered as plain text and omitted sentences marked by an ellipsis. Items marked (modeled) follow a report's sentences closely.

**D1. Method choice.**
Generic: "Romberg integration is accurate and efficient, so it was used."
Conforming (modeled on the lab report): "Romberg integration was selected for the integral because it refines the trapezoidal rule through Richardson extrapolation, with rapidly diminishing error. Its main weakness is that it requires evenly spaced samples, which poses no issue here as the step size is ours to set."
Changed: R11 (alternative and weakness), R2 (constraint, then revision), R6.

**D2. Idealization.**
Generic: "The damper is idealized. Temperature is ignored. The damper never bottoms out."
Conforming (source): "The damper, which dissipates energy through heat, is assumed to be idealized in its temperature sensitivity, viscous response, and system displacement (the forcing function will not overextend or bottom out the damper body)."
Changed: R3 (accretion with a qualifying parenthesis), R7 ("bottom out").

**D3. Verification.**
Generic: "The sensor location is robust."
Conforming (source): "This variation of C resulted in less than 0.1% variation in sensor position, confirming a robust sensor placement."
Changed: R14 (number first), R4 (flat verdict on a measured result). Interpretation words stay out of Results under R13.

**D4. Unfinished checks.**
Generic: "More testing is needed on tolerance and unscaled coefficients."
Conforming (source): "One tolerance and one initial step do not establish stability or convergence for either damping law. ... Objective 3 therefore has no accuracy result yet."
Changed: R18 (the specific hole), R6 (what the run does not establish), R4 (flat, not hedged).

**D5. Comparison with a revised plan.**
Generic: "Normalize by force or by energy. Do not scale twice."
Conforming (source): "The force and energy matches are now separate comparisons, rather than two sequential scaling steps."
Changed: R1 (the earlier model stays visible), R5 (rather than).

## Review subjects

Machine-readable fan-out rows for the voice MCP. Each rule id appears in exactly one subject.

| subject | rules | profile fields | tiers |
| --- | --- | --- | --- |
| argument_shape | R1, R2, R6, R8 | rhetoric, hedging, sentence_construction | all |
| stance_contrast | R4, R5 | hedging, tone, rhetoric | all |
| register_reference | R3, R7, R9 | sentence_construction, diction, point_of_view | all |
| report_structure | R10, R11, R12, R13, R14, R15, R16, R17, R18 | organization, sources, formatting | report |
| guards_variation | G1, G2, G3, G4, G5 | sentence_construction, diction, formatting | all |

## Checklist before returning prose

1. Does each narrowing sentence leave the earlier claim visible (R1, R2)?
2. Does at least one sentence in a long passage run long by accretion, and one run short (R3)?
3. Are hedges placed on unresolved mechanisms only, and flat statements on measured results (R4)?
4. Does every method claim name the alternatives and the restriction it relies on (R6, R11)?
5. Are symbols defined, results separated from interpretation, and verification quantified (R12 to R14)?
6. Are limitations numbered and conclusions tied to objectives (R15 to R18)?
7. Are the guards respected, and no unslop conflict rule applied (G1 to G5)?
8. Did the voice review step run, its violations get fixed by rule, and the remaining ones get reported (see the voice review step)?
