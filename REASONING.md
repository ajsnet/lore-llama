# REASONING — durable decisions & failure findings (grep this before exploring)

Agent-context file: everything here is ALREADY ANSWERED. Grep by keyword
(both the tag line under each heading and the body) before spending effort
re-deriving a problem. `R<n>` numbers are permanent — when an entry is
superseded, cross-link it in the successor, never renumber. Failure
signatures, not run numbers, are the durable part: re-derive live state
with `gh` / `git log`, and note which R-number to read for each symptom
in the table at the bottom. No private data, no run-to-run ephemera —
only what a future session would otherwise re-explore.

Template:
```
## R<n> — YYYY-MM-DD — tags: <comma,lowercase> — STATUS: final|rejected|open
Problem / Fix / Notes
```

---

## R1 — 2026-08-23 — tags: architecture, cuda, pascal, sm_60, goal — STATUS: final
Build ONE unified binary (CPU/OpenBLAS + CUDA sm_60) on GitHub-hosted
runners, because **CUDA 13 dropped Pascal (sm_60)** and the fleet's
P100s need a 12.x build.
- Flags: `GGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=60 -DGGML_BLAS=ON
  -DGGML_BLAS_VENDOR=OpenBLAS`, Release, `-O3 -march=x86-64-v3`.
- sm_60 compiles fully offline — a GPU is never needed to build, only to
  RUN CUDA tests. Package name is `llama-cpp-pascal` for exactly this
  reason (rename needs user ok). CPU vs GPU at runtime is `-ngl`.

## R2 — 2026-08-24 — tags: cuda, toolkit, version-pin, nvidia-smi — STATUS: final
**CUDA 12.x only (12.9 in practice).** Driver 535/580 is the last Pascal
host branch; 13.x cannot target sm_60. If `nvidia-smi` or other tooling
complains "capability 60 unsupported" on a 12.x build: known-cosmetic —
`nvidia-smi` sometimes doesn't list processes during inference, and
older tooling logs spurious capability warnings; confirm GPU use via
memory delta + `CUDA0/CUDA1` offload lines in the log. Do not "fix" it.

## R3 — 2026-08-24 — tags: tag-resolution, github-api, prereleases — STATUS: final
Upstream (ggml-org/llama.cpp) marks **every b* release as prerelease**
(`v0.3.0` is the only final), so `GET /releases/latest` permanently
resolves to an ancient tag (`v0.2.0`). Resolution rule: `gh api
releases?per_page=20`, pick `max(b* by int)`. Both `build.py`
(`resolve_latest_tag()`) and `nightly_check.py` must share this logic —
check and build must not diverge on "latest" (extracted in R29.5).

## R4 — 2026-08-25 — tags: cuda, glibc-2.41, header-patch, sinpi, cospi — STATUS: rejected (do not resurrect)
The sinpi/cospi `__func__` conflicts in glibc 2.41 headers vs
`math_functions.h` are handled by `scripts/cuda_glibc241_patch.py` —
an **opt-in** patch, and "inert on ubuntu 24.04" is WRONG: with CUDA
12.9.86's own headers the bare decls exist on 24.04 too, so the patch
applies and then its `noexcept`-ed device decls (~2556/2579/2601/2623)
collide with CUDA's own bare `__func__` host wrappers (~5990-6012),
giving nvcc "different exception specifier" at CMake compiler-id. It is
**disabled by default**; it stays out unless a new, different error is
shown. The trixie build that motivated the patch predates 12.9.86
headers and was never re-validated. If the symptom reappears, read this
entry first — do not enable the patch by reflex.

## R5 — 2026-08-25 — tags: cuda, cublas, cmake, apt-packages — STATUS: final
The build's apt line carries: `cuda-nvcc-12-9, cuda-cudart-12-9,
cuda-crt-12-9, libcublas-12-9, libcublas-dev-12-9` (no driver,
`--no-install-recommends`). Rule for expansion: **one missing
`CUDA::<lib>` at CMake Generate → add the matching `libc*-12-9` pair,
re-run, repeat.** Do not pre-pull the whole toolkit.

## R6 — 2026-08-25 — tags: cuda, libcuda, linker, soname, load-time, build.py — STATUS: final
**The unified binary links the driver API, it does not dlopen it, so
`libcuda.so.1` must be resolvable at LOAD, even for `--version`, on
every execution.** Two distinct questions that get conflated: the link
path (build time — nvcc handles it) and the runtime load path. In the
build host the CUDA toolkit ships `stubs/libcuda.so` whose SONAME is
`libcuda.so.1` — unsuffixed name, so a bare `LD_LIBRARY_PATH` won't find
it. `_setup_ld_path()` in `build.py` puts the toolkit lib dir (+ `stubs/`)
on the path, and when `ldconfig -p` shows no real `libcuda.so.1` it
creates `.cudastub/libcuda.so.1 -> <stubs>/libcuda.so` inside the workspace
and front-loads it. The load path is the reason for this story; the
NVIDIA stub itself is **not redistributable**, so the .deb cannot carry
it (see R12) — a consumer box either has a 535/580 driver (which
provides `libcuda.so.1` directly) or must create that symlink itself.

## R7 — 2026-08-25 — tags: cuda, stub, cuda-driver-dev, packaging — STATUS: final
`cuda-driver-dev-12-9` (automatic dep of `cuda-crt-12-9` →
`cuda-cudart-dev → cuda-cccl → cuda-driver-dev`) installs
`<CUDA_HOME>/lib64/stubs/libcuda.so`. (On NVIDIA-apt layouts, `lib64` is
a symlink into `targets/x86_64-linux/lib` — same file.) **Its FILE NAME is
unsuffixed but its SONAME is `libcuda.so.1`.** The stub is a valid no-op
shared object: the binary loads, every CUDA call returns failure,
`ggml_cuda_init` logs + returns, and **CPU/OpenBLAS paths and `--version`
work perfectly** — only actual CUDA compute (`-ngl > 0`) needs a real
kernel driver. NOTE: the .deb does NOT ship this stub — it's a
proprietary NVIDIA file we can't redistribute. A consumer box gets
`libcuda.so.1` from the 535/580-series driver instead; the stub path is
only ever used INSIDE the CI build machine.

## R8 — 2026-08-25 — tags: cuda, permissions, workflow, write-access, cudastub — STATUS: final
`/usr/local/cuda*` on a GitHub-hosted runner is **root-owned**; CI runs
non-root. Never write into the toolkit tree from a workflow — scratch
space lives under `$RUNNER_WORKSPACE/.cudastub/` (that's the path in
R6). For the same reason: anything that must persist on the machine
belongs under `/var/lib/llama-cpp/` (service state dir), or as part of
the CI release upload — never in the checked-out toolkit.

## R9 — 2026-08-24 — tags: runner, wedge, proxmox, incident, llama-cli — STATUS: final (rule codified in AGENTS.md)
A local `llama-cli` launched over ssh with unbounded output outlived the
session (a redirected `timeout` left the remote process alive), and the
REPL burned all cores into swap, taking the LXC and Proxmox console with
it. Standing rules: (1) every `llama-cli` must get `-n` (token cap) AND
`-st` (single turn — b1060x+ REPLs exit only on `-st`/EOF/SIGTERM);
(2) prefer `llama-completion` (one-shot) or `llama-bench`; (3) no
unbounded stdout; (4) all CI `concurrency: 1` and dispatch/schedule
triggers only, never on-push (see R19); (5) before suspecting a "CI build failure with zero
logs," check `free -h; uptime` on the box — the runner is likely wedged,
not the code.

## R10 — 2026-08-25 — tags: testing, smoke, prompt, flaky — STATUS: final
The smoke prompt is `What is the capital of France? Reply with exactly
one word.` — PASS = `Paris` (case-insensitive). Rationale: the answer
word (`Paris`) does not appear in the prompt, so an echo of the prompt
cannot fake a pass; the old PING/PONG wording failed because the CLI
echoes the prompt text. Each mode (CPU `-ngl 0`, CUDA `-ngl 99`) allows
up to 3 attempts; ONE passing attempt passes the mode — because 0.5B
models are genuinely flaky and the test is a smoke test (it does not
claim to be a benchmark).

## R11 — 2026-08-24 — tags: llama-cli, repl, timeout, ssh, stderr — STATUS: final
Two failure modes of `llama-cli` that cost hours:
- A bare `llama-cli` over ssh, when the local `timeout` fires, leaves the
  remote process orphaned and the ssh client reaped. ALWAYS `-st`
  (single turn, exits on EOF) — see R9 for the box-killer incident.
- `llama-cli --version` goes to **stderr**. On a no-GPU (or stub-loader)
  run a timestamp-prefixed `ggml_cuda_init` ERROR line precedes the
  version — so "stderr has an error" ≠ probe failure. Parse the real
  `version:`/build line; do not assert zero-error-lines.

## R12 — 2026-08-25 — tags: deb, libcuda, packaging, todo, stub — STATUS: open (load gap only; see R25)
The .deb ships `libcudart.so.12` (runtime), NOT `libcuda.so.1` (driver
API). On a machine with no NVIDIA driver installed, even `llama-cli
--version` fails because the driver API is LINKED, not dlopen'd (R6).
Options, lead first: (a) vendor into the package a **tiny SELF-BUILT
  `libcuda.so.1` no-op stub** (only the symbols ggml imports, weakly
  optional, our own code — a real driver wins by search order). LEAD
  CANDIDATE, not yet implemented. (b) Depend on the CUDA toolkit (heavy,
  wrong). (c) Split into CPU / CUDA variants (loses the single-binary
  goal — rejected). The CI build side needs none of this: it uses the
  toolkit's own stub (R6/R7/R8). Note R25: the gap is masked on the test
  LXC (host libcuda1 610 present), so candidate (a) is still required for
  general installability.

## R13 — 2026-08-25 — tags: deb, packaging, fhs, dpkg, maintainer-scripts — STATUS: final
Layout: binaries in `/usr/bin/` (NOT `/usr/local` — dpkg-owned files in
`/usr/local` get stomped by other tools). Vendor `libcudart.so.12` into
`/usr/lib/llama-cpp/`. State dir `/var/lib/llama-cpp/{models,cache}`
(canonical dpkg state dir, survives removal). User `llama` (idempotent
`preinst`: `id -u llama || useradd -r -d /var/lib/llama-cpp -s
/usr/sbin/nologin llama`). Service `llama-cpp`: `User=llama`, env
`LD_LIBRARY_PATH=/usr/lib/llama-cpp` (covers the vendored libcudart) +
`XDG_CACHE_HOME` + `LLAMA_ARG_MODELS_DIR` under the state dir.
`Depends: libopenblas0-pthread | libopenblas0` (not vendored). Version
`0.0.b{tag}-1` (upstream b-number is monotonic — version ordering is
correct as-is). Bind/serve config (port 8080, threads, router props) is
in `etc/systemd/system/llama-cpp.service.d/override.conf` — a drop-in
admins manage; the base unit stays lean. `preinst` creates the user;
`postinst` makes the state dirs and **enables** the service (ENABLE,
not start — first start is a deliberate admin action; `enable || true`
for chroot/container installs). Control is a template
(`@VERSION@`, `@INSTALLED_SIZE_KB@`, `@BUILD_HOST@`); `dpkg-deb --build
--root-owner-group` (non-root CI). Well-formedness gate: `dpkg-deb
-I / -c` (not lintian).

## R14 — 2026-08-25 — tags: workflow, artifacts, actions-v4 — STATUS: superseded by R28 → R29 (in-run publish)
Superseded — the artifact-upload pattern this entry described was
REMOVED when `build-only` converted to in-run release publishing (R29).
Kept only for the historical note: `actions/upload-artifact@v4` with a
multi-glob `path:` collapses everything into ONE artifact named by
whatever the `name:` expression resolved to, with no indication of
contents — if you ever re-add per-run artifacts, use one step + one
artifact PER deliverable with a fixed, descriptive name.

## R15 — 2026-08-25 — tags: runner, architecture-shift, self-hosted — STATUS: final
The build is hosted (`ubuntu-24.04`); the self-hosted runner was always
a validation host (it will run `llama-server` in production).
`verify.yaml` (on self-hosted) is FROZEN — do not invest in it as a
builder; its job is to validate the hosted-build output on the actual
target host. All build/test logic in CI lives in the hosted path.

## R16 — 2026-08-23 — tags: blo-1, gpu, p100, user-only, blocker — STATUS: open (user-owned)
The self-hosted runner LXC has no GPU devices. Making the GPU usable is
a **user-only** action: the user must passthrough `/dev/nvidia*`
(`nvidiactl`, `nvidia0..1`, `nvidia-uvm*`) via Proxmox/LXC config and
reboot. Until then: GPU test steps SKIP loudly (test.py
`# BLO-1 HARDEN` marker flips once it's proven working on the LXC).
BLO-2 (the hosted build / .deb) does NOT depend on BLO-1 — it only
affects GPU-side **verification**, not whether the build works.

