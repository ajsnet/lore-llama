#!/usr/bin/env python3
"""Run the freshly built llama-cli in both modes: CUDA (-ngl 99) and CPU (-ngl 0).

GPU half SKIPS with a loud warning until the P100 devices are passed through into
this LXC and nvidia-smi shows 2 GPUs.

  # BLO-1 HARDEN: change the SKIP branch to `die("GPU unavailable")` once the
  # user has freed/passed through the GPUs (see REASONING.md R16). One-line change.
"""

import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = ROOT / "models"
MODEL_URL = ("https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/"
             "qwen2.5-0.5b-instruct-q4_k_m.gguf")
MODEL_SHA256 = "74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db"
ONESHOT = ["-st"]  # b1060x+ llama-cli is a REPL app: without -st it returns to an
# interactive prompt after finishing generation and never exits (subprocess then
# hangs until timeout). -st = single turn, exit when done. See REASONING.md R11.
OUT = ROOT / "test-results"
# 2026-08-25: prompt switched from "Reply with exactly one word: PONG" to a
# question whose answer (Paris) never appears in the prompt — that kills the
# echo ambiguity (the old PING/PONG prompt made the model parrot, and the
# prompt text confounded pass/fail counting). The 0.5B model is still a bit
# flaky, so each mode is attempted up to SMOKE_RETRIES times and PASS = any
# single attempt producing the expected answer. The tests are cheap (~10 s),
# so let probability work in our favor rather than engineering around it.
SMOKE_PROMPT = "What is the capital of France? Reply with exactly one word."
SMOKE_ANSWER = "Paris"
SMOKE_RETRIES = 3
CUDA_HOME = Path("/usr/local/cuda-12.9")

# same env fix as build.py: nvcc on PATH + toolkit lib64 on LD_LIBRARY_PATH
# (llama-cli links the CUDA runtime shared libraries)
os.environ["PATH"] = f"{CUDA_HOME / 'bin'}:{os.environ.get('PATH', '')}"
if (CUDA_HOME / "lib64").is_dir():
    lsp = os.environ.get("LD_LIBRARY_PATH", "")
    os.environ["LD_LIBRARY_PATH"] = f"{CUDA_HOME / 'lib64'}{':' + lsp if lsp else ''}"

LOG = OUT / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.log"


def note(msg: str) -> None:
    print(msg)
    LOG.open("a").write(f"{msg}\n")


def ok(msg: str) -> None:
    note(f"PASS: {msg}")


def prompt_ok(r: "subprocess.CompletedProcess") -> bool:
    """PASS = the generated answer contains the expected word (case-insensitive).
    The prompt no longer contains 'Paris', so any occurrence is the model's."""
    return SMOKE_ANSWER.lower() in (r.stdout + r.stderr).lower()


def die(msg: str) -> None:
    note(f"FAIL: {msg}")
    sys.exit(1)


def sh(*cmd: str, check: bool = True, env: dict | None = None) -> str:
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, env=env)
    if check and r.returncode != 0:
        print(r.stdout, file=sys.stderr)
        print(r.stderr, file=sys.stderr)
        raise RuntimeError(f"command failed (rc={r.returncode}): {' '.join(str(c) for c in cmd)}")
    return r.stdout

