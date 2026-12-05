# llama-cpp-pascal .deb — staging tree

This is the **staging tree** of the `llama-cpp-pascal` package: the final
FHS layout, not yet root-owned. `scripts/build.py` copies this tree,
stamps the full build output into `usr/bin/` (every executable top-level in
the build's `bin/` — llama-cli, llama-server, llama-bench, llama-quantize,
llama-imatrix, the examples binaries, everything the tag produces), copies
the build's shared libs (`libllama.so*`, `libggml*.so*` — shared build,
R42) into `usr/lib/llama-cpp/`, vendors `libcudart.so.12` there too, copies
`docs/dependencies.md` to `usr/share/doc/llama-cpp-pascal/`, renders
`DEBIAN/control`
(`@VERSION@` / `@INSTALLED_SIZE_KB@` / `@BUILD_HOST@`), and runs
`dpkg-deb --build --root-owner-group` — that output *is* the installable
.deb; this directory itself is not.

Layout (what ends up in the final package):

- `usr/bin/` — FULL toolset of THIN binaries, stamped by build.py
  (whitelist-agnostic: any new tool an upstream tag adds is picked up
  automatically; the `llama` umbrella launcher is deliberately excluded;
  non-executable build scratch is ignored). Shared build (R42): each links
  the libs below; RUNPATH `$ORIGIN:/usr/lib/llama-cpp` stamped at build
- `usr/lib/llama-cpp/` — `libllama.so*` + `libggml*.so*` (incl. the
  dlopen'd `libggml-cuda.so` backend) + vendored `libcudart.so.12` (install
  host needs no NVIDIA apt repo)
- `usr/share/doc/llama-cpp-pascal/dependencies.md` — runtime-dep doc, same
  file the tarball carries under `share/doc/llama-cpp-pascal/`
- `lib/systemd/system/llama-cpp.service` — lean unit (`User=llama`,
  `LD_LIBRARY_PATH=/usr/lib/llama-cpp`, `EnvironmentFile=`); package-owned
  path so dpkg may update it (R34)
- `etc/default/llama-cpp` — CONFFILE: ALL tunables (state paths, port,
  threads, cache types, NGL, ...). dpkg never clobbers local edits;
  a changed maintainer version arrives as `.dpkg-dist`
- `etc/systemd/system/` — deliberately NOT shipped; that drop-in dir is
  reserved for the admin (R34: the old shipped override.conf clobbered
  host tuning on every upgrade)
- `var/lib/llama-cpp/{models,cache}/`
- `DEBIAN/{control,preinst,postinst,prerm,postrm}` — `preinst`/`postinst`
  create a `llama` system user (idempotent) and **enable** the service
  (start is manual). OpenBLAS/libstdc++/libgomp are `Depends`, never
  bundled; `--stage` runs a runtime-dep gate (ldd vs this
  `Depends:`/`Recommends:`) so the list cannot silently rot.

Note: `DEBIAN/control` is a template (dpkg control files tolerate no
comments — notes live here). Well-formedness gate is `dpkg-deb -I/-c`
(not lintian). Runtime evidence for the installed package:
`REASONING.md` R13/R25.