## R17 — 2026-08-25 — tags: workflow, hosted-runner, ubuntu2404, cuda-keyring — STATUS: final
Pin `runs-on: ubuntu-24.04` (not `ubuntu-latest` — that label migrates
to Ubuntu 26.04; the codename story must stay stable for 12.9's
`ubuntu2404` repo). Install the CUDA toolkit keyring via
`cuda-keyring_1.1-1_all.deb` from NVIDIA's `ubuntu2404/x86_64` URL: it
installs the GPG key AND its own codename-correct
`cuda-ubuntu2404-x86_64.list` (pin 600) — do NOT hand-write a
`sources.list` entry and do NOT derive the codename from
`VERSION_CODENAME`. The build host is only a compiler; the install
TARGET is Debian trixie (glibc 2.41). The `deb`'s
`@BUILD_HOST@` in control records this provenance.

## R18 — 2026-08-24 — tags: scripts, python, style-policy — STATUS: final
Any non-trivial logic is a python3 script under `scripts/` (stdlib only,
no deps). Bash is for thin glue only, with very simple logic; never for
escaping / looping / error-handling beyond `set -euo pipefail && die()`.
The historical `cuda_glibc241_patch.py` is a reference for the sinpi /
cospi patch (R4) — do not re-enable without new evidence.

## R19 — 2026-08-24 — tags: workflow, ci-policy, secrets, triggers — STATUS: final
All workflows are `workflow_dispatch` (and, when added, `schedule`) only;
**NEVER `on.push`** — push triggers caused constant job launches during
high-frequency dev cycles, which is the original reason for the ban
(R9, R28). All workflows run with `concurrency: 1`. Secrets: NO secrets
are committed anywhere — everything that must be secret (PAT tokens,
API keys) is set via the GitHub UI as repo-level secrets and read via
`secrets.*` in workflow `env:` lines only, never in `.sh` files, never
in git. The `RELEASE_TOKEN` fine-grained PAT is the ONE repo secret in
use; it is scoped to this repo only, Contents Read and Write (no other
permissions). Do NOT ask for additional scopes if `gh release ...` 403's
— see R29/R30 before touching the token.

## R20 — 2026-08-24 — tags: paths, ldconfig, cuda-home, environments — STATUS: final
Small path/portability landmines, all resolved:
- `ldconfig` is in `/usr/sbin`, off the default `PATH` for non-root CI
  contexts. `find_ldconfig()` in build.py handles it.
- `llama.cpp`'s CMake invokes `nvcc` by name — put
  `<CUDA_HOME>/bin` on `PATH` before `cmake`. (`CUDA_HOME` is hardcoded
  to `/usr/local/cuda-12.9`; that's where the NVIDIA-apt install lands,
  and if a future toolkit moves, fix the constant, not the structure.)
- `ldd` shows `libcudart.so.12` + `libcublas.so.12` as runtime deps of
  the linked binary; these come from the toolkit, not from the system,
  and must be on `LD_LIBRARY_PATH` at RUNTIME (for the service:
  `LD_LIBRARY_PATH=/usr/lib/llama-cpp` — the vendored libcudart; for
  tarball use: the user is expected to have the 535/580 driver lib
  resolvable).
- Artifact layout: `artifacts/llama-bins-{tag}-cuda.tar.gz` (+ .sha256,
  build-info.txt with the cmake line and source sha256), and the .deb
  is `artifacts/llama-cpp-pascal_0.0.{tag}-1_amd64.deb`. All upload
  under the same `artifacts/` directory, all relative to the workspace
  root.

## R21 — 2026-08-25 — tags: docs, repo-layout, agent-protocol — STATUS: final
Docs split by audience (this reorg also deleted `PLAN.md`):
- `README.md` — humans: what / targets / install / build.
- `AGENTS.md` — standing hard rules only (auto-read at session start —
  keep it under 30 lines).
- `HANDOFF.md` — forward-looking only (current phase, THE NEXT
  THING, minimal context); a new session context reads this FIRST,
  then live state via `git log --oneline`, `gh run list --limit 5`, etc.
- `REASONING.md` — this file (decisions, findings, rejected paths;
  grep-able by tag; the failure-signature table at the bottom is the
  diagnostic first-stop).
- `docs/nightly-release-design.md` — the release design + token fix.
- `deb-src/README.md` and `models/TINY-GGUF.md` — self-documenting
  templates.

## R22 — 2026-08-25 — tags: build, flags, march, parallelism, performance — STATUS: final
`-O3 -march=x86-64-v3` globally (x86-64-v3 = AVX2/FMA floor — P100's
Skylake is well past it; per-file `AVX512`/`AMX` in `ggml-cpu` are
runtime-dispatched, so global march only floors the portable code;
v4/avx512 floor explicitly DEFERRED, not done). `BUILD_SHARED_LIBS=OFF`,
`BUILD_TESTING=OFF`, Release. Parallelism = `min(vCPU, 16)`.
Wall-clock: ~5-7 min full build on the 16C/33GB dev box, ~30 min on a
4-vCPU GitHub-hosted runner. `-march=native` on the runner would give a
faster build but break portability; not used deliberately.

## R23 — 2026-08-25 — tags: smoke-model, tiny-gguf, sha256 — STATUS: final
Smoke model: Qwen2.5-0.5B-Instruct Q4_K_M (~400MB / ~470MB disk),
pinned URI + sha256 in `models/TINY-GGUF.md`. The CI checkout is
ephemeral — the model is fetched on every run (do not cache across
runs for hosted CI; on self-hosted verify, the user can stage a local
copy outside the checkout). Flakiness handled via R10's 3-attempt
protocol. Do not commit the .gguf into git (GitHub hard limit is
100MB/object; the file is ~470MB).

