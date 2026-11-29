# Voice review step

Agent note: this is the single definition of how docstack prose meets the voice MCP. `docs-mode`, `worker.md`, `docs-agent`, `technical-writing`, and `pdf` point here instead of repeating it. Change the step here only.

**Intent.** The check runs inside the turn that writes the prose, before the prose is returned or saved as final. It is not a pass someone runs later. The `plugin-docstack-voice` server judges the draft against the same rules the drafting agent was given, so the two cannot disagree about authority.

**Authority, highest first.**
1. The rules in `../technical-writing/SKILL.md`: R1 to R18, G1 to G5, and its "Unslop" section. The server reads this file at review time. Rule ids in the result are these ids.
2. `unslop`, only where the technical-writing "Unslop" section keeps a rule.
3. The voice profile, a model-written summary of the reports in `~/.cursor/voice/references/active/`. A profile note that contradicts a rule is dropped by the reviewer and listed in `suppressed_voice_notes`.

**What the server does.** One call returns three kinds of result:
- `kind: "zone"`. A deterministic measurement of the passage against the two reference reports (ledger-filtered text of `Lab1.tex` and `ascexmpl-CPH.tex`): sentence-length mix (R3), hedges (R4), contrast (R5), restrictions (R6), demonstratives (R9), and chat artifacts (G1). A zone result is flagged only when the count is improbable at the passage's length, so a short passage is rarely flagged on rates. The zone is descriptive, not statistical, and it supports no authorship claim (G5).
- `kind: "rule"`. A model-judged breach of a rule id that counting cannot decide (R1, R2, R4 placement, R7, R8, R10 to R18, G2 to G5).
- `kind: "voice"`, with `rule_id: "voice:<attribute>"`. A profile note that no rule contradicts.

**When it runs.** On every prose deliverable that technical-writing governs, as its three tiers define it. It does not run on chat replies, commit messages, API reference, or UI strings. Each review is one model call through the Cursor agent CLI and takes minutes, so per-reply use would stall the chat.

## Steps

1. Draft under the routed skills: `technical-writing` for technical argument prose, with `unslop` where technical-writing keeps it.
2. Run the check in two parts on the `plugin-docstack-voice` server. The model call takes minutes and one MCP request cannot last that long, so do not call `review_text` or `review_file` from a turn.
   - Call `check_zone` with the draft as `text` after each draft. It uses no model and returns at once with the zone results.
   - Call `start_review` with the final draft as `text`, keep the `job_id`, and call `get_review` with it until `status` is `done` or `failed`. Each `get_review` waits up to 25 seconds and returns `running` with `elapsed_sec` if the job is not finished. Starting the same text again returns the running job. Text over 60000 characters is refused, not cut. Review it in sections.
3. Pick which results bind, by deliverable:
   - Report, method justification, analysis write-up: every result binds.
   - README, how-to, doc page, or PR description that carries an argument: R1 to R9 and G1 to G5 bind. Skip R10 to R18 and every zone result except G1. Name what you skipped.
4. Fix each binding violation by its `rule_id`, and keep the draft's propositions. The fix may change sentence shape and wording. It must not change a claim, a number, a condition, or a quoted passage. A zone result says what to move, for example "add a short direct statement". Do not pad or trim to land inside a range. Change a sentence only for the reason its rule gives.
5. Run the check once more on the fixed text. Do not loop past a second pass.
6. Return or save the fixed prose. In the reply, list the violations that remain, each with its `rule_id`, and list `suppressed_voice_notes` in one line. Or say that none remain.
7. If `get_review` returns `failed`, or the result has `error`, say so and do not claim enforcement for the model-judged rules. Zone results in an error reply were still computed and bind. If it has `empty_corpus`, say so and do not claim voice enforcement.

## Conflicts

The reviewer resolves rule-versus-voice conflicts before you see them, so do not arbitrate them again. If a rule in `technical-writing` and a rule in `unslop` collide, the technical-writing "Unslop" section decides. If two rules in technical-writing collide, stop and report the pair, because the skill is wrong and needs an edit. A second pass that re-flags the same rule after a good-faith fix is reported as remaining, not fixed by repeated rewriting.
