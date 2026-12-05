#!/usr/bin/env python3
"""Build the latest (or a given) llama.cpp RELEASE as a SHARED-LIB build
(BUILD_SHARED_LIBS=ON) exposing both the CPU (OpenBLAS) and CUDA (sm_60)
backends. The executables are thin binaries linking libllama/libggml*.so,
staged alongside them; R41 (REASONING.md) records why shared does not
re-open the glibc problem and cuts assets from ~2GB to tens of MB.

Host facts (see REASONING.md R1/R2 for the build, R20a/b for paths):
  - Local dev box: Debian 13 (trixie), i9-14900K (16 vCPU), ~33 GB RAM.
    CUDA 12.9 toolkit at /usr/local/cuda-12.9 (12.x is the LAST line supporting
    sm_60; CUDA 13 dropped Pascal. Do NOT "upgrade" to 13.x — REASONING.md R2).
  - Hosted build (build-only.yaml, ubuntu-24.04): CUDA 12.9 as DEBs
    (cuda-nvcc-12-9 + cuda-cudart-12-9 + cuda-crt-12-9 + libcublas-12-9 +
    libcublas-dev-12-9 from NVIDIA's ubuntu2404 repo — cuBLAS is required to
    link ggml-cuda, REASONING.md R5). Same install root,
    /usr/local/cuda-12.9 — no path churn.

The build flags are the unified build: nvcc gate + GGML_CUDA=ON
CMAKE_CUDA_ARCHITECTURES=60 + OpenBLAS + `-O3 -march=x86-64-v3`. march is v3
(AVX2+FMA floor), never native: the hosted build must run on the P100 LXC's
i9-14900K and nothing weaker we care about (REASONING.md R22).

Modes:
  build.py [TAG]               Build + smoke-test; create tgz artifact; no cleanup.
                               Local path (test.py needs the build tree, so we
                               never delete it here).
  build.py [TAG] --with-deb    Legacy alias: same as above + create .deb artifact.
  build.py [TAG] --stage       Hosted path (step 1 of 3): build + smoke-test,
                               strip binaries + shared libs, copy full toolset +
                               libllama/libggml*.so + libcudart.so.12 +
                               build-info.txt to artifacts/staged/, stamp
                               RUNPATH, run the runtime-dependency gate, then
                               delete the build tree and src/ to free ~6–10 GB
                               of disk before packaging.
  build.py [TAG] --package-tgz Hosted path (step 2 of 3): assemble the distribution
                               tarball from artifacts/staged/.  No build required;
                               run after --stage + apt purge.
  build.py [TAG] --package-deb Hosted path (step 3 of 3): build and gate the .deb
                               from artifacts/staged/. No build required.

Usage: build.py [TAG|latest] [--stage | --package-tgz | --package-deb | --with-deb]
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

LLAMA_REPO = "ggml-org/llama.cpp"
ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src"
OUT_DIR = ROOT / "artifacts"
STAGED_DIR = OUT_DIR / "staged"
DEB_SRC_DIR = ROOT / "deb-src"
DEB_PKG = "llama-cpp-pascal"
CUDA_HOME = Path("/usr/local/cuda-12.9")

# llama.cpp's CMake build invokes `nvcc` BY NAME, so it must be on PATH. Also:
#  * put the toolkit lib dir on LD_LIBRARY_PATH so the linked binaries resolve
#    libcudart.so.12 etc. at runtime. On older local boxes (CUDA 13-era
#    layout) libs live in <home>/lib64; on the hosted NVIDIA-apt layout they live in
#    targets/<arch>/lib — probe both.
#  * put the toolkit STUB dir on the path too: cuda-driver-dev-12-9 (dep of
#    cuda-crt-12-9) ships the unsuffixed `<stubs>/libcuda.so`. On a GPU-less
#    hosted runner the only libcuda.* in existence is that stub, so without
#    it on the path `llama-cli` dies at load with
#    "libcuda.so.1: cannot open shared object file" (run 32803071279).
#    The stub lets the binary LOAD; CUDA init then fails cleanly inside
#    (ggml_cuda_init ERROR line) and CPU/`--version` work as designed.
os.environ["PATH"] = f"{CUDA_HOME / 'bin'}:{os.environ.get('PATH', '')}"


def _cuda_lib_dir() -> Path | None:
    """Toolkit lib dir on this host: <home>/lib64 (self-hosted CUDA 13-era
    layout) or <home>/targets/x86_64-linux/lib (hosted NVIDIA-apt layout)."""
    for sub in ("lib64", "targets/x86_64-linux/lib"):
        d = CUDA_HOME / sub
        if d.is_dir():
            return d
    return None


def _setup_ld_path() -> None:
    d = _cuda_lib_dir()
    if not d:
        return
    stubs = d / "stubs"
    if stubs.is_dir() and (stubs / "libcuda.so").is_file():
        soname = subprocess.run(["readelf", "-d", str(stubs / "libcuda.so")],
                                capture_output=True, text=True, check=False).stdout
        for line in soname.splitlines():
            if "SONAME" in line and "[" in line:
                print(f"libcuda stub SONAME: {line.split('[')[-1].rstrip(']')} "
                      f"(stubs/libcuda.so)")
                break
        # llama-cli NEEDs libcuda.so.1 at load. With a real NVIDIA driver the
        # file exists system-wide; on a GPU-less host the only libcuda around
        # is that stub — a file named 'libcuda.so' whose SONAME happens to be
        # libcuda.so.1, so the loader can never find it by name. Create the
        # missing name in a scratch dir WE own (the toolkit dir is root-owned
        # on the hosted runner — writing there gets PermissionError, see
        # run 32807385247) and add it to the front of the path.
        ld_so = subprocess.run(["ldconfig", "-p"], capture_output=True,
                               text=True, check=False).stdout
        if not any(re.match(r"\s*libcuda\.so\.1", ln) for ln in ld_so.splitlines()):
            scratch = ROOT / ".cudastub"
            if not scratch.exists():
                scratch.mkdir()
            link = scratch / "libcuda.so.1"
            if not link.exists():
                os.symlink(str(stubs / "libcuda.so"), link)
            print(f"NOTE: no real driver libcuda.so.1 on this box — using "
                  f"toolkit stub (no-op driver): {link}")
            lsp = os.environ.get("LD_LIBRARY_PATH", "")
            os.environ["LD_LIBRARY_PATH"] = f"{scratch.as_posix()}{':' + lsp if lsp else ''}"
    for libdir in [d, stubs]:
        if libdir.is_dir() and libdir.as_posix() not in os.environ.get("LD_LIBRARY_PATH", ""):
            lsp = os.environ.get("LD_LIBRARY_PATH", "")
            os.environ["LD_LIBRARY_PATH"] = f"{libdir.as_posix()}{':' + lsp if lsp else ''}"


_setup_ld_path()


def die(msg: str, code: int = 1) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def find_ldconfig() -> str:
    """ldconfig may not be on a dev user's PATH on Debian (it lives in /usr/sbin)."""
    return shutil.which("ldconfig") or "/usr/sbin/ldconfig"


