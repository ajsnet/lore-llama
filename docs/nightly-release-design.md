# Nightly release design (llama-pascal)

Source of truth for the release pipeline. Implemented and live: the
check job, the in-job publish step, and the `RELEASE_TOKEN` fix are in
`build.yaml`; the promotion lane (`release-latest.yaml`, §4) was
implemented 2026-10-28 (R52/R53) and converted to auto-promotion in
2026-12-05 (R59); `REASONING.md` R27–R30 hold the 403 findings.

## 1. The model

Two workflows. The build lane (`build`) is three phases, and a
successful run automatically triggers the promotion lane
(`release-latest`):

```
 schedule (weekly) / gh workflow run build  [-f llama_tag=bNNNN]
        |
        v
 +--------------------------+
 | check (job 1, ~1 min)    |  scripts/nightly_check.py: resolve max b*
 |                          |  among upstream's recent RELEASES (never
 |                          |  main-branch code), compare to our newest
 |                          |  existing nightly-b*
 |                          |  -> should_build=true|false, upstream_tag
 +------------+-------------+
              | true
              v
 +--------------------------+
 | build (job 2, ~20-30m)   |  cuda 12.9 apt, sm_60, unified binary,
 |                          |  .deb + gate, tarball + .sha256
 +------------+-------------+
              |
              v
 +--------------------------+
 | publish (last step of    |  gh release create|update nightly-b<NNN>
 |   build job, in-job)     |  --target $GITHUB_SHA --prerelease
 |                          |  --latest=false; upload 4 assets; prune to
 |                          |  3 newest nightly-b* (prefix-guarded)
 +--------------------------+
              |
              | on: workflow_run (build success)
              v
 +--------------------------+
 | promote (`release-latest`)| gh release create llama-cpp-b<NNN>
 |                           | download nightly assets, sha256sum -c,
 |                           | re-upload, prune to 3 newest llama-cpp-b*
 +--------------------------+
```

Lanes:

- **Build lane:** versioned prereleases `nightly-b<NNN>`, one per
  green build, `--prerelease --latest=false`. The name "nightly" names
  the artifact class (a regularly-freshened build), not a literal daily
  cadence. A weekly schedule plus manual dispatch drives it; the check
  job skips when upstream hasn't moved. Keep the 3 newest, delete older
  `nightly-b*`. Not a rolling clobbered tag: versioned tags are
  auditable and give the promotion lane a stable download surface.
- **Promotion lane (`release-latest`):** final release
  `llama-cpp-b<NNN>` from a specific nightly. Auto-promoted after a
  successful `build` run, or dispatchable manually. The build's success
  is the gate; GPU validation is the operator's responsibility, since
  GitHub-hosted runners are CPU-only.

Notes carry the upstream provenance (upstream tag + upstream commit +
source-tarball sha256) because `--target` must be a SHA in THIS repo's
object store (the build commit, since a foreign SHA can 422 after a
20-min build — R29.4a).

### Intake rules (check job)

- Upstream target = max b* among recent upstream RELEASES. `releases/
  latest` is a trap: it skips prereleases and upstream marks every b*
  prerelease (R3/R28).
- should_build=false when `nightly-b<upstream>` already exists here.
- The check job is the place frequency policy lives (weekly cron today).
- `nightly_check.py` and `build.py` share tag resolution so check and
  build never diverge on "latest" (R3 invariant; extraction in R29.5).

## 2. The 403 and the token split (evidence in R27/R29/R30)

`gh release create/upload` under `GITHUB_TOKEN` with `contents: write`
declared 403'd on every releases-API call ("Resource not accessible by
integration") — this account, repo not a fork, no org; no public doc
pinned the exact trigger. A fine-grained PAT works. Consequences:

- **`RELEASE_TOKEN`** = fine-grained PAT, scope this repo ONLY,
  Contents Read+Write. Repo secret. Used ONLY in the publish/promote
  step's `env: GH_TOKEN: ${{ secrets.RELEASE_TOKEN }}` — and there it
  covers every release call in that step, including reads (`gh release
  list` for the prune). No other step sees it.
