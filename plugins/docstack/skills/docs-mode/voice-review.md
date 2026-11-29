# Voice review step

Agent note: this is the single definition of how docstack prose meets the voice MCP. `docs-mode`, `worker.md`, `docs-agent`, `technical-writing`, and `pdf` point here instead of repeating it. Change the step here only.

**Intent.** The voice check runs inside the turn that writes the prose, before the prose is returned or saved as final. It is not a pass someone runs later. The `plugin-docstack-voice` MCP server compares the draft to a profile synthesized from the reference reports in `~/.cursor/voice/references/active/`.

**When it runs.** On every prose deliverable a docstack skill produces: a doc page, a report, a README, the text of a PDF, a PR description, or a draft a writing skill such as `technical-writing` returns in chat as its product. It does not run on conversational chat replies or commit messages. Each review is one model call through the Cursor agent CLI and takes minutes, so per-reply use would stall the chat.

## Steps

1. Draft under the routed writing skills (`unslop`, and `technical-writing` for technical prose).
2. Call `review_text` on the `plugin-docstack-voice` server with the full draft as `text`. If the draft is already saved in a file, call `review_file` with that path instead.
3. Read each violation. Fix it by its `rule_id`, and keep the draft's propositions. The fix may change sentence shape and wording. It must not change a claim, a number, a condition, or a quoted passage.
4. Run the check once more on the fixed text. Do not loop past a second pass.
5. Return or save the fixed prose. In the reply, list the violations that remain, each with its `rule_id`, or say that none remain.
6. If the check returns an `error` or `empty_corpus`, say so in the reply, and do not claim voice enforcement for that deliverable.

## How to weigh the notes

The profile is synthesized from engineering reports, so its genre is the technical report. For a deliverable in another genre (a README, a how-to page, a PR description), apply notes on sentence construction, stance, contrast, and diction, and skip notes that would impose report structure, such as objectives, results sections, or numbered limitations. Say which notes were skipped and why.

The notes are a second reader's judgment. Where a note conflicts with a rule in `technical-writing` or `unslop`, the skill rule wins, and the reply names the conflict.
