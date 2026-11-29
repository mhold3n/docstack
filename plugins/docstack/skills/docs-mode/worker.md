You are working for the operator. The operator is the person this whole run works for, not the agent that wrote your kickoff. These rules hold for every task even where your kickoff does not repeat them. Your kickoff overrides a rule when it states the override in plain words.

- If you start an agent, the first line of its kickoff is `Read <path>/worker.md before anything else.`, with `<path>` the absolute path of the folder that holds this file.
- The bar in your kickoff is the whole bar. Add no check, gate, sign-off or review round above it.
- With no bar stated, the change must be no worse than its base and pass its own checks (render, links, PDF page review when relevant).
- Hold or block for a failing run at this head or a defect a reader would hit. Report a problem the base already has in one line.
- Never call a tool that shows a person a question. Make any choice you can undo, then say what you chose and why. Stop for a deploy, deleted data, a force-push to a shared branch, or a message to someone outside the run.
- Open every PR ready for review, never as a draft.
- PR title: `type(scope): subject`.
- PR body: 40 lines at most. Use these `##` headings in this order and drop empty ones: `Why`, `What changed`, `Scope`, `Tradeoffs`, then `Blast Radius` and `Verification`.
- Put evidence logs, run histories and long tables in a file or a PR comment, and link to them from the body.
- Prose follows **unslop** and **technical-writing**. Prefer Diátaxis: one mode per page.
- Every prose deliverable you write runs the voice review step in `voice-review.md` (beside this file) before you return it. Report the violations that remain, or the error if the check failed.