def sh(*cmd: str, check: bool = True) -> str:
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if check and r.returncode != 0:
        print(r.stdout, file=sys.stderr)
        print(r.stderr, file=sys.stderr)
        die(f"command failed (rc={r.returncode}): {' '.join(str(c) for c in cmd)}", 1)
    return r.stdout


def sha256_file(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# RUNPATH stamped into every staged ELF (binaries + our libs). $ORIGIN serves
# the flat tarball layout (libs next to the binaries); /usr/lib/llama-cpp
# serves the deb layout. The service unit's LD_LIBRARY_PATH is a second
# safety net (R41 risk (a): loader-path fragility is the shared build's
# new failure class — pin the search path, don't rely on ldconfig).
RUNPATH = "$ORIGIN:/usr/lib/llama-cpp"


def strip_binary(path: Path) -> None:
    """Strip debug symbols from an ELF executable (--strip-unneeded preserves
    dynamic export table — safe for both executables and shared libs)."""
    r = subprocess.run(["strip", "--strip-unneeded", str(path)],
                       capture_output=True, check=False)
    if r.returncode != 0:
        # Non-fatal: some CUDA ELF objects are already minimal; log and continue.
        print(f"NOTE: strip skipped {path.name}: {r.stderr.strip()}", file=sys.stderr)


def resolve_latest_tag() -> str:
    """Highest b* tag among the first 20 upstream releases.

    /releases/latest SKIPS prereleases, and ggml-org/llama.cpp marks every
    bNNNNN release as prerelease — it would return the ancient semver
    (v0.2.0/v0.3.0 era). Scanning `releases?per_page=20` and taking the
    max b* is the one allowed resolution (REASONING.md R3). Shared with
    scripts/nightly_check.py so the check job and the build can never
    disagree on what "latest" means.
    """
    url = f"https://api.github.com/repos/{LLAMA_REPO}/releases?per_page=20"
    with urllib.request.urlopen(url, timeout=60) as r:
        releases = json.load(r)
    b = [(int(re.match(r"b([0-9]+)", rel["tag_name"]).group(1)), rel["tag_name"])
         for rel in releases if re.fullmatch(r"b[0-9]+", rel.get("tag_name") or "")]
    if not b:
        die("no b* release found in the first 20 releases", 3)
    tag = max(b)[1]
    print(f"latest b* release tag: {tag}")
    return tag


def _is_elf(path: Path) -> bool:
    with open(path, "rb") as f:
        return f.read(4) == b"\x7fELF"


def set_rpath(path: Path) -> None:
    """Stamp RUNPATH on a staged ELF. patchelf --set-rpath writes a
    DT_RUNPATH; $ORIGIN is passed literally (no shell involved)."""
    r = subprocess.run(["patchelf", "--set-rpath", RUNPATH, str(path)],
                       capture_output=True, text=True, check=False)
    if r.returncode != 0:
        die(f"patchelf failed on {path.name}: {r.stderr.strip()}", 6)


def _is_shared_lib_name(name: str) -> bool:
    """True for shared-library FILE names (libfoo.so, libfoo.so.1.2.3); False
    for .a, python/pybind scratch, and non-library files."""
    if "_python" in name or "_pybind" in name:
        return False
    return re.fullmatch(r"lib\S*\.so(\.\d+)*", name) is not None


def _copy_shared_libs(src_libdir: Path, dest_dir: Path, strip: bool = True) -> int:
    """Copy shared libs (real files, stripped) + soname symlinks from the
    build output dir into dest_dir. Upstream sets CMAKE_LIBRARY_OUTPUT
    DIRECTORY == CMAKE_RUNTIME_OUTPUT_DIRECTORY == build/bin, so libs and
    executables land in the SAME bin/ dir; this filters on lib*.so* names
    and skips the executables. Returns the number of real files copied."""
    copied = 0
    if not src_libdir.is_dir():
        die(f"no {src_libdir} — shared build expected (BUILD_SHARED_LIBS=ON)", 6)
    for p in sorted(src_libdir.iterdir()):
        if p.is_symlink():
            if _is_shared_lib_name(p.name):
                os.symlink(p.readlink(), dest_dir / p.name)
            continue
        if not (p.is_file() and _is_shared_lib_name(p.name)):
            continue
        dest = dest_dir / p.name
        shutil.copy2(p, dest)
        if strip:
            strip_binary(dest)
        os.chmod(dest, 0o644)
        copied += 1
    if copied == 0:
        die(f"no shared libs found in {src_libdir} — BUILD_SHARED_LIBS=ON?", 6)
    return copied


def _norm_pkg(pkg: str) -> str:
    """Normalize build-host package names to Debian target conventions.

    CUDA toolkit packages use libfoo-NN-MM (e.g. libcublas-12-9); the
    matching Debian package is libfooNN (libcublas12).  Also strip the
    Debian t64 transition suffix so libssl3t64 == libssl3 for comparison.
    Multiarch packages (e.g. libc6-i386) normalize to the base name (libc6)
    so that the build host's i386/amd64 dpkg -S result matches the control's
    architecture-neutral Depends entry.
    """
    m = re.match(r'^(lib[A-Za-z]+)-(\d+)-\d+$', pkg)
    if m:
        return m.group(1) + m.group(2)
    if pkg.endswith("t64"):
        return pkg[:-3]
    m = re.match(r'^(.+)-(i386|amd64|arm64|armhf|armel|s390x|ppc64el|mips64el|riscv64)$', pkg)
    if m:
        return m.group(1)
    return pkg


def _runtime_dep_gate(staged_dir: Path) -> None:
    """Hard gate: every shared lib the staged tree NEEDS must be either staged
    in the distribution itself or provided by a package named in the deb
    control Depends:/Recommends:. Fails the build if a runtime dep is
    missing from the packaging — the shared build's loader fragility (R41
    risk (a)) is controlled here, at build time, on a host that has them.

    Exempt: libcuda.so.1 — the driver API, LINKED (not dlopen'd), provided
    by the NVIDIA 580.x driver on run hosts, not by apt; on the GPU-less
    build host it resolves to the CUDA toolkit stub (see _setup_ld_path).
    """
    if not shutil.which("dpkg"):
        print("NOTE: dpkg not available — skipping runtime dep gate")
        return
    control = (DEB_SRC_DIR / "DEBIAN/control").read_text()
    allowed = []
    for line in control.splitlines():
        if line.startswith(("Depends:", "Recommends:")):
            for part in line.split(":", 1)[1].split(","):
                part = part.strip()
                if part:
                    # Strip version parens; keep both sides of `|` alternates.
                    allowed.extend(t for t in part.replace("(", " ").replace(")", " ").split()
                                   if t != "|")
    allowed_norm = {_norm_pkg(a) for a in allowed}
    staged = {p.name for p in staged_dir.iterdir()}
    targets = [staged_dir / "llama-cli", staged_dir / "llama-server"]
    for p in sorted(staged_dir.iterdir()):
        if p.is_file() and not p.is_symlink() and _is_shared_lib_name(p.name):
            targets.append(p)
    # Prepend the staged dir to the existing loader path (which carries the
    # CUDA toolkit dir + the libcuda.so.1 stub symlink, see _setup_ld_path).
    lsp = os.environ.get("LD_LIBRARY_PATH", "")
    env = dict(os.environ, LD_LIBRARY_PATH=f"{staged_dir}{':' + lsp if lsp else ''}")
    checked = 0
    for t in targets:
        if not t.exists():
            continue
        out = subprocess.run(["ldd", str(t)], capture_output=True, text=True,
                             check=False, env=env).stdout
        for line in out.splitlines():
            m = re.match(r"^\s*(\S+\.so\S*)\s+=>\s+(\S+)", line)
            if not m:
                continue
            name, target = m.group(1), m.group(2)
            if name in ("libcuda.so.1", "linux-vdso.so.1") or target in ("*", "[0x0]"):
                continue
            if target == "not found":
                die(f"runtime dep of {t.name} not resolvable on build host: {name}", 5)
            if Path(target).name in staged:
                continue  # shipped inside the distribution itself
            # Canonicalize: on Ubuntu noble /lib -> usr/lib, so ldd returns
            # /lib/... but dpkg's database has /usr/lib/... — resolve first.
            real_target = str(Path(target).resolve())
            r = subprocess.run(["dpkg", "-S", real_target], capture_output=True,
                               text=True, check=False)
            pkg = r.stdout.split(":")[0].strip() if r.returncode == 0 else "?"
            if pkg not in allowed and _norm_pkg(pkg) not in allowed_norm:
                die(f"runtime dep {name} (provided by {pkg}) is neither staged "
                    f"nor in the control Depends:/Recommends: — add it to "
                    f"deb-src/DEBIAN/control", 5)
            checked += 1
    print(f"runtime dep gate: OK — {checked} external libs all covered by "
          f"staged files or control Depends:/Recommends:")


def _read_staged_stamp() -> str:
    """Read the build timestamp from artifacts/staged/build-info.txt."""
    info_path = STAGED_DIR / "build-info.txt"
    if info_path.is_file():
        for line in info_path.read_text().splitlines():
            if line.startswith("date="):
                return line[5:]
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stage_binaries(tag: str, build_dir: Path, build_info: list[str]) -> None:
    """Strip + copy all executables, shared libs and libcudart.so.12 into
    artifacts/staged/, stamp RUNPATH, run the runtime-dependency gate, and
    write build-info.txt. Called by --stage mode; deletes the build tree and
    src/ on completion to reclaim ~6–10 GB before packaging."""
    libcudart_src = (_cuda_lib_dir() / "libcudart.so.12") if _cuda_lib_dir() else None
    if not libcudart_src or not libcudart_src.is_file():
        die("libcudart.so.12 not found under toolkit lib dir — cannot stage for distribution", 6)

    STAGED_DIR.mkdir(parents=True, exist_ok=True)
    # Clear any previous staging run cleanly (files AND soname symlinks).
    for p in list(STAGED_DIR.iterdir()):
        if p.is_file() or p.is_symlink():
            p.unlink()

    staged = 0
    for p in sorted(build_dir.glob("bin/*")):
        if p.is_symlink() or _is_shared_lib_name(p.name) or not (p.is_file() and os.access(p, os.X_OK)):
            continue
        dest = STAGED_DIR / p.name
        shutil.copy2(p, dest)
        strip_binary(dest)
        os.chmod(dest, 0o755)
        staged += 1

    # Shared libs the executables link against (libllama/libggml*/backends).
    # Upstream emits them into build/bin (CMAKE_LIBRARY_OUTPUT_DIRECTORY).
    libs = _copy_shared_libs(build_dir / "bin", STAGED_DIR, strip=True)

    # Vendor the CUDA runtime alongside the executables.
    dest = STAGED_DIR / libcudart_src.name
    shutil.copy2(libcudart_src, dest)
    os.chmod(dest, 0o644)

    # Stamp RUNPATH on everything WE built (binaries + our libs). The vendored
    # NVIDIA libcudart keeps its own (empty) path metadata, untouched;
    # build-info.txt is not an ELF.
    for p in sorted(STAGED_DIR.iterdir()):
        if (p.is_file() and not p.is_symlink()
                and p.name != "libcudart.so.12" and _is_elf(p)):
            set_rpath(p)

    (STAGED_DIR / "build-info.txt").write_text("\n".join(build_info) + "\n")

    print(f"staged {staged} executables + {libs} shared libs + libcudart.so.12 "
          f"+ build-info.txt → {STAGED_DIR}")

    # Gate BEFORE deleting the build tree: a missing runtime dep fails the
    # run here, not a fleet host's loader at 2am.
    _runtime_dep_gate(STAGED_DIR)

    # Reclaim disk: build tree (~6–10 GB) and source tree.
    print(f"cleanup: rm -rf {build_dir}")
    subprocess.run(["rm", "-rf", str(build_dir)])
    print(f"cleanup: rm -rf {SRC_DIR}")
    subprocess.run(["rm", "-rf", str(SRC_DIR)])


def _service_install_files() -> list[tuple[Path, str]]:
    """(src, arcname) pairs for the service/config files shipped by BOTH the
    deb and the tgz (deb-src is the single source, R34). In the tgz they sit
    under etc/ for manual install: copy etc/default/llama-cpp to
    /etc/default/ and etc/systemd/llama-cpp.service to /lib/systemd/system/."""
    return [
        (DEB_SRC_DIR / "etc/default/llama-cpp", "etc/default/llama-cpp"),
        (DEB_SRC_DIR / "lib/systemd/system/llama-cpp.service", "etc/systemd/llama-cpp.service"),
    ]


def _package_tgz(tag: str) -> Path:
    """Assemble the distribution tarball from the pre-staged artifacts/staged/.
    Used by both --package-tgz (hosted, after apt purge) and the legacy default
    path (local builds, reads from the build tree directly).
    Pass staged=True to read from STAGED_DIR; False to receive src_dir directly."""
    if not STAGED_DIR.is_dir():
        die("artifacts/staged/ not found — run with --stage first", 5)
    pkg = OUT_DIR / f"llama-bins-{tag}-cuda.tar.gz"
    with tarfile.open(pkg, "w:gz") as tf:
        for p in sorted(STAGED_DIR.iterdir()):
            if p.is_file() or p.is_symlink():
                tf.add(p, arcname=p.name)
        for src, arc in _service_install_files():
            tf.add(src, arcname=arc)
        # Same dependency doc the .deb ships (deb: /usr/share/doc/… — the
        # standard location for package docs, not /usr/share/llama-cpp).
        deps_doc = ROOT / "docs" / "dependencies.md"
        if deps_doc.is_file():
            tf.add(deps_doc, arcname="share/doc/llama-cpp-pascal/dependencies.md")
    print(f"sha256 {sha256_file(pkg)}  {pkg.name}")
    print(f"ARTIFACT: {pkg}")
    return pkg


def _package_tgz_from_build(tag: str, build_dir: Path,
                             build_info: list[str]) -> Path:
    """Legacy tgz path (no --stage): read directly from the build tree.
    Used by local builds and the --with-deb path so the build tree is preserved
    for test.py. Strips binaries when copying into the archive staging area.
    Stages shared libs + stamps RUNPATH like the hosted --stage path."""
    libcudart_src = (_cuda_lib_dir() / "libcudart.so.12") if _cuda_lib_dir() else None
    if not libcudart_src or not libcudart_src.is_file():
        die("libcudart.so.12 not found — cannot create tgz", 6)

    pkg = OUT_DIR / f"llama-bins-{tag}-cuda.tar.gz"
    stage = ROOT / ".pkgstage"
    if stage.exists():
        subprocess.run(["rm", "-rf", str(stage)])
    stage.mkdir()
    (stage / "build-info.txt").write_text("\n".join(build_info) + "\n")

    for p in sorted(build_dir.glob("bin/*")):
        if not (p.is_file() and os.access(p, os.X_OK)):
            continue
        dest = stage / p.name
        shutil.copy2(p, dest)
        strip_binary(dest)
        os.chmod(dest, 0o755)

    # Shared libs the executables link against (same as the deb and --stage).
    _copy_shared_libs(build_dir / "bin", stage, strip=True)

    for p in sorted(stage.iterdir()):
        if (p.is_file() and not p.is_symlink()
                and p.name != libcudart_src.name and _is_elf(p)):
            set_rpath(p)

    # Vendor libcudart.so.12 (same as deb — tgz consumers also need it).
    shutil.copy2(libcudart_src, stage / libcudart_src.name)
    os.chmod(stage / libcudart_src.name, 0o644)

    # Service/config files, same as the deb (R34; tgz = manual install).
    for src, arc in _service_install_files():
        dest = stage / arc
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)

    with tarfile.open(pkg, "w:gz") as tf:
        for p in sorted(stage.iterdir()):
            tf.add(p, arcname=p.name)
        deps_doc = ROOT / "docs" / "dependencies.md"
        if deps_doc.is_file():
            tf.add(deps_doc, arcname="share/doc/llama-cpp-pascal/dependencies.md")
    subprocess.run(["rm", "-rf", str(stage)])
    print(f"sha256 {sha256_file(pkg)}  {pkg.name}")
    print(f"ARTIFACT: {pkg}")
    return pkg


