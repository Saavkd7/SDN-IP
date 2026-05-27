"""
cs_justification.py
====================
Scientific justification for the static C²[S] values assigned to each SDN
switch class, and the C²[T] arrival model used in the G/G/1 delay formula.

References
----------
[DUR]  Dürr & Köhler (2014). Comparing the Forwarding Latency of OpenFlow
       Hardware and Software Switches. TR-2014-04, Univ. Stuttgart.
       Papers/NECCoeeficientVariation.pdf
[PER]  Perez et al. (2018). Fronthaul Network Modeling for 5G URLLC.
       J. Opt. Commun. Netw., Vol. 10, No. 6, pp. 573–581.
[QNA]  Whitt, W. (1983). The Queueing Network Analyzer.
       Bell Sys. Tech. J., Vol. 62, No. 9, pp. 2779–2815.
[KIN]  Kingman, J. F. C. (1962). On queues in heavy traffic.
       J. Royal Stat. Soc. B, Vol. 24, No. 2, pp. 383–392.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
PART I — THE DELAY MODEL  (two formulas compared)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Both formulas model the G/G/1 queue with arrival rate λ, service rate μ,
utilisation ρ = λ/μ, and the coefficients C²[T] (arrival) and C²[S] (service).

─────────────────────────────────────────────────────────────────────────
I.A  Allen-Cunneen (MCS1.py baseline) — MEAN delay
─────────────────────────────────────────────────────────────────────────

    E[W_q] = ρ/(1-ρ)  ×  (C²[T] + C²[S])/2  ×  E[S]          ... (AC)

  where  E[S] = 1/μ  and  C²[T] was approximated in MCS1.py as:

    C²[T] ≈ σ / λ_total      ← heuristic (NOT dimensionless)

  The σ parameter is a burst multiplier [unitless, e.g. 0–700] applied to
  the traffic matrix; dividing by λ [pps] yields units of [s · burst/pkt],
  NOT a true coefficient of variation.  The formula "worked" empirically
  but has no rigorous queueing-theory support.

─────────────────────────────────────────────────────────────────────────
I.B  Perez Eq. (7) / Kingman (MCS.py current) — PERCENTILE delay
─────────────────────────────────────────────────────────────────────────

    W_q^(p) = E[S]  ×  1/(1-ρ)  ×  (C²[T] + C²[S])/2  ×  ln(ρ/(1-p))
                                                                  ... (P7)

  Differences vs. (AC):
    Factor  ρ/(1-ρ)  →  1/(1-ρ) × ln(ρ/(1-p))

  At ρ=0.5, p=0.99:
    Allen-Cunneen:  ρ/(1-ρ) = 1.0
    Perez:          1/0.5 × ln(50) = 2 × 3.912 = 7.82

  Interpretation: the 99th-percentile queueing wait is ~7.8× larger than
  the mean at ρ=0.5 for URLLC-relevant tail probabilities.  Using the
  mean delay for URLLC dimensioning UNDERESTIMATES the required buffer by
  an order of magnitude.

  C²[T] in MCS.py is computed via QNA (Whitt 1983, Eq. 33):

    C²[T]_agg = w·Σ_i (λ_i/Λ)·C²[T]_i  +  (1-w)           ... (QNA)

    w = [1 + 4(1-ρ)²(ν-1)]⁻¹             (Eq. 29)
    ν = [Σ_i (λ_i/Λ)²]⁻¹                  (Eq. 30)

  This replaces the σ/λ heuristic with a proper superposition formula
  that accounts for the number and relative rates of the aggregated flows.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
PART II — C²[S] per DEVICE CLASS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

The G/G/1 queue characterises the service-time distribution via C²[S]:
  C²[S] = 0        : deterministic (D) server — zero jitter
  C²[S] = 1        : exponential (M) server — memoryless
  C²[S] > 1        : hyperexponential — heavy-tailed service (software under stress)

─────────────────────────────────────────────────────────────────────────
II.A  NEC PF5240  →  C²[S] = 0.002  (MEASURED, [DUR] Table 5)
─────────────────────────────────────────────────────────────────────────
Dürr & Köhler (2014) measured NEC PF5240 forwarding latency directly.
Their Table 5 (varying flow table size, 72-byte frames):
  mean ∆t_proc  =  3784.8 ns   (constant across 200–45,000 entries)
  σ    ∆t_proc  ≈    161   ns   (constant — independent of table size)

Since transmission and propagation delays are fixed for a given frame
size and cable length, Var[RTT] = Var[∆t_proc], so SD[∆t_proc] = SD[RTT].

  C²[S]_NEC = (161.1 / 3784.8)²  =  (0.04256)²  =  0.00181  ≈  0.002

Crucially, the standard deviation does NOT change with flow-table size.
This confirms that the ASIC processes packets through the same fixed
pipeline stages regardless of table occupancy — it is essentially a
deterministic server.

─────────────────────────────────────────────────────────────────────────
II.B  HP3800  →  C²[S] = 0.05  (conservative estimate for ASIC)
─────────────────────────────────────────────────────────────────────────
No direct measurement is available for the HP 3800-48G-2SFP+.
We bound C²[S] from the two extreme data points in [DUR]:

  NEC PF5240 (ASIC, 131 Mpps):   C²[S] = 0.002   (measured)
  Open vSwitch (software, i7):    C²[S] = 0.120   (measured, light load)

The HP3800 is a dedicated ASIC switch (hardware pipeline, not software);
its service-time variance should be much closer to the NEC than to OvS.
We assign  C²[S]_HP = 0.05  as a conservative upper bound for the ASIC
tier that lies well below software behavior while remaining non-zero.

─────────────────────────────────────────────────────────────────────────
II.C  ZodiacFX  →  C²[S] = 1.2  (conservative bound, software under stress)
─────────────────────────────────────────────────────────────────────────
ZodiacFX is an ARM Cortex-M7 @ 120 MHz running OpenFlow firmware —
a software switch on an embedded processor.

Why C²[S] > 1 (hyperexponential)?
  - C²[S] = 1 is the exponential distribution (maximum-entropy service).
  - C²[S] > 1 occurs when the service time has a HEAVIER TAIL than
    exponential, i.e., occasional very-long processing events dominate.
  - For a hero node at ρ ≈ 0.5–0.8 (baseline + rescued traffic), the
    ARM CPU of the ZodiacFX experiences:
      (a) Flow-table cache misses as entries grow;
      (b) Interrupt coalescing jitter when rescue traffic bursts arrive;
      (c) PacketIn exceptions (software fallback) that are 10–100× more
          expensive than a normal forwarding decision.
  - These events create a heavy tail in the service-time distribution,
    pushing C²[S] above 1.

Why not use the Dürr/Emmerich light-load values (0.12–0.27)?
  - [DUR] measures ONE packet every 500 ms (ρ ≈ 0) on modern server CPUs.
  - ZodiacFX at ρ=0.5–0.8 is a qualitatively different regime.
  - The Emmerich pNIC values (0.08–0.45) come from DPDK/NAPI batching on
    GHz-class NICs — not applicable to a bare-metal 120 MHz ARM.

  C²[S]_ZodiacFX = 1.2  is the established baseline from MCS1.py and
  represents a slight hyperexponential: the switch usually processes
  packets in ~10 µs but occasionally (PacketIn, cache miss) takes much
  longer, pulling the mean up and giving CV² slightly above 1.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
PART III — DEVICE SUMMARY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  Device        MU [Mpps]   C²[S]   Source / Justification
  ----------    ---------   -----   -------------------------------------------
  ZodiacFX      0.1         1.2     Conservative bound, stressed software switch
  HP3800        65.2        0.05    Conservative ASIC estimate (no direct meas.)
  NEC_PF5240    131.0       0.002   Dürr & Köhler (2014), Table 5 — measured
"""