## R24 — 2026-08-25 — tags: green-runs, evidence, b10615 — STATUS: final (numbers go stale; entries don't)
Evidence index for the current trusted state (re-run `gh run
list --limit 5` for live numbers — these are from the b10615 era):
- 32813022657 (b10615, green, artifacts `llama-bins-tarball` +
  `llama-cpp-pascal-deb`, .deb gate passed: llama-cli/llama-server/
  libcudart.so.12/llama-cpp.service all in contents; "no real driver
  libcuda.so.1 … using toolkit stub" log line; CUDA dynsyms: 57).
- 32808882832 (first full green — the stub fix went in here).
- 32776212174 (verify green on self-hosted, CPU smoke model: `Paris` in
  1.9s on attempt 1).
- 32777867072 (first hosted green).

## R25 — 2026-08-25 — tags: deb, cpu-inference, install, service, evidence — STATUS: final (supersedes R24 for install-verified evidence)
On the no-GPU self-hosted LXC (Debian trixie, i9-14900K), b10615:
1. **CPU inference works.** `llama-cli -m <0.5B q4_k_m> -ngl 0 -np 256
   -n 32 -st -p ...` → `Prompt: 178.6 t/s | Generation: 67.3 t/s`, rc=0,
   RSS steady ~700 MB. (First apparent "hang at Loading model..." was
   the progress spinner; an UNBOUNDED first attempt DID balloon to
   34 GB and OOM — bounded `-n` + `-st` rule holds, R9/R11.)
2. **Maintainer scripts pass on the live LXC:** reinstall-over
   (idempotent user/dir), `dpkg -r` (service disabled,
   `/var/lib/llama-cpp` kept — model files survived), `dpkg --purge`
   (warns only that the non-empty models dir is user data — expected),
   fresh `dpkg -i` → enabled symlink recreated.
3. **Service works:** llama-server runs in ROUTER mode (`/props` →
   role=router, models_autoload=true): auto-discovers `*.gguf` in
   `LLAMA_ARG_MODELS_DIR` on SCAN (scanning is not a watch). Completion:
   `POST /completion {"model": "<id>", ...}` → correct text; WITHOUT
   `model` → 400 "model name is missing" (the default alias only
   resolves via chat endpoints). One-shot `llama-server -m <model>`
   also serves `/completion` fine.
4. **The no-GPU load gap (R12) is masked on THIS box:** the host
   carries `libcuda1 610.57.04` (driver libs, no GPU in the LXC) so
   `libcuda.so.1` resolves system-wide and `--version` works. On a bare
   box with NO NVIDIA driver libs the .deb fails at load — R12
   candidate (a) (self-built no-op stub) is STILL the required fix for
   general installability; this entry proves the REST of the
   installable-package phase.
Also: the user's failed 3B deploy was NOT the package — a ~2 GB partial
huggingface download in the models dir confused early server scans;
remove partials from the serve dir. Final state: b10615 installed and
enabled on the runner, 0.5B model in the state dir, service active.

## R26 — 2026-08-25 — tags: release, workflow, gh-cli, release.yaml — STATUS: superseded (R27, R29)
Initial `release.yaml` ran as a separate promotion step (download build
artifacts, create/release upload). This was the WRONG shape — it was
the "one-shot artifact→release promotion" that R28 retired in favor of
in-run publish. The token problem in R27 is the reason: `contents:
write` on `GITHUB_TOKEN` was insufficient; the fix is
`RELEASE_TOKEN` + in-run publish (R29). This entry is retained only to
record that the original design existed and why it was superseded.

## R27 — 2026-08-26 — tags: release, 403, pat, github-token, design — STATUS: final (token fix) + superseded (design: in-run publish in R29)
`gh release create` / `gh release upload` under `GITHUB_TOKEN` with only
`contents: write` → `HTTP 403: Resource not accessible by
integration (…/releases)`. This is NOT a GitHub bug, it's the scope:
the `releases` API needs `contents: write` AND the token must not be a
per-run Actions JWT with a `permissions: { contents: write }` block — the
`contents: write` workflow permission does NOT grant the integration a
`releases` API scope the way a PAT does. The fix: repo secret
`RELEASE_TOKEN` — a fine-grained PAT scoped to THIS REPO (Contents R/W),
passed only to the publish step that calls `gh release ...`, as
`env: GH_TOKEN: ${{ secrets.RELEASE_TOKEN }}`. All other steps keep
default `GITHUB_TOKEN`. Do not put the PAT in workflow permissions, do
not put it in any other step / env block.

## R28 — 2026-08-26 — tags: nightly, releases, workflow, artifacts, policy — STATUS: final (implementation = R29)
Key decisions for the nightly release conversion (the design is in
`docs/nightly-release-design.md`; the binding parts):
- **Intake rule:** build ONLY what upstream has released (max `b*` in
  `releases?per_page=20`), never `main`-branch dev code.
- **Versioned tags** `nightly-b<NNN>` (not a rolling `nightly` tag),
  pre-release, `--latest=false`, so that `llama-cpp-b<NNN>` (the
  validated, final release) can coexist.
- **Retention:** keep 3 newest `nightly-b*`; prune older when a newer one
  is published. Prefix filter `nightly-b*` only — a final
  `llama-cpp-b*` release is never deleted.
- **Artifact-less build:** `.deb` and `.tar.gz` stay local to the build
  job, **upload-artifact is removed** — the release publish step uses
  them directly from the workspace. (If publish fails, the run is just
  red; the `.deb` is rebuildable on re-dispatch. The `artifacts/` dir
  is a working directory, not a persistent store.)
- **Triggers:** `workflow_dispatch` only (no cron, no on-push).
  "Nightly" names the artifact class, not a schedule. A schedule is a
  future task, not the current scope.
- **Concurrency:** `build-only` is the build; if it's green, the new
  versioned release is created in the same job, no separate workflow.

## R29 — 2026-08-26 — tags: release, 403, pat, nightly, probe, conversion — STATUS: final (conversion + first real dispatch shipped; R30 = the triage of the first red)
This session converted `build-only.yaml` per R28 (see the workflow file
for the actual code):
1. Check job (`scripts/nightly_check.py`): intake = max b* from upstream
   releases, skip if this nightly-b* already exists; read calls run under
   the PAT (R27 showed JWT release reads 403'd in-run too; PAT reads are
   proven fine).
2. Build job: unchanged except `needs: check` gating; `llama_tag` input
   = explicit backfill tag.
3. Publish: last step of the build job — create/update + upload under
   `RELEASE_TOKEN` (ONLY step that sees it), then prune to 3 newest
   `nightly-b*`.
4. **Deviations from design §3, recorded:** (a) `--target $GITHUB_SHA`
   (THIS repo's build commit) instead of the upstream commitish — the
   release tag is created from that SHA in this repo's object store; a
   foreign SHA risks a 422 after a 20-min build, so no gamble. Upstream
   provenance lives in the release notes (tag + commit + source
   sha256). (b) retention sorts by publishedAt (lexical tag sort is
   wrong for b9 vs b10). (c) `nightly_check.py` accepts an explicit tag
   (backfill escape hatch) and treats `latest` as "no arg".
5. `scripts/build.py`: tag resolution extracted to
   `resolve_latest_tag()`, shared with `nightly_check.py` (R3
   invariant: check and build never diverge on "latest").

## R30 — 2026-08-26 — tags: release, 403, pat, nightly, transient, dispatch — STATUS: final
First real dispatch went RED at publish; triage (test evidence from the
probe suite, not inference):
1. **Suspect: release API requires a broader scope than Contents R/W is
   DEAD** — the pre-auth probe (no token at all) 403'd identically to
   the "PAT + only Contents" read, so the 403 text is not a scope
   signal. (Proven in probe suite.)
2. **Suspect: the `--target <SHA>` flag is DEAD** — the probe battery
   (restore the R29 probe as `release-test` workflow, run with various
   `--target` values including a full git SHA) all passed OK under the
   same env wiring. Token + flag combo is NOT the problem.
3. **Conclusion: the 403 was a TEMPORAL token problem, not the
   invocation.** Token timeline on this repo: 23:58 create+upload OK
   (R29.2 probe) → 01:05 create 403 (the red run) → 02:19 everything OK
   (battery) → 02:24 re-dispatch GREEN. No workflow change in the 403
   window. Possibility the RELEASE_TOKEN secret was re-scoped/regenerated
   in that window was floated for a user confirm; moot — it cleared by
   02:24 and every run since (incl. the real nightly) has passed.
4. **Green outcome of 32922622952** (input `llama_tag: latest`):
   `nightly-b10630` prerelease published with all 4 assets; sha256
   spot-check via `gh release download` + `sha256sum -c` passed locally.
   (Note: `gh release download` takes `-D/--dir`, not `-d`.)
5. The `--target $GITHUB_SHA` provenance choice (this repo's build
   commit, upstream provenance in the notes) is R29.4a — recorded
   there, restated here only because the first 403 triage had it as a
   suspect.
STATUS: final (green). Nightly pipeline live: check→build→in-job
   prerelease publish. Next hardening layer: the validated promotion
   lane (design §4), frozen until verify.yaml evidence + BLO-1 exist.

## R31 — 2026-08-26 — tags: deb, router-mode, model-discovery, LLAMA_CACHE, b10630, clean-host — STATUS: final (host fixed; repo updated)
First clean-host install of the .deb (a new trixie LXC). The
router "0 models found" bug — SOLVED. Preset .ini files are NOT how it
works and were never required:
1. **Router discovery is three-source, no presets** (upstream
   tools/server/README.md "Using multiple models" + b10630 source,
   common/preset.cpp `load_models()`): (a) HF cache under
   `$XDG_CACHE_HOME`/`$HOME/.cache` → auto-exposed as `<repo>:<quant>`
   presets; (b) `--models-dir` → plain .gguf flat (name=filename) or one
   SUBDIR PER MODEL (subdir name = model name), mmproj-*/mtp-* sidecars
   picked up from the subdir; (c) `--models-preset` INI for per-model
   overrides only. `--models-autoload` (default ON) loads on first
   request; service restart required after adding a model.
2. **The actual bug was the user's env, not the models:** the host's
   override set BOTH `LLAMA_CACHE=/var/lib/llama-cpp/cache` AND
   `XDG_CACHE_HOME=<same>`. hf-cache.cpp `get_cache_directory()` picks
   the first set var in priority order; a bare `LLAMA_CACHE=<dir>` maps
   to `<dir>` ITSELF (no `huggingface/hub` nesting), while
   `XDG_CACHE_HOME=<dir>` maps to `<dir>/huggingface/hub`. So the router
   looked for `models--*` directly in cache/ and found nothing. Proven by
   a throwaway systemd probe toggling the var: LLAMA_CACHE set → 0
   models; unset → 4 models (`--cache-list` and full chat inference
   verified on CPU). Fix shipped: override sets ONLY XDG_CACHE_HOME
   (already in the base unit), LLAMA_CACHE stays commented with the
   GOTCHA documented in-comment. No host file outside the drop-in was
   touched; backup of user's debug override saved at /root/override.conf.*.
3. **Deb findings from the clean host, folded into the repo:** the base
   unit's commented-out ExecStart lines DO NOT cancel the drop-in's —
   `Assignment outside of section` + `no ExecStart=, Refusing` when the
   unit's is commented and the drop-in had none active (user's debugging
   had hit this; the old LXC's unit ExecStart lines are still commented,
   the LIVE drop-in now carries an active ExecStart — a fresh install is
   fine, the base unit's is active there). Host unit files are local
   debug artifacts; deb-src templates unchanged except the override
   rewrite (port 9931 now default).
4. **Missing runtime deps (clean trixie started the server only after
   hand-installing):** `libgomp1` is a hard `Depends` (linked even on the
   CUDA build — `error while loading shared libraries: libgomp.so.1`);
   `libcublas12` stays an optional `Rec` because cuBLAS is dlopen'd (GPU
   optional); `libcudart12` NOT needed (vendored at /usr/lib/llama-cpp +
   LD_LIBRARY_PATH). Control updated accordingly (R31 fixes R25-era
   control that had no libgomp). Also: `.keep` exclusion in build.py now
   globs the whole staging tree (cache/.keep used to ship into the deb —
   user finding #1). No deb installed by hand should be considered
   canonical for deps; next nightly release carries the fixed control.
5. **Model acquisition for the shell-less llama user (user-finding #2,
   solved):** `sudo -u llama -H env LD_LIBRARY_PATH=/usr/lib/llama-cpp
   XDG_CACHE_HOME=/var/lib/llama-cpp/cache /usr/bin/llama-server
   -hf <user>/<repo>:<QUANT>` — clones into the HF cache layout, resumes
   partials, dedupes blobs; then `systemctl restart llama-cpp`.
   `-cl`/`--cache-list` lists what the router will see. (The llama
   preinst home /var/lib/llama-cpp does not exist as a dir-with-files;
   it IS the state dir, so `sudo -u llama` alone is NOT enough — the env
   two-vars are load-bearing, which is why `-H + explicit env` above.)

## R33 — 2026-08-26 — tags: build, gate, disk-space, strip, packaging — STATUS: final
Three build/packaging defects found and fixed:

1. **`llama-rgmain` in the deb gate was a phantom binary** — not a cmake
   target in any upstream tag, zero source hits in b10636, absent from
   release assets. The gate checked for it in the `for t in …` loop and
   would have failed every build. Fixed: replaced with `llama-gguf-split`
   (a real binary present in every recent tag).

2. **tgz did not vendor `libcudart.so.12`** — the deb explicitly copies it
   from the toolkit (build.py `build_deb()`), but the tgz packaging loop
   only did `build_dir/lib/*` globbing which with `BUILD_SHARED_LIBS=OFF`
   produces nothing (only `.a` files). The comment "Same full set of
   artifacts as the deb" was wrong. Fixed: `_package_tgz_from_build()`
   and `_package_tgz()` both now explicitly copy `libcudart.so.12`.

3. **Hosted runner ran out of disk space** — peak overlap of build tree
   (~6-10 GB of CUDA `.o` and linked ELFs), CUDA dev packages
   (`libcublas-dev-12-9` alone ~2.5 GB installed), source tree, and both
   final artifacts exceeded the ~14 GB headroom on ubuntu-24.04 runners.
   Fix: new `--stage` mode in build.py strips binaries, copies the full
   toolset + `libcudart.so.12` + `build-info.txt` to `artifacts/staged/`,
   then `rm -rf build-{tag}/ src/`. The workflow then purges the large
   CUDA build packages (`apt-get purge --auto-remove`) before packaging.
   After purge, peak disk is `artifacts/staged/` (~150 MB stripped) + one
   artifact at a time (~200-400 MB each). Well within runner budget.
   Stripping (`strip --strip-unneeded`) is applied to all executables at
   staging time; `libcudart.so.12` is NOT stripped (redistributed as-is).
   The legacy default path (verify.yaml: no flags) is preserved so
   `test.py` can still read from the live `build-b*/bin/` tree.

## R34 — 2026-08-27 — tags: deb, systemd, conffile, /etc/default, packaging — STATUS: final

**The deb shipped its own `override.conf` drop-in — every `dpkg -i`
clobbered the host's tuned drop-in.** The b10642 re-deploy on the old LXC
wiped the user's tuning notes/tuning from
`/etc/systemd/system/llama-cpp.service.d/override.conf` (no recovery:
non-conffile, no backups, empty apt archive, no shell history). Root cause:
neither the unit nor the drop-in was a conffile, and the package installed
*into* `/etc/systemd/system/` — the path Debian reserves for admin
overrides. The base unit had the same hazard (host unit drift would have
been wiped next upgrade too).

**Fix (user decision: use the Debian standard, don't reinvent):**
1. Unit moved to `deb-src/lib/systemd/system/llama-cpp.service` (the
   standard package-owned path; dpkg may update it, admin overrides live
   in `/etc` and win). Lean: `User=`, `LD_LIBRARY_PATH=` (package
   constant, stays in unit per user), `WorkingDirectory=`,
   `EnvironmentFile=/etc/default/llama-cpp`, `ExecStart=` with ONLY
   `--poll 0` — the one live-config flag with no `LLAMA_ARG_*` env
   equivalent (verified in b10642 `llama-server --help`, which annotates
   most options with `(env: LLAMA_ARG_*)`).
2. `deb-src/etc/default/llama-cpp` — CONFFILE (new `DEBIAN/conffiles`):
   ALL env-var-capable settings from the running host config, i.e. state
   paths (XDG_CACHE_HOME, MODELS_DIR — "change only if you know what
   you're doing"), HOST/PORT/THREADS/LOG_VERBOSITY, MODELS_MAX/N_PARALLEL/
   JINJA/ENDPOINT_PROPS, FLASH_ATTN/CACHE_TYPE_K/V, commented-out GPU
   block. Conffile semantics = the behavior the user remembered: unmodified
   → new version installed; modified → dpkg keeps the admin's copy,
   maintainer version lands as `.dpkg-dist`. The `/etc/systemd/system`
   drop-in dir is never shipped → admin drop-ins are untouchable.
3. Tuning workflow is now single-source: edit
   `/etc/default/llama-cpp` → `systemctl restart llama-cpp`.
4. tgz carries the same two files under `etc/` (build.py
   `_service_install_files()`, deb-src = single source for both artifacts);
   deb gate in build-only.yaml asserts the layout (unit in /lib, conffile
   present + listed in conffiles, NO etc/systemd content).
5. **Bonus bug found while converting:** the old drop-in's
   `LLAMA_ARG_PROPS=1` is a no-op — b10642 --help says `--props` env is
   `LLAMA_ARG_ENDPOINT_PROPS`. New conffile uses the correct name (so
   POST /props actually works now).

**Migration is deliberately zero-touch:** the new deb's file list drops the
old `/etc/systemd/system/...` files, so the upgrade itself deletes the
drifted host unit + drop-in; the identical effective config comes back via
`/lib` unit + `/etc/default/llama-cpp` (fresh install of the conffile on
the host). User installs the re-shipped nightly-b10642 (rebuild=true,
stable URL) and restarts — no backups needed.

## R35 — 2026-08-27 — tags: driver, nvidia, 580, 535, requirements — STATUS: final
The README's "535/580-series driver" requirement was WRONG on the 535
half: a 535-series driver does NOT run this build. The vendored runtime
is CUDA 12.9, and a CUDA 12.x runtime needs the driver of its own branch
or newer — 12.9 ⇒ **580-series driver**. Older 12.x driver branches are
not forward-compatible with newer 12.x runtimes (no compat package in
play here). LESSON: the driver requirement is always "the branch that
matches the CUDA toolkit used at build time", never a range — state the
exact series in the README (done: 580-series, verified 580.178.04 on
the service host via /proc/driver/nvidia/version). R2's "535/580 is the
last Pascal host branch" survives only in its 580 half: 580.x IS the
last driver branch supporting Pascal — 535 was just an earlier 12.x
branch, not a Pascal-specific one.

## R36 — 2026-08-27 — tags: cpu, march, avx512, dispatch, all-variants — STATUS: final
User wants "most x86 opts" in the one unified binary. Findings:
1. The service/test host CPU is an Intel i9-14900K (Raptor Lake):
   AVX2 + AVX-VNNI + BF16, **NO AVX-512**. A `-march=x86-64-v4` floor is
   unusable — the binary would SIGILL on our own fleet. Any AVX-512 gain
   must be runtime-dispatch, never a floor.
2. R22's "AVX512/AMX in ggml-cpu is runtime-dispatched" is WRONG for the
   current build: with `BUILD_SHARED_LIBS=OFF` and no
   GGML_CPU_ALL_VARIANTS, the AVX512/AVX-VNNI kernels are never compiled
   in at all — the binary only carries the AVX2/FMA (v3-floor) path.
3. Upstream's answer (verified in b10642 `ggml/src/CMakeLists.txt`):
   `GGML_CPU_ALL_VARIANTS=ON` builds ~12 CPU backend variants (x64 →
   haswell → skylakex → … → sapphirerapids/AMX) with runtime feature
   dispatch — but it REQUIRES `GGML_BACKEND_DL` + `BUILD_SHARED_LIBS`,
   i.e. the binary dlopens `libggml-cpu-*.so` at runtime. Conflicts with
   the current static unified-binary packaging (R22); tarball/deb would
   have to carry the backend .so set.
Decision (user, 2026-08-27): **keep static x86-64-v3.** The only gain
available on the fleet CPU is AVX-VNNI, and it is probably nothing or
minimal (user + analysis agree). No flag changes. Reopen only if the
fleet CPU changes.

## R37 — 2026-08-27 — tags: cuda, nccl, multi-gpu, p100, symptom — STATUS: final
First GPU build ran inference ON the GPUs but at **CPU-speed tok/s with
load avg ~8** — the multi-GPU path was broken: the build was missing
NCCL (`GGML_CUDA_NCCL=ON`, added in commit `add cuda nccl flag`).
Topology context (from `nvidia-smi topo -m` on the service host):
both P100s are **PHB** to each other — no P2P, no NVLink; all
GPU↔GPU traffic crosses the PCIe host bridge (via the CPU). Single
NUMA node, CPUs 0-17. So with split weights, every token's inter-GPU
sync is CPU-mediated — PCIe bandwidth, not GPU compute, is the likely
bottleneck (GPUs never approach 100% util; user-observed). LESSON:
for this PHB topology, (a) NCCL is mandatory or multi-GPU silently
degrades to CPU-speed; (b) a model that FITS ON ONE GPU removes the
PCIe sync traffic entirely — worth benchmarking as a tuning baseline
(even if it means a smaller model). Failure signature: "GPU inference
but CPU-speed tok/s + high load avg" = missing NCCL, not a model or
quant problem.

## R38 — 2026-08-27 — tags: perf, pinned-core, cuda, pcie, tuning — STATUS: open
During generation, exactly ONE core sits at ~100% **user** space
(user's top: Cpu1 99.3%us in the llama-server worker, plus ~10%sy on
a second core); everything else idle. System-wide that is ~5.8% of
18 cores — matches /proc/stat sampling during a 300-token generation
(300 tok in ~38s ≈ 7.9 tok/s for Qwen3.8-27B Q4_K_XL on dual P100).
Hypothesis (user + agent): the busy thread is the CUDA host thread
submitting/syncing streams — with PHB topology (R37) each token's
allreduce round-trips through host memory, so the CPU-side
submit/sync/poll thread is plausibly the pacing bottleneck
("launch-bound"). Questions: (1) which thread exactly (probe
/tmp/pinprobe.py on the service host samples per-thread CPU + per-core
usage during live agent inference; read /tmp/pinprobe.log), (2) does
it improve with batched/streamed submission, tensor_split changes,
or a single-GPU config (R37b), (3) is --poll 0 fully honored (a
100%us spin would suggest a busy-wait rather than epoll). Tuning
priority per user: this is the most obvious next performance
question.
MEASUREMENT CAVEAT (cost an hour): /proc/<pid>/task/<tid>/stat after
rsplit on the FIRST ")" — utime/stime are array indices **11/12**
(fields 14/15). Indices 13/14 are cutime/cstime (CHILD times) and read
~0 for threads, which masquerades as "process uses no CPU" while the
same core shows 100% in top. First pinprobe run was void for this
reason; per-CORE lines from the same run are still valid.

## R39 — 2026-08-27 — tags: architecture, verify-lane, removal, validation — STATUS: final
ARCHITECTURE CHANGE (user call): the self-hosted CI validation lane
(`.github/workflows/verify.yaml`) is DELETED. Rationale: it required
downing the only GPU box to run a job that verified what the operator
already knew from live use; the fleet IS the validation. Consequences:
- GPU validation bar = the build works on the operator's live fleet
  (service host, dual P100 LXC); for the current build that bar is
  ALREADY MET (R37 — NCCL fixed, perf ≥ prior ollama setup).
- release.yaml promotion lane: the "BLO-1 / committed verify pass log"
  prerequisite is replaced by "proven on the fleet" (docs updated);
  the lane itself stays frozen until the user wants final releases.
- All "verify lane / BLO-1" language in README, design doc, workflows
  and build.py comments rewritten; older R-entries that mention the
  verify runner describe history and are left as-is.

## R40 — 2026-08-27 — tags: cpu, march, native, sigill, ggml, upstream — STATUS: final
Upstream ggml added a `GGML_NATIVE` option (ggml/CMakeLists.txt) that
defaults to **ON** for non-cross builds. When ON it appends
`-march=native` to the C/CXX compile line **after** our
`-DCMAKE_C_FLAGS="-O3 -march=x86-64-v3"`, so the BUILD machine's ISA
(gh-hosted runners — AVX-512-class) silently overrode the portable
target. Symptom: builds from when the option landed (b10642 ran fine;
b10661 onward would crash) **SIGILL on the i9-14900K service host**
(no AVX-512 — R36). Fix (user patch 8597dc7): add `-DGGML_NATIVE=OFF`
to the cmake invocation in scripts/build.py; b10661 with the patch runs
clean on the host. Durable lessons:
- `-march` passed via CMAKE_C/CXX_FLAGS is NOT a guarantee — upstream
  options that append flags later win. When build machine ≠ run
  machines, audit any new upstream "native"/"arch" option at tag-bump
  time (cheap bump-day smoke: run the binary on a fleet host — the
  fleet IS the validation bar, R39).
- Same bug class as R22 (march trade-off): the fleet's ISA floor is
  x86-64-v3; anything that can raise it must be pinned OFF, not merely
  overridden earlier on the command line.

## R41 — 2026-08-27 — tags: static, shared-libs, glibc, packaging, size — STATUS: resolved by R42 (user approved the direct switch 2026-08-28)
Reassessment of the static-link decision (original motivation: run old
CUDA 12 libs on much newer hosts — kernel 7 / newer glibc). Findings:
- **The glibc floor is a property of the BUILD environment, not of
  static-vs-shared.** glibc is forward-compatible: anything built
  against glibc X runs on any glibc ≥ X. Build host is pinned
  ubuntu-24.04 (glibc 2.39, R17); fleet hosts are Debian trixie
  (2.41) — the safe direction. The historical glibc pain (R4) was a
  COMPILE-time header conflict on the old trixie build host; it is
  unrelated to the linking model.
- **Our "static" build was never glibc-static.** Proof: `ldd
  /usr/bin/llama-cli` on the service host shows it already dynamically
  loads host libc/libm/libstdc++/libgcc_s/libgomp **and
  libopenblas.so.0, libcublas.so.12, libcudart.so.12** (host carries
  the CUDA apt packages). Only llama/ggml/common code (~50MB) is
  actually static — duplicated into all 93 binaries ⇒ the 2GB assets.
  What solved portability was R17 (build on the OLDER-glibc box), not
  static linking.
- Shared build (BUILD_SHARED_LIBS=ON, all else identical: v3,
  GGML_NATIVE=OFF, sm_60, NCCL) therefore does NOT re-open the glibc
  problem. Upstream ships full toolsets this way (b10661 ubuntu
  tarball = 16MB, full toolset, flat layout, RUNPATH to sibling .so).
  Expected our size: full-toolset tgz ~2GB → roughly 50–150MB
  (adds our sm_60 ggml-cuda backend; openblas stays an apt dep the
  host already has).
- Side benefits: clears the GitHub 2GB-per-release-asset wall (we are
  at 2.0–2.1GB now), and makes the B2 "minimal lane" nearly moot (the
  full package itself becomes small).
- New risks: (a) loader-path fragility — the R6–R12 failure class
  returns for OUR libs; mitigate with RUNPATH=$ORIGIN + the existing
  LD_LIBRARY_PATH=/usr/lib/llama-cpp wiring; "copy one binary" no
  longer works; (b) openblas becomes an explicit runtime dep (fine:
  host has it via apt; add deb Depends); (c) ggml-cuda becomes a
  dlopen'd backend .so (upstream-proven layout); (d) CI: run as a
  PARALLEL lane 1–2 cycles before replacing static; fleet-verify by
  extracting the tgz to /tmp on the service host + `llama-cli -v` /
  tiny model — no service restart needed (rule 6 safe).
- Rejected at assessment time: doing shared-only immediately (no parallel
  validation cycle); musl/static-glibc (not needed — floor already
  correct). NOTE: the user overrode the parallel-lane caution on 2026-08-28
  (R42) — rollback risk judged low, not zero.

## R42 — 2026-08-28 — tags: shared-libs, packaging, deb-depends, runpath — STATUS: final (green run 33219931209, b10679, fleet-installed 2026-08-28; runtime findings in R43)
User decision (overrides R41's parallel-lane caution and DROPS the B2
minimal lane entirely): convert the ONE existing build to shared libs,
keep the full toolset, add apt Depends, push, build. Risk accepted: a
broken shared .deb no longer threatens the live service — the host keeps
its helper files, the 580 driver package, and the running static
distribution; trying/rolling back is a plain `apt install`/`remove`, and
/etc/default/llama-cpp (R34) makes re-tuning trivial.

Implementation (all in the existing build-only path, no new lane):
- `BUILD_SHARED_LIBS=ON` (everything else identical: v3, GGML_NATIVE=OFF,
  sm_60, NCCL, CUDA 12.9). Build tree keeps CMake's automatic build-rpath
  so the in-tree smoke test runs; final RUNPATH is stamped at staging
  with patchelf (new apt dep) as `$ORIGIN:/usr/lib/llama-cpp` — $ORIGIN
  serves the flat tgz layout, /usr/lib/llama-cpp the deb; the unit's
  LD_LIBRARY_PATH is the third net (R41 risk (a) controlled by pinning,
  not ldconfig).
- Staging: shared libs (real files, stripped) + soname symlinks
  (the dlopen'd backend is found by UNVERSIONED name — the symlinks are
  load-bearing) → flat tgz root / deb `usr/lib/llama-cpp/`.
- **Runtime-dep gate** (new, in `--stage`): ldd over llama-cli,
  llama-server and every staged lib; each needed lib must be staged in
  the distribution or named in the control `Depends:`/`Recommends:`
  (alternates both sides of `|`), else the run dies. Exempt:
  libcuda.so.1 (driver-provided, linked not dlopen'd; stub on the
  GPU-less runner) and vdso. This is the mechanism that keeps the new
  Depends list from silently rotating at tag-bump time.
- control `Depends:` = `libc6 (>= 2.39)` (floor = build-host glibc, R41),
  `libgcc-s1`, `libstdc++6`, `libgomp1`, `libopenblas0-pthread |
  libopenblas0`; `libcublas12` stays Recommends (dlopen'd).
- **docs/dependencies.md** ships in BOTH distributions: deb at
  `/usr/share/doc/llama-cpp-pascal/dependencies.md` (the STANDARD
  package-doc location — the user's guess /usr/share/llama-cpp is not a
  dpkg convention) and tgz at `share/doc/llama-cpp-pascal/dependencies.md`
  (install to the same path). Documents apt deps, the 580-driver /
  libcuda.so.1 story, cuBLAS, and tgz install.
- Well-formedness gate extended: libllama.so + libggml-cuda.so present
  under usr/lib/llama-cpp, doc present, libstdc++6 in Depends.

Failure signatures to expect if this went wrong: `error while loading
shared libraries: libllama.so…` = RUNPATH/loader path broke (R41 risk
(a)); a `--stage` gate death naming a package = tag-bump added a new
runtime lib → add it to control. Old static assets stay downloadable
until the next prune window (3 newest retained).

**First-build failure (run 33138329556): `no build-b10665/lib — shared
build expected`.** The compile itself succeeded; `--stage` died exit 6
because build.py looked for the libs in `build-{tag}/lib/`, but upstream
llama.cpp sets `CMAKE_LIBRARY_OUTPUT_DIRECTORY == CMAKE_RUNTIME_OUTPUT_
DIRECTORY == ${CMAKE_BINARY_DIR}/bin` — libs and executables land in the
SAME `build/bin/` dir, there is no `lib/` dir at all. (A command-line
`-DCMAKE_LIBRARY_OUTPUT_DIRECTORY=…` would NOT fix it: the CMakeLists' in-scope
`set()` shadows the cache var.) Fix: read libs from `build_dir/"bin"` in all three callers of
`_copy_shared_libs` — plus a new `copied == 0` die so an empty/wrong
dir fails loudly instead of staging a lib-less tgz.

**Second-build failure (run 33193234616, b10675): `FileExistsError` on
`os.symlink` for `libggml-base.so.0` in `_stage_binaries`.** The R42
addendum above assumed "the two copy loops are disjoint" — that was
wrong. The executable loop (lines 337-344 in `_stage_binaries`) filters
on `p.is_file() and os.access(p, os.X_OK)`, BOTH of which follow
symlinks. Shared libs on Linux carry the executable bit (0755), so
soname symlinks (`libggml-base.so.0 → libggml-base.so`) passed the
filter. `shutil.copy2` then materialized the symlink as a regular file
in STAGED_DIR; `_copy_shared_libs` later tried `os.symlink()` at the
same path → `FileExistsError`. Fix: add `p.is_symlink()` and
`_is_shared_lib_name(p.name)` guards to the executable loop so it
skips symlinks and any `lib*.so*`-named entry — both are exclusively
`_copy_shared_libs`'s domain.

## R43 — 2026-08-29 — tags: migration, svc-host, ngl-auto, cublas, non-free, driver-lib, enablement — STATUS: final (migration completed 2026-08-29; GPU verified 8.45 tok/s 27B Q4_K_XL dual P100 vs ~7.9 baseline; symlink bloat fixed 278G→188G; postinst/Depends/conffile package defects still open — see HANDOFF)
Migrating the service to a clean LXC (the service host; GPUs, 128 GiB, pinned 16 P-cores
move over; the old LXC to be decommissioned). Durable findings from the
host comparison:
- **b10679 `-ngl` defaults to `auto`** (upstream changed it from 0). The
  service offloads to GPU even with `LLAMA_ARG_NGL` commented out in
  /etc/default/llama-cpp. Do not "fix" the commented NGL lines.
- **Shared build (R42): the CUDA backend is LINKED, not dlopen'd.**
  readelf on the b10679 deb: the umbrella `libggml.so.0` has
  NEEDED `libggml-cuda.so.0`, which NEEDs `libcuda.so.1`,
  `libcublas.so.12`, `libcudart.so.12`. So EVERY tool binary (even
  `--version`) fails to load without the 580 driver libs — confirmed
  empirically on the service host 2026-08-29 (`llama-cli --version` →
  `libcuda.so.1: cannot open shared object file`). The earlier "main
  binaries don't link libcuda, CPU-only works without driver" guess was
  WRONG (only llama-cli-impl/server-impl NEEDEDs were checked, missing
  the umbrella). Consequences: the 580 .run (`--no-kernel-modules`) is a
  HARD prerequisite on any host before anything runs; and
  `libcublas12` is a load-time hard requirement → the deb's
  `Recommends: libcublas12` is a de facto `Depends` (control fix pending;
  a box without `non-free` gets a package that installs but cannot run).
  libcudart.so.12 is vendored, so it resolves via RUNPATH.
- **libcublas12 + libcublaslt12 live in `trixie/non-free`** on
  deb.debian.org (12.4.5.8~12.4.1-2; libcublas12 Depends: libcublaslt12
  same version) — NOT the NVIDIA apt repo. Clean LXC templates ship
  `Components: contrib main` only → add `non-free` or the deb's Recommends
  can't resolve. The fleet service maps the SYSTEM cublas (not vendored),
  so GPU boxes need it.
- **Driver on the old LXC** = the 580.178.04 driver .run installer
  installed via `./nvidia-installer --no-kernel-modules` (flag recorded in
  /var/log/nvidia-installer.log; newer installers call it
  `--no-kernel-drivers`). Lands `libcuda.so.580.178.04` + symlinks directly
  in /usr/lib/x86_64-linux-gnu. No nvidia apt packages, no /usr/local/cuda*.
- **/var/lib/llama-cpp ≈ 188 GiB, ~all of it cache/huggingface**
  (models/ is EMPTY — models serve from the HF cache via --hf-repo).
  User scripts (bench-*.sh, single.sh, dual.sh, test.sh, preset.ini) live
  INSIDE the state dir — rsync the whole tree.
- **postinst SILENTLY swallows enablement failures** (reproduced twice:
  old-LXC reinstall, service-host first install). Root cause: `set -e` +
  `systemctl enable llama-cpp.service || true` — the `|| true` makes a
  failed enable an invisible no-op; install reports success, service
  unenabled (the old LXC then showed `Loaded: …; bad` until the user
  enabled by hand). On the service host the FIRST attempt failed (user saw the apt
  error; its term.log rotated away), the 04:18 REINSTALL ran postinst
  cleanly and created
  /etc/systemd/system/multi-user.target.wants/llama-cpp.service (apt
  term.log: "Created symlink …") → final state healthy (enabled,
  inactive). Fix pending in deb-src/DEBIAN/postinst: tolerate enable
  failure only when systemd is NOT running (chroot); fail loudly
  otherwise.
- Package delta (300 pkgs on the old LXC vs 250 on the service host): everything extra on
  the old LXC is dev/debug tooling (git, gh, gdb, binutils*, elfutils,
  patch, zip, libpython3.13, curl+deps, glib, mime/xdg) — NONE needed on a
  clean service host beyond the deb's own Depends + libcublas12 +
  curl/unzip convenience. (rsync not needed: user scp'd the state tree.)
- **Plain `scp` MATERIALIZES the HF-cache symlinks**: the huggingface hub
  layout is snapshots→blobs via symlinks; `scp <old-lxc>:/var/lib/llama-cpp/*
  /var/lib/llama-cpp` copied each snapshot symlink as a full blob copy →
  6 models duplicated, +90 GiB (service-host cache 278G vs 188G; 0 symlinks vs 6).
  Fix: delete the materialized files, recreate the 6 symlinks with the
  exact targets from the old LXC. Future state copies: `rsync -a` or tar
  over ssh (both preserve links). Applied on the service host 2026-08-29
  (scripts/fix_cache_symlinks.py: verify byte-identical, then unlink +
  re-symlink; safe while a server holds the file open — Linux keeps the
  inode alive until close).

## R44 — 2026-08-29 — tags: proxmox, lxc, nvidia-uvm, power-outage, passthrough, systemd-unit — STATUS: final (unit installed on Proxmox host, reboot-verified by user)
- **After a power outage the Proxmox host did NOT create `/dev/nvidia*`
  and `/dev/nvidia-uvm*` nodes** (host was up, but the nvidia kernel
  driver was not initialized — the LXC never had the nodes to pass
  through, so llama-cpp failed with `ggml_cuda_init: failed to initialize
  CUDA: no CUDA-capable device is detected` / `unknown error`). The LXC
  itself was innocent: the 580 userland libs were fine, the driver state
  on the HOST was missing. Earlier same-day CUDA-init failures on the service host
  (14:02/15:26/15:59/16:14, see service log) were this bug, not the LXC
  config.
- **Fix (user, on Proxmox host)**: oneshot unit
  `/etc/systemd/system/nvidia-uvm-devices.service`, `Before=pve-container.target`,
  running `modprobe nvidia_uvm`, `nvidia-modprobe -u`, `nvidia-smi` —
  i.e. fully load the driver and create the device nodes BEFORE any LXC
  boots. `systemctl enable`d; verified across reboot.
- **Lesson**: in this Proxmox+LXC setup the NVIDIA driver init is NOT
  guaranteed at host boot after certain boot paths (power outage, no
  GPU activity). `nvidia-smi` on the HOST is the canonical "driver is
  fully up" probe; if it fails on the host, no LXC passthrough can work.
  When an LXC suddenly loses CUDA after a host power event, check the
  HOST first (`nvidia-smi`, `ls /dev/nvidia*`) before touching the LXC.
- **Alt considered**: running llama-cpp natively on the Proxmox host
  (works, and it initializes the devices as a side effect) — rejected
  for packaging reasons; the unit is the minimal fix.
- **Diagnostic shortcut added to the failure table**: CUDA-init errors
  in an LXC right after a host power event → host driver state, not the
  guest.

## R45 — 2026-08-29 — tags: llama-cli, b1060x, repl, log-format, perf-harness — STATUS: final (llama_perf.py fixed + smoke-verified)
- **The b1060x+ REPL-era `llama-cli` changed its CLI + log contract vs
  old llama.cpp**, which silently broke scripts written against the old
  format (first `llama_perf.py` run: all 59 rows `error` in ~2 min).
- Old → new: `--prompt-file` no longer exists — it is `--file FNAME`
  (rc=1, `error: invalid argument: --prompt-file`, ~1s per run, so a
  broken matrix "finishes" suspiciously fast). Detailed logs
  (`prompt eval time = … ms / N tokens (…)`, `offloaded N/M layers to
  GPU`, `llama_kv_cache: CUDAx KV buffer size = … MiB`) are SUPPRESSED
  at default verbosity — the REPL only prints a one-line
  `[ Prompt: … t/s | Generation: … t/s ]` summary. **`-lv 35` restores
  the classic lines.**
- New-format gotchas: log lines are space-PADDED (`=     515.31 ms /
  432 tokens`) — single-space regexes never match; `eval time` is a
  substring of `prompt eval time` — use `(?<!prompt )` lookbehind.
- **Lesson**: before a matrix run, smoke-test ONE config and check the
  TSV row is `ok` with non-empty pp/tg columns — rc and "status" alone
  won't catch parser-only failures. (Also: a `break` placed outside
  the `if` in a pattern-loop makes every pattern after the first dead
  code.)

## R46 — 2026-08-30 — tags: perf, kv-cache, pascal, q5_1, quantization, fit-map, harness — STATUS: final (partial matrix analyzed; scope re-cut to Qwen3.8-only, q5_1-KV dropped, fit-only candidates; harness timeout/crash fix applied 2026-08-30)
- **q5_1 KV cache is a dead end on sm_60/Pascal.** With 66/66 layers AND
  the KV buffers fully on GPU, `-ctk/-ctv q5_1` ran at pp ~28 t/s (vs ~180
  for q8_0/f16) and tg ~1.6 t/s (vs ~10.5) — the q5_1 KV compute path
  evidently falls back to CPU on Pascal. The 128k q5_1 run then ate the
  full 8353 s per-run timeout. **Never schedule q5_1 KV on this stack**
  (it was in the matrix only because the flag exists). q4_0 KV, by
  contrast, matches q8_0 KV speed (181.9 vs 180.1 pp; 10.73 vs 10.46 tg
  @32k) while using 40% less KV memory — it is the KV compromise to use.
- **Fit map (2× P100-16G, per-GPU MiB, from the 2026-08-30 partial run
  — weights / 128k KV / measured-128k peak for 27B):** q4_K_XL 7216/8502,
  KV f16 4173 → peak 13413 (fits); q5_K_XL 8672/9897, est. f16-128k peak
  ~14314 (fits, ~2 GiB headroom); q6_K_XL 10648/12138, f16-128k est.
  ~16555 (does NOT fit; q8/q4_0 KV fits); q8_0 12730/13241, 64k fits
  any KV, 128k only q4_0 KV (~1 GiB est. headroom — edge probe). 27B
  cannot fit 256k in any combination; 4B Q4_K_XL fits 256k even with f16
  KV. **Obvious win: bumping the preset from Q4_K_XL to Q5_K_XL at 128k
  is safe** (q5 8k tg 10.13 ≈ q4 11.81 — no speed penalty, +~2.9G
  weights); q8 KV is the conservative KV choice, q4_0 KV buys the
  headroom at zero measured speed cost.
- **Harness bug (FIXED 2026-08-30 in `llama_perf.py`, deployed to the service host):** on
  `subprocess.TimeoutExpired`, `e.stdout`/`e.stderr` come back as **bytes
  even with `text=True`** (CPython quirk in `communicate()`'s timeout
  path) — the except-block's `str + str` concat crashed the whole matrix
  with `TypeError: can only concatenate str (not "bytes")`. Fix: a
  `_to_text()` helper decodes bytes/None/str before concat (used on both
  the success and timeout paths). Separately, `run_one`'s whole body is now
  wrapped so ANY exception (missing binary, disk error, parse crash) stops
  the sampler, writes the run log, appends a `status="crash"` TSV row and
  returns — one bad run can no longer abort the ~40-run matrix. **Forward
  note:** a `crash` row in `summary.tsv` is handled/expected (that run is
  retried on re-run, since only `ok` rows are skipped), not a harness bug
  to chase.
- **User decisions 2026-08-30:** drop q5_1 KV from all runs (data above
  confirms why); drop Qwen3.6-35B-A3B entirely (focus Qwen 3.8); the
  matrix goal is a candidate list of presets that **fully fit on-GPU,
  no CPU spill** — curation into `/var/lib/llama-cpp/preset.ini` comes
  after the completed run. Accuracy of quantized KV (q4_0) is a user
  judgment call — we only produce the fit/speed candidates.

## R47 — 2026-08-31 — tags: preset.ini, router, kv-cache, pascal, fit-map, validation — STATUS: final (52-row matrix complete; preset built, deployed, ACTIVATED by user + verified live 2026-08-31: 5 `source:"preset"` models on 9931 with correct per-model ctx/KV)
- **Final matrix (52 rows) complete & analyzed** (`scripts/perf/data/summary-2026-08-30-final.tsv`,
  `scripts/perf/analyze_fit.py`). The re-cut scope (Qwen3.8 27B + 4B only, no q5_1 KV,
  no 35B) held. Every shipped preset config is a MEASURED all-layers-on-GPU, both-GPUs-
  under-16GiB point (harness = `-ngl 99 -fa on`, balanced 2-way split, so preset tg/pp
  match the shipped config).
- **Router-mode preset precedence (VERIFIED on b10687):** a per-model `--models-preset`
  section OVERRIDES the global env (`LLAMA_ARG_CTX_SIZE`/`LLAMA_ARG_CACHE_TYPE_K/V`). The
  router appends the preset keys to the child server's CLI *after* the env-derived args,
  and CLI wins over env — confirmed by reading the child `args` in `/models` (Q6/Q8 27B
  carried `--cache-type-k q4_0 --ctx-size 131072` despite the env's q8_0/65535). So enabling
  `LLAMA_ARG_MODELS_PRESET` takes full effect with the existing `/etc/default/llama-cpp`
  unchanged — no need to also strip the global env keys. The `[*]` global section merges into
  EVERY model (incl. cache-only ones) — it is where `n-gpu-layers=99`/`flash-attn=on` live.
- **4B model-id gotcha:** the cached + benchmarked 4B is
  `unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_XL`, NOT `unsloth/Qwen3-4B-GGUF` (that repo is
  not in the HF cache → a preset section for it would trigger a download/fail on first use).
  `llama-server --cache-list` is the authoritative repo:quant id list — use it, not the
  handoff notes.
- **27B Q8_0 fits ON-GPU at 128k** (q4_0 KV, ~0.7 GiB headroom — edge) → NO CPU-only 27B
  preset is needed (corrects the earlier B3 plan for a CPU-only Q8_0 large-ctx preset).
- **Preset validation WITHOUT touching the live service:** run a throwaway router on an alt
  port replicating `/etc/default` env + `LLAMA_ARG_MODELS_PRESET`, `curl /models`, read the
  per-model `args`, then kill it. **GOTCHA:** `sudo ... & ; P=$!; kill $P` kills only `sudo`
  — the grandchild `llama-server` survives (orphaned, holding a port + VRAM). Kill by the
  actual llama-server PID (`pgrep -af llama-server`), and note `pgrep -f "port.*NNNN"`
  false-positives on its OWN command line. Only load /models (no model request) so the
  throwaway never touches the GPUs.
- **Activation (user-directed, rule 6): DONE 2026-08-31.** User uncommented
  `LLAMA_ARG_MODELS_PRESET=/var/lib/llama-cpp/preset.ini` (line 47 of
  `/etc/default/llama-cpp`) + restarted. Verified: router on 9931 lists the 5 preset
  models (`source:"preset"`) with the expected ctx/KV per model, plus Qwen3.6-35B-A3B
  `source:"cache"` (no preset, as intended). `[*]` merge confirmed in every child's args
  (`-n-gpu-layers 99 -fa on`).

## R48 — 2026-08-31 — tags: harness, python, sweep, unboundlocalerror, resume — STATUS: final (fixed + deployed + resume logic unit-tested 2026-08-31; sweep resumption itself still pending — user runs on the service host)
- **Sweep pass 1 died after run 1 (2026-08-31 13:47) — root cause: a Python
  scoping bug, NOT a session drop.** `main()` both READ
  (`SWEEP_BASELINE_HOST is None`) and ASSIGNED `SWEEP_BASELINE_HOST` without a
  `global` statement → the assignment makes it function-local → the read
  raises `UnboundLocalError` on the FIRST fitting row. The 90000 run itself
  completed clean (logged, fits fully on-GPU: 66/66 layers, GPU1 15328/16269
  MiB, host 1396 MiB, pp 132.8 / tg 5.96 @ 72k fill) — only the driver died.
  Lesson: any harness that mutates a module-level state var inside a function
  needs the `global` decl; a crash right after the first row + a clean per-run
  log = driver bug, check the traceback before blaming the session.
- **Sweep is now resume-safe:** append-mode TSV + main() skips ctx values
  already logged and pre-seeds `SWEEP_BASELINE_HOST` from the first fitting
  logged row (reusing `fit_row` on TSV rows). Re-running
  `python3 ~/llama_perf.py sweep` therefore starts at 91000 with baseline
  1396, no 10-min re-run. Unit-tested against the real 1-row TSV.

## R49 — 2026-09-01 — tags: perf, sweep, pascal, oom, kv-cache, fit-map — STATUS: final (sweep complete 2026-09-01 02:00; 22 rows logged; results in `scripts/perf/data/summary-2026-08-31-sweep.tsv`)

**The sweep.** 27b Q8_0, KV q8_0, ctx walk 90000→111000 step 1000, 80% fill. Ran 2026-08-31 13:47 (pass 1: ctx 90000) and 2026-08-31 22:02 → 2026-09-01 02:00 (resume 91000→111000). Resume-safe logic (R48) worked as designed: started at 91000, baseline pre-seeded 1396 MiB.

**Result: largest fully-on-GPU ctx for Q8_0 + KV q8_0 is 110000.** Rows 90000–110000 all ok: 66/66 layers on GPU, breakdown totals cud0 ≤ 15252 / cud1 ≤ 15757 MiB (<16384), host 1396→1416 MiB (flat). Row 111000: `CUDA error: out of memory` in `ggml_cuda_pool_vmm::alloc` (cuMemCreate) on **device 1 during decode** → hard `ggml_abort` process crash; harness logged the row (status=error) and stopped, as specified.

**Key lesson — the breakdown under-counts: trust the measured nvidia-smi peak, not the llama breakdown, for fit decisions.** At 111000 the llama breakdown said cud1 total 15779 MiB ("fits"), but the measured peak at 110000 was already 16249 MiB — ~490 MiB above the breakdown (R2's ~500 MiB delta, confirmed again). Decode's compute-pool growth pushed device 1 past 16384 at 111000. So the sweep's fit signature (breakdown ≥16384) was NECESSARY BUT NOT SUFFICIENT; the run-actually-cranched signal is the ground truth. Corollary: the per-model headroom in the shipped preset table (derived from breakdowns) is ~500 MiB optimistic; "EDGE" rows there (Q8_0 131072, head ~0.7 GiB) have effectively ~200 MiB real headroom. The shipped Q8_0 preset (131072, KV q4_0) remains validated by the 08-30 row `27b-q8_c131072_kq4_0` (66/66, host 1436), which used q4_0 KV — different memory profile than this sweep's q8_0 KV; do NOT conflate the two.

**Speeds (80% fill, 72k→88k prompt, tg on 64 gen):** pp 132.8 @90k (warm) settling to 113–118 t/s; tg 5.5–7.1 t/s, no ctx dependence — decode is bandwidth-bound and flat across the walk.

**Artifacts:** local `scripts/perf/data/summary-2026-08-31-sweep.tsv` (22 rows); full logs on the service host `~/perf-results-2026-08-31/`. `analyze_fit.py` parses the sweep TSV unchanged (all 22 rows classified; 111000 → ERR).

## R50 — 2026-09-01 — tags: perf, preset, pascal, peak, fit-map, re-verification — STATUS: final (all 5 shipped presets re-verified against measured peaks 2026-09-01; no preset changes needed)

**Re-verification method.** Every row in the 08-30 matrix + 08-31 sweep TSVs carries `peak_gpu0_mib`/`peak_gpu1_mib` (measured nvidia-smi during the run), so R49's peak-not-breakdown rule could be applied to the shipped presets with no new runs. The measured-vs-breakdown delta is a near-constant per-model fixed overhead — 492–495 MiB on every 27B row, 360–361 MiB on every 4B row — so peak-derived headroom is stable and trustworthy.

**Correction to R49's corollary.** R49 assumed the shipped preset table's "head" values were breakdown-derived and hence ~500 MiB optimistic. They were NOT: each comment value matches the PEAK-derived headroom (Q8_0 131072/q4_0: breakdown head 1200 MiB vs peak head 707 MiB vs comment "~0.7 GiB"). The Q8_0 TIGHT row therefore has ~707 MiB real headroom, not the ~200 MiB R49 feared. All 5 presets re-verified as fits by measured peak: 27B Q4_K_XL 131072/q8_0 head 4421; Q5_K_XL 131072/q8_0 head 3027; Q6_K_XL 131072/q4_0 head 1809; Q8_0 131072/q4_0 head 707 (edge, measured, validated); 4B Q4_K_XL 262144/q8_0 head 3257. (MiB on hot GPU.)

**Q8_0 @ ctx 110000 — does it fit, reliably?** The only measured 110000 config is KV q8_0 (the sweep): hot peak 16249 → headroom **135 MiB**, and 111000 OOMs — i.e. 110000/q8_0 is the absolute ceiling, not a reliable operating point. KV q4_0 @ 110000 would give ~900 MiB (estimated, not measured) — only ~200 MiB more than the current 131072/q4_0 (measured 707) while losing 21k ctx, so it is NOT an improvement. The only measured config that clears the SAFE 1500 MiB bar for Q8_0 is 65536/q4_0 (head 1603); 65536/q8_0 is 1091. Verdict: **keep all 5 presets unchanged**; keep Q8_0 at 131072/q4_0. Note: tests ran at fill 65536–88000, the live router uses default fill (no fill override in /etc/default or preset.ini), so live compute-pool peaks are at-or-below every number above — an unmeasured extra margin that applies to all presets equally.

**Live-config facts (2026-09-01):** per-model preset `ctx-size` DOES override the global `LLAMA_ARG_CTX_SIZE="65535"` env in /etc/default (loaded-model CLI shows `--ctx-size 131072`); env args are prepended and CLI wins.

## R51 — 2026-09-01 — tags: lxc, memory, floor, mmap, gpu-only — STATUS: advisory (measured 2026-09-01; no change made yet)

**Question:** how low can the service-host LXC main memory go if it runs GPU-only inference (all presets n-gpu-layers=99)?

**Measured (2026-09-01, 27B Q6 loaded + serving):** system-wide `AnonPages` ≈ **1.2 GiB** for the ENTIRE container (OS + router + model server). The 25.3 GB model contributes almost nothing to anon memory because it loads via **mmap** (default; no `--no-mmap` in the router args) — weight traffic is file-backed page cache (`Cached` ≈ 25 GiB), fully reclaimable, including under an LXC cgroup memory limit (kernel evicts instead of OOM-killing). llama-server RSS (2.4 GiB) is mostly touched file pages. KV cache + compute buffers are on-GPU (flash-attn, full NGL). `--sleep-idle-seconds 300` frees both GPU and CPU buffers on idle.

**Floor verdict:**
- **8 GiB = practical floor** (~6× measured steady-state anon; covers load transients and leaves a little warm cache). Set this.
- 4 GiB = works in principle (nothing mandatory exceeds ~1.5 GiB) but zero margin and page-cache thrash on every cold load → every model load re-reads its 25–36 GB file from disk. Do not.
- 16 GiB = comfort pick if cold-load time matters (partial warmth for the hot model file). MODELS_MAX=2 means two models can be resident; their file cache is optional warmth, not a requirement.

**"Hard-error on CPU spill" — no such flag in b10687.** Checked `llama-server --help`: `n-gpu-layers=99` requests full offload; if weights don't fit, llama.cpp WARNS and silently keeps those layers on CPU (no error/exit flag; `--fit`/`--fit-target` adjust args instead of failing). But: (a) all 5 presets are measured-peak-validated (R50), so spill cannot occur unless a preset is later edited; (b) the other failure mode — KV/compute buffer not fitting — is ALREADY a hard crash (`ggml_cuda_pool_vmm::alloc` OOM → ggml_abort, R49). If a guard is still wanted: a systemd-timer script grepping the service journal for `offloaded N/M layers` and alerting when N<M (the `/models` API does not expose actual offload counts). Not implemented — user decides.

**Swap:** 512 MiB, 0 used — fine to leave as-is at an 8 GiB limit.

## R52 — 2026-10-28 — tags: release, promotion, workflow, dead-input, stale — STATUS: final (diagnosis) + plan (rewritten lane)

**Diagnosis (why `release.yaml` can never work as written):** it is a
pre-R28 fossil. Its core step is `gh run download <build-run-id>` — it
expects the build-only run to upload **workflow run-artifacts**
(`llama-cpp-pascal-deb`, `llama-bins-tarball`). R28/R29 removed ALL
upload-artifact steps ("the releases ARE the distribution surface") —
verified 2026-10-28: run 40603423840 has **0** artifacts, and dispatch
40610046038 dies in 6s at "Download artifacts from the build run".
Second latent bug, never reached: it authenticates with `github.token`
(JWT), and the releases API 403s under JWT on this account (R27) — it
would have failed at release create even with artifacts present.
Frozen since R39; nobody noticed because the nightly lane covers daily
use.

**Plan (user-endorsed direction, 2026-10-28): rewrite `release.yaml`
as the promotion lane** per the shape already in
docs/nightly-release-design.md §4, but with the input changed from
"run artifacts" to "the nightly RELEASE": resolve target
(default = newest `nightly-b*` by publishedAt; or explicit input) →
`gh release download nightly-b<NNN>` → `sha256sum -c` gate on all four
assets → `gh release create llama-cpp-b<NNN>` (final, NOT prerelease,
`--target` = the nightly's targetCommitish = this repo's build SHA,
same R29.4a rule) → `--clobber` upload of the same 4 assets →
**new: retention — keep the 3 newest `llama-cpp-b*`, prune the rest**
(prefix-guarded, identical pattern to the nightly prune, so stable
releases never grow unbounded). Per §4 the promoted nightly is NOT
deleted — its own retention handles it, and re-runs stay idempotent
(clobber). Token discipline: RELEASE_TOKEN PAT in step `env:` only,
`permissions: contents: read` (R27: JWT releases 403). Sizing: assets
are ~73 MB total post-R42 (shared libs) — download+reupload is trivial.

**Rejected alternative:** `gh release edit nightly-b<NNN>
--prerelease=false` (flip in place). No API tag-rename exists (rename =
delete+recreate+reupload anyway), a "final" release would keep the
`nightly-` name, and build-only's keep-3 prune would eventually DELETE
the promoted release. Moving assets to a `llama-cpp-b<NNN>` tag is
strictly cleaner.

**First-use bar:** user confirmed the b11936 .deb is installed, running,
working on the fleet (2026-10-28) — the R39 "proven on the live fleet"
promotion prerequisite is MET for b11936; it is the first candidate.

## R53 — 2026-10-28 — tags: yaml, heredoc, workflow, release-latest — STATUS: final (retro-recorded 2026-12-05; fix shipped in commit 2306fd5)
A `<<EOF` heredoc inside a YAML `run: |` block must have its content AND
its `EOF` terminator at the block's MINIMUM indent: YAML strips that
indent, and the delimiter must then land at column 0 for bash to see it.
Indented `EOF` (without `<<-`) never terminates the heredoc → the step
dies. This killed the first release-latest dispatches (2026-10-28).
Do not re-indent the notes heredoc in release-latest.yaml; the comment
above it says the same. (Entry number was referenced by the fix commit
and docs/nightly-release-design.md but the entry itself was missed.)

## R54 — 2026-12-05 — tags: cuda, nvml, apt-packages, upstream-drift, build-only — STATUS: final (fix verified green 2026-12-05, run 47469334358 → nightly-b13002)
b13002 build-only run 47464681204 died at ~5 min:
`ggml-cuda.cu:100: fatal error: nvml.h: No such file or directory`.
Upstream drift, not a pipeline regression: between b11936 (last green)
and b13002, `ggml-cuda.cu` gained an UNCONDITIONAL (non-HIP/MUSA)
`#include <nvml.h>` — used to query GPU brand via NVML (Quadro/RTX →
prefer fp32 accumulation). Verified from b13002 source:
1. **No CMake option disables it** (no NVML toggle in
   ggml/src/ggml-cuda/CMakeLists.txt).
2. **Header-only build dep**: every NVML symbol is resolved via
   `dlopen("libnvidia-ml.so.1")` with graceful fallback — no link-time
   library, no new DT_NEEDED, no runtime/deb impact (driver provides
   libnvidia-ml.so.1; P100s aren't Quadro/RTX so the path is inert).
Fix = R5 expansion rule: add `cuda-nvml-dev-12-9` to the apt install
line (exists in the ubuntu2404 repo, 12.9.79-1; tiny — headers + stub;
lands in the toolkit's default include path, no CMake flags needed).
Also added to the post-build purge list. Verified same day: run
47469334358 green (~33 min), nightly-b13002 published with all 4
assets (deb 41.7 MB, tgz 47.7 MB — upstream growth since b11936).
General lesson: the minimal
apt set tracks upstream's include surface — a new fatal `X.h: No such
file` on an unchanged pipeline = upstream added a dependency; find the
matching CUDA dev package, don't pre-pull the toolkit (R5).

## R55 — 2026-12-05 — tags: public, rename, scrub, history-wipe, ordering — STATUS: plan (public + rename; nothing executed yet)

Repo goes public and is renamed to llama-pascal (the .deb
package is already `llama-cpp-pascal`, so the rename aligns the repo
with its artifact). Durable decisions + one hard ordering constraint:

- **ORDERING (the trap): the b11936 promotion must happen BEFORE the
  git history wipe.** A promotion resolves `--target` from the nightly
  release's `targetCommitish` (R29.4a: it must resolve in THIS repo's
  object store). An orphan-branch wipe orphans every historical SHA —
  all three surviving `nightly-b*` releases (b11723, b11936, b13002)
  would stop being promotable. Mitigation: promote b11936 first (which
  also finishes the promotion-lane validation, the last open item), and
  after the wipe re-point the surviving nightlies to the new initial
  commit (or drop them: b13002 was never fleet-validated, b11723 is
  superseded).
- **Scrub strategy: the machine-ops docs (AGENTS/HANDOFF/REASONING) are
  untracked + gitignored, not scrubbed in place.** They carry hostnames,
  LXC layout, credential facts and fleet state (rule 7 surface); keeping
  them public would mean scrubbing-forever. README's four REASONING refs
  get the small inline facts they need. (Rejected alternative: a public
  scrubbed-condensed REASONING — maintenance cost with little value; the
  findings are operational, not user-facing.)
- **Rename surface**: in-tree strings live in README, docs/
  nightly-release-design.md:1, scripts/build.py:609 (build-info string
  SHIPPED inside the .deb — a rename changes future debs' metadata),
  build-only.yaml:181 + release-latest.yaml:112 (release-notes text).
  GitHub's rename keeps repo ID and URL redirect; fine-grained PATs bind
  to repo ID, so RELEASE_TOKEN should survive the rename — verify with a
  no-op build-only dispatch after (the check job reads releases under
  the PAT).
- **Public-hygiene gaps found at review**: no LICENSE file (add MIT;
  the NVIDIA cudart redistribution note in README Credits stays);
  the `perf-results-…` paths inside scripts/perf/data/*.tsv
  (73+22 occurrences — scrub to relative; the username is visible in
  the GitHub handle anyway, but rule 7 says don't write it in the first
  place); dead pre-CI scripts (cuda_glibc241_patch.py R4-disabled,
  fix_cache_symlinks.py one-shot migration, sanity.py for the retired
  self-hosted runner R33, watch_infer.py one-shot R12 diagnostic);
  `summary-2026-08-30-partial.tsv` superseded by `-final`.
- **Streamline verdict**: the two-lane release design is already minimal
  (dispatch-only, concurrency 1, keep-3, PAT in step-env only, checksum
  gate as the one real verification). No structural changes wanted; the
  only fix is the release-latest create-step failure (2026-10-28, logs
  expired — re-dispatch for fresh logs).

## R56 — 2026-12-05 — tags: release, 403, pat, old-sha-target, promotion — STATUS: final (b11936 promoted; promotion lane end-to-end validated; create-at-HEAD fix shipped)
Third red on release-latest's "Create final release" step (runs
47478917914, 47478981395, 47479222586 — all `tag=nightly-b11936`,
04:29–04:34Z): resolve (PAT read) ✓, download ✓, `sha256sum -c` gate ✓
(all 4 assets OK), then `gh release create llama-cpp-b11936 --target
e9616b9…` → `HTTP 403: Resource not accessible by personal access
token`. Persistent across 3 dispatches + a 2-min cooldown (~25 min
window). Distinguishing facts:

- **The SAME PAT WROTE SUCCESSFULLY 70 MIN EARLIER** — build-only run
  47469334358 created `nightly-b13002` (create + upload + prune/delete
  all under RELEASE_TOKEN, 03:17Z). So the repo/account write path is
  healthy and the workflow shell is fine (R53 heredoc fix held — the
  step parses and executes cleanly; the 403 is the API's, not the
  script's).
- **The heredoc/script is NOT the bug** (old HANDOFF suspect retired):
  all steps before create pass; the visible 403 line comes from the
  `gh release create` call itself; the preceding `gh release view`
  403'd silently (suppressed by `>/dev/null 2>&1`) and flipped the
  `if` to the create branch.
- R30 precedent: the identical 403 text once appeared as a TEMPORAL
  token window (self-cleared in ~1.5 h, no changes); R30's probes also
  showed that text is not a scope signal (unauthenticated 403 looks
  identical). `--target <old-SHA>` was already exonerated by the R30
  probe battery.
- Local probe 2026-12-05: `gh api …/releases -X POST` under the
  operator's own CLI token returned 422 (bad draft field, wrong type —
  `gh -f` stringifies; needs `-F`) rather than 403: the repo accepts
  release writes from a properly-scoped token. Repo path healthy.

RESOLVED. After the user regenerated the PAT (Contents R/W, this repo only;
secret updated), the create 403 persisted, so an in-step probe matrix
(runs 47484598506/47484678807/47484754089/47484872122) bisected it to the
**release TARGET, not the token scope, not draft/prerelease shape, not the
workflow script**:

- This PAT creates releases at $GITHUB_SHA in every shape (non-draft,
  draft, prerelease) — OK.
- This PAT 403s whenever a release TARGETS an old commit — every old SHA
  tested (e9616b9, cbe5da4), and even `POST /git/refs` to an old SHA. The
  SHAs exist on the remote (verified via the /commits API) and a second
  (CLI) token creates releases targeting them fine — so it is this token
  specifically being refused writes that land on old commits (exact
  GitHub policy unclear; the 403 text is generic per R30).
- **Fix (shipped):** create the final release with
  `target_commitish=$GITHUB_SHA` (always works), then best-effort PATCH
  the target to the nightly's build commit. With the current token the
  PATCH 403s, so **`llama-cpp-b11936`'s tag points at the dispatch HEAD,
  and the build commit ships in the notes text** (the notes carry
  "Built from <repo> <sha>" — provenance kept, R29.4a's "target resolves in THIS repo"
  invariant still holds. If the token is ever re-scoped so old-SHA writes
  pass, the PATCH self-heals with no workflow change. (Open for the user:
  if a fresh Contents-R/W fine-grained PAT is supposed to write old SHAs,
  double-check the token's repo grant — but the lane no longer depends on
  it.)

Outcome: **`llama-cpp-b11936` promoted** (final, now `Latest`, all 4
assets; checksum gate passed before upload). Promotion lane
end-to-end validated for the first time.
## R57 — 2026-12-05 — tags: session-audit, uncommitted-scrub, unpushed, gh-release-edit, step4-plan — STATUS: final (verified + pushed 1045c45; plan revised)

**Finding:** the Step 3 commit `e1d5c5b` message said "scrub perf-script
paths" but the scrub (73 tsv paths + build.py:652 comment) was never
committed, and all 4 step-1..3 commits (a359737..5180b59) were
unpushed. Lesson: a handoff claiming "committed" is only as good as
`git status --short` + `git log @{u}..HEAD` — re-derive, don't trust.
Fixed in `1045c45`, pushed same session.

- **`gh release edit --target` IS supported** (checked gh CLI) → step
  4e re-point is doable without dropping nightlies.
- Step 4 recon (read-only): no real IPs in tracked files (only
  `0.0.0.0` shipped deb default + CUDA version string `12.4.5.8`);
  the old repo/LXC name only in HANDOFF/REASONING; service-host
  hostname in AGENTS/HANDOFF/REASONING + `scripts/perf/llama_perf.py`
  (docstring x3 + `host=<name>` in output line 392).
- **User decision (2026-12-05):** AGENTS.md + REASONING.md stay
  TRACKED in the public repo ("no reason to hide them") → R55 4a
  revised: scrub PII in place instead of `git rm --cached` +
  .gitignore + README rewrite. README needs no rewrite (4 REASONING
  refs stay valid; no PII found in it). HANDOFF.md disposition =
  user call (transient scratch; either untrack or scrub like the rest).

## R58 — 2026-12-05 — tags: public, history-wipe, tags, releases — STATUS: final (repo public; history wiped)

Step 4 executed on explicit go (user decisions that day): AGENTS/
REASONING stay tracked with generic machine names ("old LXC" /
"service host"); HANDOFF.md untracked + gitignored (kept locally);
`scripts/perf/llama_perf.py` deleted (user holds an out-of-repo copy);
MIT LICENSE added.

- Orphan `public` → single "initial public commit" `4131378`,
  force-pushed to main. Pre-wipe history lives ONLY in the local
  `private-history` branch — never push it.
- **Key finding: tags keep old history reachable.** 13 old tags were
  local-only stragglers, but 3 WERE remote (nightly-b11936,
  selftest-r56a/c) and had to be deleted; the 3 kept tags
  (llama-cpp-b11936, nightly-b11723, nightly-b13002) force-updated
  to the new HEAD. Check `git ls-remote` before AND after any wipe.
- **`gh release edit --target <new-SHA>` WORKS with the release
  token** (new SHAs fine; old SHAs 403 — R56 consistent). All 3
  releases re-pointed to `4131378`; nightly-b11936 release dropped
  (superseded by the final; user call).
- Repo made public: `gh repo edit --visibility public` (the
  `--public` flag does not exist). Step 5 (rename lore-llama →
  llama-pascal) remains. 4f (build-only RELEASE_TOKEN validation)
  deferred by the user until post-rename.

## R59 — 2026-12-05 — tags: ci, workflow, auto-promote, schedule, naming — STATUS: final

Unified the release pipeline: `build-only.yaml` is renamed to
`build.yaml`, a weekly cron (`0 4 * * 0`) is added, and a successful
`build` run now auto-triggers `release-latest` via `on.workflow_run`.

- **No CPU-only smoke test.** GitHub-hosted runners have no GPU, so an
  inference smoke test (e.g. `scripts/test.py`) could only validate the
  CPU path. That adds `libcuda1` install + HuggingFace download + model
  flakiness for little extra signal; upstream compile-time breaks are
  the dominant failure mode, and the build already proves the sm_60 CUDA
  path links. GPU validation remains the operator's responsibility.
- **Rename `build-only` → `build`.** The old name implied "no publish,"
  but the workflow has always published a `nightly-b*` prerelease in-job
  (R28). The new name matches the actual lane.
- **Auto-promote on green.** `release-latest.yaml` now triggers on
  `workflow_run: workflows: ["build"], types: [completed]` and the
  `promote` job runs only when `conclusion == 'success'`. Manual
  `workflow_dispatch` is preserved for backfills. Final-release notes no
  longer claim "fleet-proven"; they state the build succeeded in CI and
  GPU validation is operator-side.
- **Weekly schedule.** The cron drives `build`; `nightly_check.py` skips
  when upstream hasn't moved, so most weeks are no-ops.
- **Tracked docs updated:** `README.md`, `docs/nightly-release-design.md`,
  `AGENTS.md`, `scripts/build.py` `@BUILD_HOST@` string.

## Quick failure-signature table (grep this first, then jump to R-entry)

| Grep for this | Meaning | Read this |
|---|---|---|
| `cannot open shared object file: libcuda.so.1` at STARTUP | Build is fine; the driver API is LINKED (not dlopen'd); no `libcuda.so.1` is resolvable on the loader path | R6/R7/R8/R12 |
| binary refuses CUDA / fails on a 535-series driver box | Driver branch OLDER than the build's CUDA branch (12.9 ⇒ 580.x); no forward compatibility without a compat package — install the 580-series driver | R35 |
| inference IS on GPU but runs at CPU-speed tok/s with high load avg | Multi-GPU path broken — build is missing NCCL (GGML_CUDA_NCCL=ON) | R37
| `error while loading shared libraries: libcudart.so.12` | Runtime `LD_LIBRARY_PATH` is missing the vendored or toolkit lib dir | R20, R13 |
| `error while loading shared libraries: libllama.so…` (shared build) | RUNPATH/loader path broke — libs not next to the binary (tgz) or not in `/usr/lib/llama-cpp` (deb); check `patchelf --print-rpath` | R42 |
| service runs CPU-only on a GPU box, `dlopen`/CUDA-init error in log | Driver libs (libcuda.so.1) and/or system libcublas12 missing — add `non-free` apt component for cublas, install the 580 driver libs (`--no-kernel-modules`) | R43, R6, R12 |
| `ggml_cuda_init: … no CUDA-capable device` / `unknown error` in an LXC right after a HOST power event | Host driver not initialized — `/dev/nvidia*` never created before LXC boot. Check the HOST first (`nvidia-smi`, `ls /dev/nvidia*`); fix = nvidia-uvm-devices.service on the host (Before=pve-container.target) | R44 |
| `Loaded: …; bad` on llama-cpp.service after reinstall | Enablement symlink lost across uninstall/reinstall (postinst error) — recreate symlink + enable, check postinst log | R43 |
| `Loaded 0 cached model presets` / router lists 0 models although the HF cache has models | `LLAMA_CACHE` is set and points at the top of an XDG-layout cache (bare LLAMA_CACHE maps to the dir itself, XDG_CACHE_HOME maps to <dir>/huggingface/hub) — unset LLAMA_CACHE, keep XDG_CACHE_HOME | R31 |
| `System has no ExecStart=, Refusing` / drop-in `Assignment outside of section` | Commented-out `#ExecStart=` lines in the unit do NOT cancel the drop-in's (unlike real assignments); the drop-in must carry the active one, and every setting must sit under `[Service]` | R31 |
| `Target "ggml-cuda" links to CUDA::cublas but the target was not found` (CMake Generate) | apt set lacks `libcublas-12-9` dev package | R5
| `fatal error: nvml.h: No such file or directory` in ggml-cuda.cu | upstream added an unconditional NVML include (header-only, dlopen'd at runtime) — apt set needs `cuda-nvml-dev-12-9`; no CMake toggle exists | R54
| `different exception specifier` + `sinpi` / `cospi` (`math_functions.h`) | The glibc-2.41 header patch (R4) is ACTIVE — **it should be disabled**; do not "fix" by re-enabling | R4
| `no kernel image is available for ... the GPU` at runtime | CUDA arch mismatch (BUILD is not targeting the right arch) — this is a BUILD bug (CMAKE_CUDA_ARCHITECTURES), not a test-environment problem | R1 / R22
| `llama-cli` "timed out after 600s" | REPL hang: b1060x+ `llama-cli` waits at the prompt; ALWAYS `-st` (single-turn) | R11
| `error: invalid argument: --prompt-file` / log missing `prompt eval time` lines despite a successful run | b1060x+ CLI/log contract: use `--file` and `-lv 35`; space-padded timings; `(?<!prompt )` for tg | R45
| KV on GPU + all layers offloaded, yet ~6× slower pp and tg collapses to ~1.5 t/s | q5_1 KV cache compute falls back to CPU on sm_60/Pascal — use q8_0 or q4_0 KV instead | R46
| `TypeError: can only concatenate str (not "bytes")` in a `TimeoutExpired` handler | `subprocess.run(text=True)` can still return BYTES in `e.stdout`/`e.stderr` on timeout — decode first | R46
| CI build step has ZERO output / box unreachable | Runner is likely wedged, not a build bug; check `free -h; uptime` and Proxmox console BEFORE re-dispatch | R9
| `HTTP 403: … Resource not accessible by integration (…/releases)` | GITHUB_TOKEN JWT is rejected by the releases endpoints regardless of declared `contents` permissions — use the RELEASE_TOKEN PAT (publish step's env only) | R27 |
| `UnboundLocalError: cannot access local variable 'X'` on the FIRST iteration of a driver loop, per-run log clean | The function ASSIGNS `X` (module-level state) without `global X` → the assignment makes it function-local → earlier read is unbound. Driver bug, not the workload | R48 |
| `HTTP 403: … Resource not accessible by personal access token` in a PAT-wired workflow | PAT 403 where the token IS in use: either (a) the PAT was regenerated/re-scoped recently (check secret history — R30), or (b) scope is wrong (R19: Contents R/W only, no extra perms) | R19 + R29 + R30
| `llama-cpp-bNNNN` never appears despite green build | Publish step did not run (build red at gate, or dispatch was cancelled) — check the run's "Publish release (in-job)" step specifically | R28 / R29
| `releases/latest` returns `v0.2.0` or some very old tag | `releases/latest` skips prereleases and llama.cpp marks every b* prerelease — never use it for b* lookup; use `releases?per_page=20` + numeric sort | R3
| `HTTP 403: Resource not accessible by personal access token` on release CREATE while reads + release-create @ HEAD succeed under the same token | The token is refused writes that TARGET old commits (also git-ref writes) — create @ $GITHUB_SHA, best-effort PATCH the target to the build SHA; build commit stays in the notes | R56 |
| release-lane run dies in seconds at "Download artifacts from the build run" (or any `gh run download`) | build-only uploads NO run-artifacts by design (R28) — the source of a promotion is the nightly RELEASE (`gh release download nightly-b<NNN>`), not the run | R52
| `dpkg-deb … 'field name #' must be followed by colon' parsing DEBIAN/control` | a `#` comment landed in the control template — dpkg control files have no comment syntax; put notes in the Description field or deb-src/README.md (R32) | R32
| host `/etc/systemd/system/llama-cpp.service*` silently reverted to package contents after a `dpkg -i` | the old deb shipped the unit + override.conf drop-in as plain (non-conffile) files into `/etc` — upgrades clobber host tuning; R34 moved the unit to `/lib`, tunables to the `/etc/default/llama-cpp` conffile, and ships nothing under `/etc/systemd` | R34 |
| `no build-bNNNNN/lib — shared build expected` at `--stage` (compile succeeded) | Upstream puts shared libs in `build/bin` (CMAKE_LIBRARY_OUTPUT_DIRECTORY == CMAKE_RUNTIME_OUTPUT_DIRECTORY), there is no `build/lib` dir — read libs from `build_dir/"bin"` | R42 |
| binary **SIGILL** / illegal instruction on the (older) fleet host but fine where built | build machine's ISA leaked into the binaries — upstream `GGML_NATIVE` default ON appended `-march=native` AFTER our `-march=x86-64-v3`; pin `-DGGML_NATIVE=OFF` | R40 |
| throwaway `llama-server` on an alt port keeps running after the test script exits / port+VRAM stay held | `sudo ... & ; kill $P` kills only `sudo`; the grandchild llama-server orphans — kill the real llama-server PID, not the sudo wrapper | R47 |
| `CUDA error: out of memory … ggml_cuda_pool_vmm::alloc` (cuMemCreate) during decode, though the llama memory breakdown totals are under VRAM | The breakdown under-counts by ~500 MiB (compute-pool growth); judge fit by the measured `nvidia-smi` peak, not the breakdown | R2, R49 |
| router `/models` shows a preset model that then 404s / tries to download | preset section id ≠ the cached repo:quant id (`--cache-list` is authoritative; e.g. `…-Instruct-2507-GGUF` not the bare repo) | R47 |

| `stubs/libcuda.so` present but loader still fails | The stub file name is unsuffixed (`libcuda.so`), not `libcuda.so.1` — a path entry to the stubs dir alone is insufficient; the loader must find it by the `libcuda.so.1` SONAME, which requires a symlink in a searchable dir | R6 / R7
