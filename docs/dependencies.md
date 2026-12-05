# Runtime dependencies — llama-cpp-pascal (shared build)

This is a **shared-library** build: every executable is a thin binary that
links `libllama.so` / `libggml*.so` (plus the vendored CUDA runtime).
Where the libraries live in each distribution, and what the host must
provide, is documented here in both:

- `.deb`: installed at **`/usr/share/doc/llama-cpp-pascal/dependencies.md`**
  (the standard Debian package-doc location — *not* `/usr/share/llama-cpp`,
  which is not a dpkg convention for package docs).
- tarball: `share/doc/llama-cpp-pascal/dependencies.md` at the top of the
  archive — install it to `/usr/share/doc/llama-cpp-pascal/` if you do a
  manual install.

## Library layout (both distributions)

| Distribution | Executables | Shared libs (libllama, libggml, backends, libcudart.so.12) |
|---|---|---|
| `.deb` | `/usr/bin/` | `/usr/lib/llama-cpp/` |
| tarball | archive root (flat) | archive root (flat, next to the binaries) |

Every binary and lib we build is stamped with
`RUNPATH=$ORIGIN:/usr/lib/llama-cpp`, so **both layouts work without any
loader-path setup**. The systemd service additionally sets
`LD_LIBRARY_PATH=/usr/lib/llama-cpp` as a second safety net. If you move
the files to other locations, export `LD_LIBRARY_PATH` pointing at the
directory holding `libllama.so`.

## Host requirements

### Hard (the `.deb` `Depends:` — apt satisfies these automatically)

- `libc6 (>= 2.39)` — glibc floor = the build host's glibc (Ubuntu 24.04)
- `libgcc-s1` — GCC runtime (libgcc_s)
- `libstdc++6` — C++ runtime
- `libgomp1` — OpenMP runtime (linked even on the CUDA path)
- `libopenblas0-pthread` (or `libopenblas0`) — CPU BLAS backend

For a **manual/tarball install** on a Debian/Ubuntu host, the equivalent is:

```sh
apt install libstdc++6 libgomp1 libopenblas0-pthread
```

(`libc6` and `libgcc-s1` are present on any working system.)

### Recommended

- `libcublas12` — cuBLAS for GPU matmul. dlopen'd at runtime: everything
  installs and runs headless without it; GPU performance wants it. On the
  test fleet the NVIDIA 580 driver stack provides it.

### Provided by the NVIDIA driver (not by any apt package we ship)

- `libcuda.so.1` — the driver API. It is **linked**, not dlopen'd, so it
  must be resolvable to load ANY binary, even for `--version`.
  - A **580-series driver is required** (CUDA 12.9 branch; 535.x will not
    work — see the repo REASONING.md R35).
  - On a box with **no** NVIDIA driver libs, load fails. A CPU-only box
    can work around it by symlinking the CUDA toolkit's
    `…/lib/stubs/libcuda.so` (SONAME `libcuda.so.1`) into the loader path;
    CUDA init then fails cleanly and CPU/OpenBLAS inference works.

## Tarball install (manual)

```sh
sha256sum -c llama-bins-bNNNN-cuda.tar.gz.sha256
mkdir -p /opt/llama-cpp && tar xzf llama-bins-bNNNN-cuda.tar.gz -C /opt/llama-cpp
/opt/llama-cpp/llama-cli --version          # RUNPATH=$ORIGIN finds the sibling libs
```

Optional, for PATH convenience: symlink or copy the tools you use into
`/usr/local/bin` **and** keep the libs reachable (`LD_LIBRARY_PATH` or
copy the libs to a ldconfig'd dir — RUNPATH already covers
`/usr/lib/llama-cpp`, so that location needs no extra setup).

Service wiring (same files the `.deb` installs via dpkg):

- `etc/default/llama-cpp` → `/etc/default/llama-cpp` (all tunables; conffile in the deb)
- `etc/systemd/llama-cpp.service` → `/lib/systemd/system/llama-cpp.service`