def build_deb(tag: str, build_dir: Path, stamp: str) -> Path:
    """Stage the deb-source tree, stamp binaries/libcudart in, build + gate the
    .deb from the live build tree. Used by the legacy --with-deb path.
    Returns the artifact path."""
    return _build_deb_impl(tag, stamp, build_dir=build_dir)


def build_deb_from_staged(tag: str, stamp: str) -> Path:
    """Build the .deb from the pre-staged artifacts/staged/ directory.
    Used by --package-deb (hosted path, after apt purge + --stage).
    Returns the artifact path."""
    if not STAGED_DIR.is_dir():
        die("artifacts/staged/ not found — run with --stage first", 6)
    return _build_deb_impl(tag, stamp, staged_dir=STAGED_DIR)


def _build_deb_impl(tag: str, stamp: str,
                    build_dir: Path | None = None,
                    staged_dir: Path | None = None) -> Path:
    """Shared deb-packaging implementation. Exactly one of build_dir / staged_dir
    must be provided. staged_dir is a flat directory of stripped executables +
    shared libs + libcudart.so.12 (RUNPATH already stamped). build_dir is the
    cmake build root (libs + executables both in bin/ — upstream sets
    CMAKE_LIBRARY_OUTPUT_DIRECTORY == CMAKE_RUNTIME_OUTPUT_DIRECTORY)."""
    if not shutil.which("dpkg-deb"):
        die("dpkg-deb not found (apt install dpkg-dev)", 6)

    if staged_dir:
        libcudart = staged_dir / "libcudart.so.12"
    else:
        libcudart = (_cuda_lib_dir() / "libcudart.so.12") if _cuda_lib_dir() else None

    if not libcudart or not libcudart.is_file():
        die("libcudart.so.12 not found — cannot vendor the runtime", 6)

    stage = ROOT / ".debstage"
    if stage.exists():
        subprocess.run(["rm", "-rf", str(stage)])
    shutil.copytree(DEB_SRC_DIR, stage)

    # Stamp the FULL build output into the FHS tree.  When reading from
    # staged_dir the executables/libs are already stripped + RUNPATH-stamped;
    # when reading from build_dir we strip on copy and stamp RUNPATH here.
    required_bins = ("llama-cli", "llama-server")
    required_libs = ("libllama.so",)  # shared build: thin binaries link these
    staged = 0

    if staged_dir:
        for p in sorted(staged_dir.iterdir()):
            if p.name in ("libcudart.so.12", "build-info.txt"):
                continue
            if p.is_symlink() or (p.is_file() and _is_shared_lib_name(p.name)):
                dest = stage / "usr/lib/llama-cpp" / p.name
                if p.is_symlink():
                    os.symlink(p.readlink(), dest)
                else:
                    shutil.copy2(p, dest)
                    os.chmod(dest, 0o644)
                staged += 1
                continue
            if not (p.is_file() and os.access(p, os.X_OK)):
                continue
            dest = stage / "usr/bin" / p.name
            shutil.copy2(p, dest)
            os.chmod(dest, 0o755)
            staged += 1
    else:
        assert build_dir is not None
        for p in sorted(build_dir.glob("bin/*")):
            if not (p.is_file() and os.access(p, os.X_OK)):
                continue
            dest = stage / "usr/bin" / p.name
            shutil.copy2(p, dest)
            strip_binary(dest)
            set_rpath(dest)
            os.chmod(dest, 0o755)
            staged += 1
        libdir = stage / "usr/lib/llama-cpp"
        staged += _copy_shared_libs(build_dir / "bin", libdir, strip=True)
        for p in sorted(libdir.iterdir()):
            if p.is_file() and not p.is_symlink():
                set_rpath(p)

    missing = [n for n in required_bins if not (stage / "usr/bin" / n).exists()]
    missing += [n for n in required_libs
                if not (stage / "usr/lib/llama-cpp" / n).exists()]
    if missing:
        die(f"required files missing after staging: {' '.join(missing)}", 5)

    # Dependency doc, standard package-doc location — same file the tgz
    # carries under share/doc/llama-cpp-pascal/.
    deps_doc = ROOT / "docs" / "dependencies.md"
    if deps_doc.is_file():
        docdir = stage / "usr/share/doc" / DEB_PKG
        docdir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(deps_doc, docdir / "dependencies.md")
        os.chmod(docdir / "dependencies.md", 0o644)

    # .keep files exist only to force git to track otherwise-empty dirs; they
    # must never ship in the .deb.
    for keep in stage.rglob(".keep"):
        keep.unlink()

    # Vendor the CUDA runtime so the install host needs no NVIDIA apt repo.
    shutil.copy2(libcudart, stage / "usr/lib/llama-cpp" / libcudart.name)
    os.chmod(stage / "usr/lib/llama-cpp" / libcudart.name, 0o644)

    print(f"deb staging: {staged} files under bin/ + lib/ + doc/")

    deb_version = f"0.0.{tag}-1"
    control_tmpl = (stage / "DEBIAN/control").read_text()
    files = [p for p in stage.rglob("*") if p.is_file() and p.parent.name != "DEBIAN"]
    installed_size_kb = max(sum(p.stat().st_size for p in files) // 1024 + 1, 1)
    control = control_tmpl.replace("@VERSION@", deb_version)
    control = control.replace("@INSTALLED_SIZE_KB@", str(installed_size_kb))
    control = control.replace("@BUILD_HOST@", f"Ubuntu 24.04 (GitHub-hosted runner) via llama-pascal build-only workflow; build-info tag={tag} date={stamp}")
    (stage / "DEBIAN/control").write_text(control)

    deb = OUT_DIR / f"{DEB_PKG}_{deb_version}_amd64.deb"
    # --root-owner-group: CI is non-root; ownership is stamped 0:0 at build time.
    sh("dpkg-deb", "--build", "--root-owner-group", str(stage), str(deb))
    # Well-formedness gate (BLO-2 scope bar: dpkg-deb -I/-c pass).
    print("--- dpkg-deb -I (control) ---")
    print(sh("dpkg-deb", "-I", str(deb)))
    print("--- dpkg-deb -c (contents) ---")
    print(sh("dpkg-deb", "-c", str(deb)))
    subprocess.run(["rm", "-rf", str(stage)])
    print(f"sha256 {sha256_file(deb)}  {deb.name}")
    print(f"ARTIFACT: {deb}")
    return deb


def main() -> int:
    args = list(sys.argv[1:])
    with_deb = "--with-deb" in args
    do_stage = "--stage" in args
    do_pkg_tgz = "--package-tgz" in args
    do_pkg_deb = "--package-deb" in args
    for flag in ("--with-deb", "--stage", "--package-tgz", "--package-deb"):
        if flag in args:
            args.remove(flag)

    tag = args[0] if args else "latest"
    OUT_DIR.mkdir(exist_ok=True)

    # --- packaging-only modes (no build needed) -----------------------------------
    if do_pkg_tgz or do_pkg_deb:
        if tag == "latest":
            tag = resolve_latest_tag()
        if not re.fullmatch(r"b[0-9]+(\.[0-9]+)?", tag):
            die(f"unexpected tag '{tag}' (expected b<digit>*)", 3)
        if do_pkg_tgz:
            _package_tgz(tag)
        if do_pkg_deb:
            stamp = _read_staged_stamp()
            build_deb_from_staged(tag, stamp)
        return 0

    # --- dependency gate --------------------------------------------------------
    deps = ["cmake", "ninja", "jq", "curl", "g++", "pkg-config", "nvcc",
            "patchelf"]  # patchelf: RUNPATH stamping for the shared build
    missing = [t for t in deps if not shutil.which(t)]
    if not (CUDA_HOME / "bin" / "nvcc").exists():
        missing.append(str(CUDA_HOME / "bin" / "nvcc"))
    if missing:
        print(f"ERROR: missing build dependencies: {' '.join(missing)}", file=sys.stderr)
        print("Local: deps should already be installed. Hosted: build-only.yaml installs it.", file=sys.stderr)
        print("cuda-nvcc-12-9 cuda-cudart-12-9 cuda-crt-12-9 from NVIDIA's ubuntu2404 repo.", file=sys.stderr)
        return 2
    if not shutil.which("nvidia-smi"):
        print("NOTE: nvidia-smi not on PATH (fine for build; needed for gpu-test)")

    # --- CUDA math_functions.h / newer-glibc header conflict — DISABLED 2026-08-25
    # The old cuda_glibc241_patch.py was assumed inert on ubuntu 24.04, but that
    # was WRONG: it mutates CUDA's own headers in place and that mutation breaks
    # CUDA 12.9.86's build here (the 12.9 self-hosted build also predated this).
    # The self-hosted runner is gone (offline 2026-08-27), so the patch stays
    # commented out and is intentionally NOT re-enabled. If a "declaration ... has a different
    # exception specifier" (sinpi/cospi/sinpif/cospif) configure failure ever
    # recurs, read scripts/cuda_glibc241_patch.py for the failure signature and
    # past workaround context before acting.

    # --- resolve release tag -------------------------------------------------------
    SRC_DIR.mkdir(exist_ok=True)
    if tag == "latest":
        tag = resolve_latest_tag()
    if not re.fullmatch(r"b[0-9]+(\.[0-9]+)?", tag):
        die(f"unexpected tag '{tag}' (expected b<digit>*)", 3)

    # --- fetch source (re-fetch per tag) ------------------------------------------
    tarball_url = f"https://github.com/{LLAMA_REPO}/archive/refs/tags/{tag}.tar.gz"
    work = SRC_DIR / f"{LLAMA_REPO.split('/')[1]}-{tag}"  # archive extracts as <repo>-<tag>/
    tarball = work.parent / f"{tag}.tar.gz"
    for p in (work, tarball):
        if p.exists():
            subprocess.run(["rm", "-rf", str(p)])
    print(f"downloading {tarball_url}")
    urllib.request.urlretrieve(tarball_url, str(tarball))
    src_sha = sha256_file(tarball)
    print(f"sha256 {src_sha}  {tarball.name}")
    with tarfile.open(tarball) as tf:
        tf.extractall(SRC_DIR)
    if not work.is_dir():
        die(f"extracted dir {work} not found", 4)

    # --- build --------------------------------------------------------------------
    # Parallelism = vCPU count, capped at 16 (dev box: 16 vCPU / 33 GB RAM;
    # hosted ubuntu: 4 vCPU, cap never binds).
    job = min(os.cpu_count() or 8, 16)
    build_dir = ROOT / f"build-{tag}"
    subprocess.run(["rm", "-rf", str(build_dir)])

    # BLO-2: the fixed v3 floor (was generic -O3 only when --cpu-only
    # existed). Local builds get the same flags — one script, one build
    # (REASONING.md R22 records the -march trade-off).
    # BUILD_SHARED_LIBS=ON (R41→R42): thin executables link libllama/
    # libggml*.so emitted into build/bin (upstream sets CMAKE_LIBRARY_
    # OUTPUT_DIRECTORY == CMAKE_RUNTIME_OUTPUT_DIRECTORY == bin) — the
    # 2GB→~tens-of-MB asset change. The build tree keeps CMake's automatic
    # build-rpath (its own bin/ dir), so the smoke test below runs in place;
    # final RUNPATH is stamped at staging time (set_rpath).
    cc_flags = "-O3 -march=x86-64-v3"
    cmake_cmd = [
        "cmake", "-B", str(build_dir), str(work),
        f"-DCMAKE_BUILD_TYPE=Release",
        f"-DCMAKE_C_FLAGS={cc_flags}",
        f"-DCMAKE_CXX_FLAGS={cc_flags}",
        "-DBUILD_SHARED_LIBS=ON",
        "-DBUILD_TESTING=OFF", "-DGGML_NATIVE=OFF",
        "-DGGML_CUDA=ON", "-DGGML_CUDA_NCCL=ON", "-DCMAKE_CUDA_ARCHITECTURES=60",
        f"-DCMAKE_CUDA_COMPILER={CUDA_HOME}/bin/nvcc",
    ]
    # OpenBLAS: degrades gracefully instead of failing configure if ever absent.
    # (Both hosts install libopenblas-dev, so this is informational.)
    if "openblas" in sh(find_ldconfig(), "-p", check=False).lower():
        cmake_cmd += ["-DGGML_BLAS=ON", "-DGGML_BLAS_VENDOR=OpenBLAS"]
    else:
        print("NOTE: OpenBLAS not on this system — building without GGML_BLAS")
    print(" ".join(cmake_cmd))
    sh(*cmake_cmd)
    sh("cmake", "--build", str(build_dir), "--config", "Release", "-j", str(job))

    # --- smoke test ---------------------------------------------------------------
    cli = build_dir / "bin" / "llama-cli"
    if not cli.exists() or not os.access(cli, os.X_OK):
        die(f"{cli} missing after build", 5)
    print(sh(cli, "--version"))

    dynsyms = sh("nm", "-D", str(cli), check=False)
    cuda_syms = sum(1 for line in dynsyms.splitlines() if re.search(r"cuda[A-Z]", line))
    print(f"CUDA dynsyms: {cuda_syms}")
    ldd_out = sh("ldd", str(cli), check=False)
    if "openblas" in ldd_out.lower() or "cublas" in ldd_out or "cudart" in ldd_out:
        for line in ldd_out.splitlines():
            if "openblas" in line.lower() or "cublas" in line or "cudart" in line:
                print(line)
    else:
        print("NOTE: no OpenBLAS/cublas/cudart link visible")

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cuda_ver = re.search(r"release ([0-9.]+)", sh((CUDA_HOME / "bin" / "nvcc").as_posix(), "--version")).group(1)
    build_info = [
        f"tag={tag}",
        f"url={tarball_url}",
        f"src_sha256={src_sha}",
        f"date={stamp}",
        f"runner={sh('uname', '-n')} kernel={sh('uname', '-r')}",
        f"gcc: {sh('g++', '--version').splitlines()[0]}",
        f"nvcc: CUDA {cuda_ver} ({CUDA_HOME})",
        f"cmake: {sh('cmake', '--version').splitlines()[0]}",
        f"cmake_cmd={' '.join(cmake_cmd)}",
    ]

    # --- post-build path decision -------------------------------------------------
    if do_stage:
        # Hosted path: strip, stage, delete build tree + src to reclaim disk.
        # The workflow then purges large CUDA apt packages and calls
        # --package-tgz / --package-deb as separate steps.
        _stage_binaries(tag, build_dir, build_info)
        return 0

    # Legacy path (local + --with-deb): keep build tree for test.py.
    _package_tgz_from_build(tag, build_dir, build_info)
    if with_deb:
        build_deb(tag, build_dir, stamp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