- Workflow `permissions:` stay `contents: read` everywhere. Never put
  the PAT in a permissions block or in any other step.
- A PAT 403 on a release call is NOT automatically a scope problem
  (R30: "personal access token" 403s happen on a transient token state;
  the message reads like "no access" — verify timing/history before
  touching scopes or the invocation).
- Fallback (rejected, heavier): self-hosted GitHub App installation.

## 3. build.yaml (implemented, R29; renamed and scheduled R59)

1. **Check job:** `python3 scripts/nightly_check.py
   --upstream ggml-org/llama.cpp` (stdlib + `gh api`), prints
   `should_build` / `upstream_tag` to `$GITHUB_OUTPUT`. Read calls run
   under the PAT (design §1a assumed a default-token read — R27/R29
   showed release reads 403'd under the JWT too; PAT reads are proven
   fine).
2. **Build job:** unchanged except `needs: check` + gating `if`;
   `llama_tag` input = explicit backfill tag, empty/`latest` = check
   resolves.
3. **Publish — a step of the build job, not a job** (R28): generate the
   4 upload files (`.deb`, `.deb.sha256`, `llama-bins-bNNNN-cuda
   .tar.gz`, `.tar.gz.sha256`, bare names so `sha256sum -c` works next
   to each), create-or-update the release, upload, then prune to the 3
   newest `nightly-b*` (explicit sort by publishedAt — lexical tag
   sort is wrong for b9 vs b10). The 4 files are the .deb, the tarball
   `llama-bins-b<NNN>-cuda.tar.gz`, and each file's `.sha256`.
4. **No per-run artifacts at all** (R28): the releases ARE the
   distribution surface. Publish-death consequence: re-dispatch rebuilds
   (the release doesn't exist, so check says build) — only a partial
   create-then-prune could leave drift, and `--clobber` self-heals that.
5. **Schedule:** `on.schedule: cron: "0 4 * * 0"` (weekly Sunday
   04:00 UTC). The check job no-ops if upstream hasn't moved, so the
   cron usually does not create a new release every week.

Rule inheritance (untouched by the conversion): concurrency 1,
`ubuntu-24.04` pin, no rebuild in the publish path, bounded CLI only.

## 4. Promotion (`release-latest`, implemented 2026-10-28, R52/R53; auto-promoted R59)

`release.yaml` was a pre-R28 fossil (it downloaded RUN-artifacts, which
build no longer uploads — R52) and is REPLACED by
`.github/workflows/release-latest.yaml`. The lane triggers on
`workflow_run` for the `build` workflow (conclusion == success) or via
manual `workflow_dispatch`. Steps: resolve target (input `tag`, default
= newest `nightly-b*` by publishedAt) → `gh release download
nightly-b<NNN>` (the RELEASE is the source, not a run) → `sha256sum -c`
gate on all four assets → `gh release create llama-cpp-b<NNN>` (final,
`--target` = the nightly's targetCommitish = this repo's build SHA,
R29.4a) → `--clobber` upload of the same 4 assets (re-runs idempotent)
→ retention: keep the 3 newest `llama-cpp-b*`, prune the rest
(prefix-guarded, identical pattern to the nightly prune). ALL release
calls — reads AND writes — run under the RELEASE_TOKEN PAT; the old
file's `github.token` was wrong (R27: JWT release calls 403 on this
account). Nightly is NOT deleted (own retention policy). Git tag is
created by `gh release create`; no git credentials needed. Sizing:
assets are ~75 MB total post-R42, so the lane is a download+reupload,
not a rebuild. CUDA-on-hosted-runner testing stays a frozen future
nice-to-have; the release notes state that GPU validation is the
operator's responsibility.

## 5. Governance

- AGENTS.md rule 1 permits schedule/dispatch; the ban that remains is
  on-push only (R28). The weekly cron and `workflow_dispatch` are the
  only triggers.
- Push governance: direct pushes, no branch protection — deliberate
  for a single-user project; revisit only if a public userbase
  justifies the tooling.
