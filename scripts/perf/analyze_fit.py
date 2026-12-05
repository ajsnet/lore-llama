#!/usr/bin/env python3
"""Analyze the re-cut perf matrix TSV into a fit/speed map + preset candidates.

A "viable on-GPU" candidate = status==ok, ALL layers offloaded (layers_gpu
numerator==denominator, i.e. no CPU spill), and BOTH GPUs' measured peak < VRAM.
Prints the full fit/speed table (hot-GPU peak + headroom) and, per model family
and ctx tier, the best-accuracy quant that fully fits (with every KV type that
fits for that quant, headroom-flagged).
"""
import sys, csv

# Column order (header in the TSV is space-joined, data rows are tab-joined).
FIELDS = ["label", "phase", "model", "quant", "ngl", "ctx", "ctk", "ctv",
          "fill", "gen", "layers_gpu", "pp_tok", "pp_tps", "tg_tok", "tg_tps",
          "kv_info", "cud0_model", "cud0_kv", "cud0_compute", "cud1_model",
          "cud1_kv", "cud1_compute", "host_mib", "peak_gpu0_mib", "peak_gpu1_mib",
          "min_host_avail_mib", "status", "log"]

VRAM = 16384          # MiB per P100
SAFE = 1500           # MiB headroom still called "safe" (below = "edge")

def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None

def main(path):
    with open(path) as fh:
        fh.readline()  # skip the (space-joined) header line
        rows = [dict(zip(FIELDS, line.rstrip("\n").split("\t")))
                for line in fh if line.strip()]

    print("=" * 108)
    print("FIT/SPEED TABLE  (hot GPU = higher measured peak; headroom = VRAM - hot)")
    print("=" * 108)
    print(f"{'model':>10} {'quant':>8} {'ctx':>7} {'KV':>5} {'tg':>6} "
          f"{'pp':>7} {'hotMiB':>7} {'head':>6} {'fit?':>5}  note")
    print("-" * 108)

    viable = {}   # (family, quant, ctx) -> [(kv, tg, pp, peak, head)]
    for r in rows:
        quant, ctx = r["quant"], r["ctx"]
        kv = r["ctk"]; status = r["status"]
        tg = f(r["tg_tps"]); pp = f(r["pp_tps"])
        p0, p1 = f(r["peak_gpu0_mib"]), f(r["peak_gpu1_mib"])
        lnum, lden = [int(x) for x in r["layers_gpu"].split("/")]
        full_off = lnum == lden and lnum > 0
        peak = max(p0 or 0, p1 or 0)
        head = VRAM - peak
        if status != "ok":
            note, ok = "ERR", False
        elif not full_off:
            note, ok = "CPU-SPILL", False
        elif peak >= VRAM:
            note, ok = "OVERFLOW", False
        elif head < SAFE:
            note, ok = "edge", True
        else:
            note, ok = "ok", True
        print(f"{r['model']:>10} {quant:>8} {ctx:>7} {kv:>5} "
              f"{(f'{tg:.2f}' if tg else '--'):>6} "
              f"{(f'{pp:.0f}' if pp else '--'):>7} "
              f"{int(peak):>7} {int(head):>6} {('Y' if ok else '-'):>5}  {note}")
        if ok:
            family = r["model"].split("-")[0]
            viable.setdefault((family, quant, str(ctx)),
                              []).append((kv, tg or 0, pp or 0, peak, head))

    print("\n" + "=" * 108)
    print("RECOMMENDED PRESET CANDIDATES  (best-accuracy quant that fully fits)")
    print("=" * 108)
    acc_rank = ["Q4_K_XL", "Q5_K_XL", "Q6_K_XL", "Q8_0"]  # low->high accuracy
    for fam in sorted({f_ for (f_, q, c) in viable}):
        for ctx in sorted({int(c) for (f_, q, c) in viable if f_ == fam}, key=int):
            best = None
            for q in acc_rank:
                if (fam, q, str(ctx)) in viable:
                    best = q
            print(f"\n--- {fam}  ctx = {ctx} ---")
            if best is None:
                print("  (none fits fully on-GPU)")
                continue
            print(f"  BEST QUANT FITTING: {best}")
            for (kv, tg, pp, peak, head) in sorted(viable[(fam, best, str(ctx))],
                                                   key=lambda t: -t[4]):
                flag = "EDGE" if head < SAFE else "safe"
                print(f"    KV={kv:<5} tg={tg:5.2f} pp={pp:6.0f} "
                      f"hot={int(peak):>6} head={int(head):>5}  {flag}")

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1
         else "scripts/perf/data/summary-2026-08-30-final.tsv")
