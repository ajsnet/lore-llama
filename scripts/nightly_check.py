#!/usr/bin/env python3
"""Check whether a nightly build is due, and which upstream release to build.

Shared with scripts/build.py via `import build` (same dir): tag resolution
lives in build.py (resolve_latest_tag) so the check and the build can't
drift (REASONING.md R3: llama.cpp marks EVERY b* release prerelease, so
/releases/latest is a trap — v0.3.0/v0.2.0 would win; scan releases?per_page=20
for the max b* instead).

usage: nightly_check.py [b<NNN>]   (no arg = "latest", same resolution as build.py)

Emits one `key=value` per line (the caller appends to $GITHUB_OUTPUT in CI;
runnable on a laptop too):
  should_build=true|false     (false iff release nightly-<tag> already exists)
  upstream_tag=b<NNN>
  upstream_commitish=<sha>    (llama.cpp-side sha, recorded in release notes)
  nightly_tag=nightly-b<NNN>
  nightly_html_url=...        (only when should_build=false)

Token policy (R27/R28/R29): the upstream reads are unauthenticated (public
API). The nightly-existence read uses whatever token gh already knows —
GH_TOKEN > GITHUB_TOKEN > gh auth. In the check job GH_TOKEN is the
RELEASE_TOKEN PAT: R27 observed JWT release READS 403ing here, and the PAT
was proven read+write-capable by the release-test workflow 2026-08-25.
Set GH_REPO in CI (no checkout context needed). Exit: 0 answered, 3 upstream
resolution failed, 6 our-repo API failed.
"""

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

# Same-process import of build.py runs on a laptop, so the CUDA stub /
# LD_LIBRARY_PATH setup it performs at import time is harmless here (the
# /usr/local/cuda-12.9 dir just doesn't exist).
import build

UPSTREAM_REPO = "ggml-org/llama.cpp"


def _our_repo() -> str:
    owner_repo = os.environ.get("GH_REPO")
    if owner_repo:
        return owner_repo
    r = subprocess.run(["gh", "repo", "view", "--json", "nameWithOwner"],
                       capture_output=True, text=True, check=False)
    if r.returncode != 0:
        sys.exit(6)
    return json.loads(r.stdout)["nameWithOwner"]


def _gh_token() -> str:
    for var in ("GH_TOKEN", "GITHUB_TOKEN"):
        t = os.environ.get(var, "").strip()
        if t:
            return t
    r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True,
                       check=False)
    return r.stdout.strip()


def api(url: str) -> dict | list | None:
    tok = _gh_token()
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        **({"Authorization": f"Bearer {tok}"} if tok else {}),
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        print(f"ERROR: GET {url} -> HTTP {e.code}", file=sys.stderr)
        sys.exit(6)


def get_repo_release(release_name: str) -> dict | None:
    """Our repo's release by tag name (None if absent)."""
    r = api(f"https://api.github.com/repos/{_our_repo()}/releases/tags/{release_name}")
    if isinstance(r, dict):
        print(f"retrieved release {release_name}: {r['html_url']}", file=sys.stderr)
    return r


def main() -> int:
    wanted = (sys.argv[1] if len(sys.argv) > 1 else "").strip()
    # 'latest' is the workflow's default input — same as no arg.
    if wanted == "latest":
        wanted = ""
    if wanted:
        if not re.fullmatch(r"b[0-9]+(\.[0-9]+)?", wanted):
            print(f"ERROR: tag '{wanted}' must look like b<NNN>", file=sys.stderr)
            return 3
        tag = wanted
        print(f"explicit tag: {tag}", file=sys.stderr)
    else:
        tag = build.resolve_latest_tag()

    rel = api(f"https://api.github.com/repos/{UPSTREAM_REPO}/releases/tags/{tag}")
    commitish = (rel or {}).get("target_commitish") or ""
    if not re.fullmatch(r"[0-9a-f]{40}", commitish):
        print(f"ERROR: upstream commitish for {tag} is not a full SHA: {commitish!r}",
              file=sys.stderr)
        return 3

    nightly_tag = f"nightly-{tag}"
    print(f"upstream {tag} -> commitish {commitish}")
    existing = get_repo_release(nightly_tag)
    if existing and "--force" not in sys.argv:
        print("should_build=false")
        print(f"upstream_tag={tag}")
        print(f"upstream_commitish={commitish}")
        print(f"nightly_tag={nightly_tag}")
        print(f"nightly_html_url={existing['html_url']}")
        return 0
    if existing:
        print(f"--force: rebuild over existing release {nightly_tag} (release.sh replaces it)")

    print("should_build=true")
    print(f"upstream_tag={tag}")
    print(f"upstream_commitish={commitish}")
    print(f"nightly_tag={nightly_tag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