import math


def print_cs2_derivation():
    """Print the full C²[S] derivation from Dürr measurements."""

    # --- NEC PF5240 — measured from Dürr Table 5 ---
    mean_nec = 3784.8   # ns
    std_nec  = 161.1    # ns
    cs2_nec  = (std_nec / mean_nec) ** 2

    # --- OvS light load — Dürr Table 6, 200 entries, 72 bytes ---
    mean_ovs = 123030.3  # ns
    std_ovs  = 42644.22  # ns
    cs2_ovs  = (std_ovs / mean_ovs) ** 2

    # --- OvS extreme load — Dürr Table 6, 100,000 entries ---
    mean_ovs_heavy = 134517.5  # ns
    std_ovs_heavy  = 659207.8  # ns
    cs2_ovs_heavy  = (std_ovs_heavy / mean_ovs_heavy) ** 2

    print("=" * 68)
    print("  C²[S] DERIVATION — Dürr & Köhler (2014) + Model Choices")
    print("=" * 68)
    print(f"\n  NEC PF5240 (MEASURED, Dürr Table 5):")
    print(f"    mean ∆t_proc  = {mean_nec:.1f} ns")
    print(f"    σ   ∆t_proc   = {std_nec:.1f} ns")
    print(f"    C²[S] = ({std_nec:.1f}/{mean_nec:.1f})² = {cs2_nec:.5f}  → assigned: 0.002")

    print(f"\n  Open vSwitch, light load (Dürr Table 6, 200 entries):")
    print(f"    mean ∆t_proc  = {mean_ovs:.1f} ns")
    print(f"    σ   ∆t_proc   = {std_ovs:.1f} ns")
    print(f"    C²[S] = {cs2_ovs:.4f}")

    print(f"\n  Open vSwitch, extreme load (Dürr Table 6, 100,000 entries):")
    print(f"    mean ∆t_proc  = {mean_ovs_heavy:.1f} ns")
    print(f"    σ   ∆t_proc   = {std_ovs_heavy:.1f} ns")
    print(f"    C²[S] = {cs2_ovs_heavy:.2f}  (colapso del scheduler)")

    print(f"\n  HP3800 (no direct measurement):")
    print(f"    Conservative ASIC estimate: C²[S] = 0.05")
    print(f"    Rationale: dedicated ASIC, much closer to NEC (0.002) than OvS (0.12)")

    print(f"\n  ZodiacFX (software ARM, stressed hero node):")
    print(f"    C²[S] = 1.2  (hyperexponential bound)")
    print(f"    Rationale: CPU-based OpenFlow at ρ=0.5–0.8 has heavy tail from")
    print(f"    PacketIn exceptions + cache misses — NOT the light-load OvS regime")
    print()
    print("  Final values:")
    print(f"    ZodiacFX   C²[S] = 1.2   (software, stressed, conservative)")
    print(f"    HP3800     C²[S] = 0.05  (ASIC, conservative estimate)")
    print(f"    NEC_PF5240 C²[S] = 0.002 (ASIC, measured — Dürr 2014)")
    print("=" * 68)


