# AGENTS — hard rules (read every session, then go)

These are user-law, not etiquette. Violating them has cost boxes and hours.

1. **No on-push CI.** `workflow_dispatch` and `schedule` only, NEVER
   on-push: push-triggered builds were removed because high-frequency
   dev cycles launched jobs constantly (2026-08-24, REASONING.md R28) —
   scheduled/dispatch automation remains fine. All workflows run with
   `concurrency: 1`. Need a manual run? `gh workflow run <name>`.
2. **Bounded CLI only, always.** Every `llama-cli` invocation: `-n`
   (token cap) AND `-st` (single-turn — b1060x+ builds are REPLs; a hung
   REPL over ssh outlives the session and can wedge the whole box, see
   REASONING.md R9/R11). Prefer `llama-completion` / `llama-bench`.
   Never a CLI with unbounded output, and never local CLI work that can
   overlap a CI run on the same machine.
3. **CUDA 12.x only.** 13.x dropped sm_60/Pascal — the reason this repo
   exists. Never upgrade the toolkit.
4. **No secrets in code or git.** Everything on the boxes installs via
   apt. The ONE secret in use — the `RELEASE_TOKEN` fine-grained PAT —
   lives only as a GitHub repo secret (Contents R/W, this repo only) and
   only in the publish step's `env:` (REASONING.md R27/R19).
5. **Python3 scripts.** Non-trivial logic = `scripts/*.py` (stdlib only).
   Bash for thin glue only (see REASONING.md R18).
6. **Hosts.** No self-hosted runners exist anymore (the old runner LXC
   is offline indefinitely — do not plan around it; the hosted
   build-only workflow is self-sufficient, R33). SSH from
   the dev box reaches the service host: read-only checks are fine;
   NEVER start/stop/restart its `llama-cpp` service except at a
   deliberate user-directed step (it serves the model agent sessions
   run on).
7. **Public repo: no PII in tracked .md.**
   No hostnames, IPs, or credential facts in
   any .md that gets pushed — scrub at the user-review gate, and prefer
   not to write them in the first place.
8. **Docs discipline.** Forward plans & the next task →
   `HANDOFF.md` only (rewrite it each session; delete stale
   content). Durable findings, decisions, rejected paths → append one
   entry to `REASONING.md` (grep it BEFORE exploring a problem). This
   file (AGENTS.md) = rules only; keep it at this size.

First actions of any session: read `HANDOFF.md` (maintainer-local,
gitignored), then re-derive
live state: `git log --oneline -5`, `gh run list --limit 5`, and
a read-only service-host check (uptime + models endpoint). Commit after
each task.