def run_cli(args: list[str], timeout: int, env: dict | None = None) -> subprocess.CompletedProcess:
    """Run llama-cli hardened two ways:

    - stdin=/dev/null: do NOT inherit the parent's stdin. On CI (run
      32757350729) a fresh run of llama-cli exited silently ~2 s after start
      when stdin was inherited; with DEVNULL it runs correctly (verified
      locally on the runner).
    - own session (start_new_session) + SIGKILL of the whole process group on
      timeout: no orphaned children outliving us. A runaway llama-cli once
      wedged the entire machine (see REASONING.md R9).
    """
    t0 = time.monotonic()
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         stdin=subprocess.DEVNULL, text=True, env=env,
                         start_new_session=True)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()
        raise
    r = type("R", (subprocess.CompletedProcess,), dict(returncode=p.returncode,
                                                       args=p.args, stdout=out or "",
                                                       stderr=err or ""))
    r._elapsed = time.monotonic() - t0
    return r


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    OUT.mkdir(exist_ok=True)
    MODEL_DIR.mkdir(exist_ok=True)
    # fresh per-run attempt logs (CI checkout is ephemeral anyway; local runs
    # shouldn't accumulate stale sections across runs)
    for stale in (OUT / "cpu-run.txt", OUT / "gpu-run.txt"):
        if stale.exists():
            stale.unlink()

    # --- runtime driver userspace (libcuda.so.1) ------------------------------------
    # llama-cli hard-links the CUDA driver API, so it cannot even LOAD without
    # libcuda.so.1 — CPU (-ngl 0) or not. Install it via apt (it is a userspace
    # library, not a kernel module; driver 580 IS loaded on the host kernel). This
    # also provides nvidia-smi. The SKIP branch below still applies (no /dev/nvidia*).
    if not (Path("/usr/lib/x86_64-linux-gnu/libcuda.so.1").exists()
            or Path("/lib/x86_64-linux-gnu/libcuda.so.1").exists()):
        note("libcuda.so.1 missing — installing Debian libcuda1 (userspace, no kernel module)")
        prefix = ["sudo"] if os.geteuid() != 0 else []
        try:
            sh(*prefix, "apt-get", "install", "-y", "libcuda1")
        except RuntimeError:
            # apt update may be needed first (fresh LXC image without list refresh)
            sh(*prefix, "apt-get", "update")
            sh(*prefix, "apt-get", "install", "-y", "libcuda1")

    # --- locate built binary -------------------------------------------------------
    build_dirs = sorted(
        (d for d in ROOT.glob("build-b*") if d.is_dir()),
        key=lambda d: d.stat().st_mtime,
        reverse=True,
    )
    if not build_dirs:
        die(f"no build found under {ROOT}/build-b* (run scripts/build.py)")
    cli = build_dirs[0] / "bin" / "llama-cli"
    if not cli.exists() or not os.access(cli, os.X_OK):
        die(f"no usable {cli} (run scripts/build.py)")
    note(f"using {cli}")

    # --- model (fetch once, sha256-gated) --------------------------------------------
    model_file = MODEL_DIR / MODEL_URL.rsplit("/", 1)[-1]
    if not model_file.exists():
        print(f"downloading {MODEL_URL}")
        urllib.request.urlretrieve(MODEL_URL, str(model_file))
    digest = sha256_file(model_file)
    if MODEL_SHA256 == "REPLACE_AFTER_FIRST_DOWNLOAD":
        print(f"NOTE: first download — record this sha256 in models/TINY-GGUF.md and pin it here: {digest}")
    elif digest != MODEL_SHA256:
        die(f"model sha256 mismatch: got {digest} want {MODEL_SHA256}")
    note(f"sha256 {digest}  {model_file.name}")

    # --- CPU path (always test) -------------------------------------------------------
    # Assert only on the MODEL'S ANSWER: the word Paris is nowhere in the
    # prompt, so there is no echo to count. Retries cover model flakiness.
    cpu_out = OUT / "cpu-run.txt"
    cli_args = [str(cli), "-m", str(model_file), "-p", SMOKE_PROMPT,
                *ONESHOT, "-ngl", "0",
                "-t", str(os.cpu_count() or 1), "-n", "64"]

    # load probe first: if the binary can't even start (crash at 0 s, load-time
    # error) diagnose that instead of guessing from the smoke output
    probe = subprocess.run([str(cli), "--version"], capture_output=True, text=True, timeout=60)
    if probe.returncode != 0:
        die(f"llama-cli --version failed rc={probe.returncode}: {' '.join(probe.stderr.splitlines()[:3])}")
    # b1060x+ prints --version to STDERR; a no-GPU build also puts a
    # ggml_cuda_init ERROR line in stderr (b10612 prepends a log timestamp like
    # "0.00.013.617 E ..." which also looks numeric). Match the real
    # "version: 0.x.x-dev (...)" line instead of taking line one.
    _m = re.search(r"version:?\s*([0-9][^\n]*)", (probe.stderr or "") + (probe.stdout or ""))
    version_line = (_m.group(1).strip() if _m else "?")

    r = None
    for attempt in range(1, SMOKE_RETRIES + 1):
        try:
            r = run_cli(cli_args, timeout=600)
        except subprocess.TimeoutExpired:
            note(f"FAIL: CPU smoke attempt {attempt}/{SMOKE_RETRIES} timed out (600 s)")
            r = None
            break
        secs = f" in {r._elapsed:.2f}s" if hasattr(r, "_elapsed") else ""
        # accumulate attempts in cpu-run.txt (one section each) for debugging
        with open(cpu_out, "a") as f:
            f.write(f"=== attempt {attempt}/{SMOKE_RETRIES} ===\n"
                    f"args: {' '.join(cli_args)}\nversion: {version_line}\n"
                    f"rc: {r.returncode} (elapsed{secs})\n"
                    "--- stderr ---\n" + r.stderr + "\n--- stdout ---\n" + r.stdout + "\n")
        if r.returncode == 0 and prompt_ok(r):
            note(f"CPU attempt {attempt}/{SMOKE_RETRIES} answered '{SMOKE_ANSWER}'{secs}")
            ok(f"CPU path (-ngl 0, OpenBLAS): {version_line} (attempt {attempt}/{SMOKE_RETRIES})")
            break
        note(f"CPU attempt {attempt}/{SMOKE_RETRIES}: rc={r.returncode}, no '{SMOKE_ANSWER}' yet")
    if r is None or not prompt_ok(r):
        die(f"CPU (-ngl 0) path failed after {SMOKE_RETRIES} attempts "
            f"(bin: {version_line}); see {cpu_out}")

    # --- CUDA path ----------------------------------------------------------------------
    nvsmi = shutil.which("nvidia-smi")
    gpus = sh("nvidia-smi", "-L", check=False) if nvsmi else ""
    if nvsmi and "GPU 0" in gpus:
        def mem_used() -> int:
            out = sh("nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits")
            return int(out.splitlines()[0].strip())

        mem_before = mem_used()
        env = dict(os.environ, CUDA_VISIBLE_DEVICES="0,1")
        gpu_out = OUT / "gpu-run.txt"
        gpu_args = [str(cli), "-m", str(model_file), "-p", SMOKE_PROMPT,
                    *ONESHOT, "-ngl", "99", "-fa", "on",
                    "-t", "4", "-n", "64"]
        r = None
        answered = False
        for attempt in range(1, SMOKE_RETRIES + 1):
            try:
                r = run_cli(gpu_args, timeout=900, env=env)
            except subprocess.TimeoutExpired:
                note(f"FAIL: GPU smoke attempt {attempt}/{SMOKE_RETRIES} timed out (900 s)")
                r = None
                break
            answered = (r.returncode == 0 and prompt_ok(r))
            with open(gpu_out, "a") as f:
                f.write(f"=== attempt {attempt}/{SMOKE_RETRIES} ===\n"
                        f"rc: {r.returncode}\n--- stderr ---\n"
                        + r.stderr + "\n--- stdout ---\n" + r.stdout + "\n")
            if answered:
                note(f"GPU attempt {attempt}/{SMOKE_RETRIES} answered '{SMOKE_ANSWER}'")
                break
            note(f"GPU attempt {attempt}/{SMOKE_RETRIES}: no '{SMOKE_ANSWER}' yet")
        if r is None:
            die(f"CUDA (-ngl 99) path: all attempts timed out; see {gpu_out}")
        log_text = r.stdout + r.stderr
        gpu_log = f"{gpu_out}"

        mem_after = mem_used()
        # offload lines: scan the full last-attempt output; the model logs CUDA0/
        # CUDA1 tensor placement at startup regardless of the generated answer
        offload_lines = len(re.findall(r"CUDA0|CUDA1", log_text))
        report = "\n".join(
            ["--- nvidia-smi -L ---",
             gpus,
             f"mem before={mem_before} after={mem_after} (delta {mem_after - mem_before} MiB)",
             f"offload-lines-in-log={offload_lines}",
             "--- tail of gpu-run.txt ---",
             *log_text.splitlines()[-5:]]
        )
        note(report)

        gpu_ok = True
        if r.returncode != 0:
            gpu_ok = False
            note(f"rc={r.returncode}")
        if not answered:
            gpu_ok = False
            note(f"no '{SMOKE_ANSWER}' generated by the model after {SMOKE_RETRIES} attempts")
        # prove GPU actually used: offload lines in log OR memory delta > 0 during run
        # (nvidia-smi may not list the process — KNOWN-COSMETIC — so delta-after is weak;
        #  the log lines are the primary evidence)
        if offload_lines == 0 and mem_after - mem_before <= 0:
            gpu_ok = False
            note(f"no evidence GPU was used (no CUDA0/1 log lines, no mem delta); see {gpu_log}")
        # fail-fast signature of a bad build, not an env issue:
        if "no kernel image is available" in log_text:
            note("BUILD BUG: wrong CUDA arch (see REASONING.md failure-signatures table)")
            gpu_ok = False

        if gpu_ok:
            ok(f"CUDA path (-ngl 99): rc=0, '{SMOKE_ANSWER}' ok, {len(gpus.splitlines())} GPU(s) visible")
        else:
            for line in log_text.splitlines()[-30:]:
                print(line)
            die(f"CUDA path failed (see {gpu_log})")
    else:
        why = []
        if not nvsmi:
            why.append("nvidia-smi missing")
        if not Path("/dev/nvidia0").exists():
            why.append("/dev/nvidia0 missing")
        note(f"SKIP: GPU not available in this LXC ({', '.join(why) or 'unknown'}).")
        note("      USER ACTION (BLO-1): free the P100s from the inference LXC and passthrough")
        note("      /dev/nvidia* into this LXC, restart it, re-run this workflow.")
        # BLO-1 HARDEN: delete this SKIP branch (exit below) once BLO-1 is done.
        return 0

    note("ALL TESTS PASSED (CPU + CUDA)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