def compare_formulas():
    """
    Numerically compare Allen-Cunneen (MCS1.py) vs Perez Eq.7 (MCS.py)
    for the same operating point, showing why percentile matters for URLLC.
    """
    rho = 0.5
    mu  = 100_000.0   # ZodiacFX [pps]
    ca2 = 1.0         # QNA result (two equal Poisson flows → nu=2, w depends on rho)
    cs2 = 1.2         # ZodiacFX static value
    p   = 0.99        # URLLC percentile

    es = 1.0 / mu   # seconds

    # Allen-Cunneen MEAN delay
    wq_mean = (rho / (1.0 - rho)) * ((ca2 + cs2) / 2.0) * es

    # Perez Eq.(7) PERCENTILE delay
    log_factor = math.log(rho / (1.0 - p))
    wq_perc    = es * (1.0 / (1.0 - rho)) * ((ca2 + cs2) / 2.0) * log_factor

    print("\n" + "=" * 68)
    print("  FORMULA COMPARISON: Allen-Cunneen (MCS1) vs Perez Eq.7 (MCS)")
    print("=" * 68)
    print(f"  ρ={rho}, μ={mu:.0f} pps (ZodiacFX), C²[T]={ca2}, C²[S]={cs2}, p={p}")
    print(f"\n  Allen-Cunneen MEAN:       W_q^mean = {wq_mean*1000:.4f} ms")
    print(f"  Perez Eq.7 PERCENTILE:    W_q^0.99 = {wq_perc*1000:.4f} ms")
    ratio = wq_perc / wq_mean
    print(f"\n  Ratio (p99 / mean)  = {ratio:.2f}×")
    print(f"  Using mean delay for URLLC UNDERESTIMATES by {ratio:.1f}× at ρ={rho}.")
    print("=" * 68)


if __name__ == "__main__":
    print_cs2_derivation()
    compare_formulas()
