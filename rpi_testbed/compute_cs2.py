#!/usr/bin/env python3
"""
compute_cs2.py
==============

Caracterización empírica de C²[S] de un switch OVS / Raspberry Pi
usando EXCLUSIVAMENTE el marco QNA de Whitt (1983).

Distinción fundamental
----------------------
Perez et al. (2018) toma el C²[S] del dispositivo (que aquí medimos)
y lo usa como ENTRADA al análisis de red completa para encontrar el
presupuesto SLA de los nodos héroe. Ese es el nivel de red.

Este script opera en el nivel de DISPOSITIVO AISLADO: un único servidor
G/G/1 (el switch OVS en RPi-2). Aplicamos QNA hacia atrás: dado lo que
medimos del dispositivo (RTT por paquete), extraemos C²[S].

Modelo G/G/1 (Whitt 1983, Ec. 5 — Allen-Cunneen)
-------------------------------------------------
Para un servidor G/G/1 en estado estacionario, el tiempo medio de
espera en cola es:

    E[W_q] ≈ (C²[A] + C²[S]) / 2  ·  E[S] · ρ/(1-ρ)       (Whitt Ec. 5)

Despejando C²[S]:

    C²[S] = 2·E[W_q]·(1-ρ) / (E[S]·ρ)  −  C²[A]            (*)

Donde:
    E[S]   = tiempo medio de servicio del switch = 1/μ  [s]
    ρ      = λ·E[S]  =  utilización,  0 < ρ < 1
    E[W_q] = tiempo medio de espera en cola (sojourn − E[S])
    C²[A]  = coef. cuadrático de variación del proceso de llegada
             = 0  si el generador envía determinísticamente (--mode det)
             = 1  si el generador envía con distribución Poisson (--mode poi)

Proceso de salida (Whitt 1983, Ec. 4)
--------------------------------------
Útil para validar: el C²[D] del proceso de salida del switch debería
poder estimarse y compararse con lo medido en RPi-1:

    C²[D] ≈ (1 − ρ²)·C²[A]  +  ρ²·C²[S]                    (Whitt Ec. 4)

Medición directa de C²[S] (sin necesidad de Whitt Ec. 5)
---------------------------------------------------------
La definición es:

    C²[S] = Var(S) / (E[S])²

A muy baja carga (ρ → 0), el tiempo de sojourn T ≈ S (sin cola), así
que se puede medir C²[S] directamente desde los RTT a carga baja.

Qué NO se usa aquí
------------------
No se usa la cota exponencial de Perez (2018) Ec. 7:

    W_q^(p) = max{0, E[S]·1/(1-ρ)·(C²[A]+C²[S])/2·ln(ρ/(1-p))}

Esa ecuación es para el análisis de percentiles a nivel de RED, donde
el SLA de extremo a extremo se distribuye entre nodos héroe. Aquí sólo
nos interesa caracterizar el dispositivo.

Ejecución:
    python3 compute_cs2.py --results-dir results/ --pkt-size 256 --ca2 1.0
"""

import os
import re
import math
import argparse
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args():
    p = argparse.ArgumentParser(
        description="Caracterización C²[S] de OVS/RPi — Whitt (1983) QNA")
    p.add_argument("--results-dir", default="results")
    p.add_argument("--pkt-size",    type=int,   default=256,
                   help="Tamaño de paquete [bytes]")
    p.add_argument("--ca2",         type=float, default=1.0,
                   help="C²[A] del generador: 0=determinístico, 1=Poisson")
    p.add_argument("--baseline-us", type=float, default=None,
                   help="RTT base sin carga [µs]. Auto si existe baseline_rtt_ms.txt")
    return p.parse_args()


# ---------------------------------------------------------------------------
# Carga de baseline
# ---------------------------------------------------------------------------

def load_baseline_us(results_dir: str, arg_us: float) -> float:
    """
    RTT mínimo sin carga [µs].
    Corresponde a 2·d donde d = propagation delay del enlace RPi1-RPi2.
    Se usa para estimar E[S] = (RTT_at_low_load − 2·d) / 2.
    """
    if arg_us is not None:
        return arg_us

    bfile = os.path.join(results_dir, "baseline_rtt_ms.txt")
    if os.path.exists(bfile):
        vals = []
        with open(bfile) as f:
            for line in f:
                try:
                    vals.append(float(line.strip()))
                except ValueError:
                    pass
        if vals:
            # Percentil 5 para capturar el RTT "limpio" sin jitter de OS
            baseline_us = float(np.percentile(vals, 5)) * 1e3   # ms → µs
            print(f"Baseline RTT (P5, {len(vals)} muestras): {baseline_us:.2f} µs")
            return baseline_us

    print("AVISO: sin baseline file; usando 200 µs (RTT típico RPi-RPi ethernet directo).")
    return 200.0


# ---------------------------------------------------------------------------
# Estimación de E[S] — del nivel de carga más bajo disponible
# ---------------------------------------------------------------------------

def estimate_es_us(csv_files: list, results_dir: str,
                   baseline_us: float) -> float:
    """
    E[S] estimado a partir del nivel de carga más bajo.
    A carga baja (ρ → 0): sojourn ≈ S, por tanto:

        E[S] ≈ (RTT_mean_low_load − baseline) / 2

    El ÷2 porque el paquete atraviesa el OVS UNA vez en cada
    dirección del loopback.
    """
    if not csv_files:
        return 50.0  # fallback: 50 µs

    # Ordenar por nombre; el primero debería ser la tasa más baja
    first = os.path.join(results_dir, csv_files[0])
    df = pd.read_csv(first)
    valid = df["rtt_us"].dropna().values
    if len(valid) == 0:
        return 50.0

    rtt_low_mean = float(np.mean(valid))
    es_us = max((rtt_low_mean - baseline_us) / 2.0, 1.0)
    print(f"E[S] estimado (nivel más bajo): {es_us:.3f} µs  →  μ = {1/es_us*1e6:.0f} pkt/s")
    return es_us


# ---------------------------------------------------------------------------
# C²[S] directo — definición de Whitt, sin Allen-Cunneen
# válido a carga baja (ρ → 0, W_q ≈ 0)
# ---------------------------------------------------------------------------

def cs2_direct_definition(rtt_us: np.ndarray, baseline_us: float) -> float:
    """
    Whitt (1983): C²[S] = Var(S) / (E[S])²

    A ρ → 0 el sojourn T ≈ S, y cada RTT/2 ≈ S_i.
    Usamos el 10% de los RTTs más bajos para aproximar el régimen sin cola.
    """
    valid = rtt_us[~np.isnan(rtt_us)]
    if len(valid) < 10:
        return float('nan')

    # Tiempos de sojourn individuales: T_i = (RTT_i − baseline) / 2
    sojourn = (valid - baseline_us) / 2.0
    sojourn = sojourn[sojourn > 0]
    if len(sojourn) < 5:
        return float('nan')

    es = float(np.mean(sojourn))
    var_s = float(np.var(sojourn, ddof=1))
    return var_s / (es ** 2) if es > 0 else float('nan')


# ---------------------------------------------------------------------------
# Allen-Cunneen invertido — Whitt (1983) Ec. 5
# ---------------------------------------------------------------------------

def cs2_from_whitt_eq5(rtt_us: np.ndarray,
                       baseline_us: float,
                       es_us: float,
                       rate_pps: float,
                       ca2: float) -> dict:
    """
    Aplica la inversa de Whitt (1983) Ec. 5 (Allen-Cunneen G/G/1):

        E[W_q] ≈ (C²[A] + C²[S]) / 2 · E[S] · ρ/(1-ρ)      (Ec. 5)

    Despejando C²[S]:

        C²[S] = 2·E[W_q]·(1-ρ) / (E[S]·ρ)  −  C²[A]         (*)

    Parámetros
    ----------
    rtt_us      : array de RTT por paquete [µs]
    baseline_us : 2·d (propagation round-trip) [µs]
    es_us       : E[S] del dispositivo [µs]  (medido a baja carga)
    rate_pps    : tasa de llegada λ [pkt/s]
    ca2         : C²[A] del generador (0 = determinístico, 1 = Poisson)

    Retorna dict con todas las métricas del punto de operación.
    """
    valid = rtt_us[~np.isnan(rtt_us)]
    n = len(valid)
    if n < 10:
        return None

    # --- Tiempo medio de sojourn E[T] = E[W_q] + E[S] ---
    sojourn_us = (valid - baseline_us) / 2.0
    sojourn_us = np.clip(sojourn_us, 0, None)

    et_us   = float(np.mean(sojourn_us))
    std_t   = float(np.std(sojourn_us, ddof=1))

    # --- E[W_q]: tiempo en cola = sojourn − E[S] ---
    ewq_us  = max(et_us - es_us, 0.0)

    # --- Utilización ρ = λ·E[S] ---
    es_s = es_us * 1e-6
    rho  = rate_pps * es_s
    rho  = min(rho, 0.999)   # guardia numérica

    # --- C²[S] por Whitt Ec. 5 invertida ---
    if rho > 1e-6 and ewq_us > 0:
        cs2_w5 = (2.0 * (ewq_us * 1e-6) * (1.0 - rho)
                  / (es_s * rho)) - ca2
    else:
        cs2_w5 = float('nan')

    # --- C²[S] directo (definición, válido a toda carga como estimador) ---
    cs2_def = cs2_direct_definition(valid, baseline_us)

    # --- Proceso de salida Whitt Ec. 4 ---
    # C²[D] ≈ (1 − ρ²)·C²[A]  +  ρ²·C²[S]
    cs2_for_cd = cs2_w5 if (cs2_w5 == cs2_w5) else cs2_def  # elegir el válido
    if cs2_for_cd == cs2_for_cd:
        cd2 = (1.0 - rho**2) * ca2 + rho**2 * cs2_for_cd
    else:
        cd2 = float('nan')

    # --- Jitter = std(T_i − T_{i-1}) por definición de variación de delay ---
    if len(sojourn_us) > 1:
        jitter_us = float(np.std(np.diff(sojourn_us), ddof=1))
    else:
        jitter_us = float('nan')

    # --- Throughput ---
    throughput_pps = n / ((valid[-1] - valid[0]) / 1e6) if len(valid) > 1 else rate_pps

    return {
        "rate_pps":        rate_pps,
        "n_valid":         n,
        "rho":             rho,
        "es_us":           es_us,
        "et_us":           et_us,
        "std_t_us":        std_t,
        "ewq_us":          ewq_us,
        "cs2_whitt_eq5":   cs2_w5,    # Whitt Ec. 5 invertida — requiere W_q > 0
        "cs2_definition":  cs2_def,   # Var(S)/E[S]²  — funciona a toda carga
        "cd2_whitt_eq4":   cd2,       # Proceso de salida Whitt Ec. 4
        "jitter_us":       jitter_us,
        "throughput_pps":  throughput_pps,
        "throughput_mbps": rate_pps * 8 * 256 / 1e6,  # ajustar pkt_size si cambia
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run(args):
    results_dir = args.results_dir
    baseline_us = load_baseline_us(results_dir, args.baseline_us)

    csv_files = sorted([
        f for f in os.listdir(results_dir)
        if f.startswith("rtt_") and f.endswith(".csv")
    ])
    if not csv_files:
        print(f"ERROR: no se encontraron rtt_*.csv en {results_dir}")
        return

    # E[S] del dispositivo (medido a baja carga)
    es_us = estimate_es_us(csv_files, results_dir, baseline_us)

    rows = []
    for fname in csv_files:
        m = re.search(r"rate(\d+)", fname)
        rate_pps = float(m.group(1)) if m else 0.0

        df      = pd.read_csv(os.path.join(results_dir, fname))
        rtt_us  = df["rtt_us"].values.astype(float)

        result  = cs2_from_whitt_eq5(rtt_us, baseline_us, es_us,
                                     rate_pps, args.ca2)
        if result is None:
            print(f"  OMITIDO {fname}: datos insuficientes")
            continue

        result["throughput_mbps"] = rate_pps * args.pkt_size * 8 / 1e6
        rows.append(result)

        print(f"  {fname}:  ρ={result['rho']:.3f}  "
              f"C²[S]_def={result['cs2_definition']:.4f}  "
              f"C²[S]_Ec5={result['cs2_whitt_eq5']:.4f}  "
              f"C²[D]_Ec4={result['cd2_whitt_eq4']:.4f}  "
              f"jitter={result['jitter_us']:.2f}µs")

    if not rows:
        print("Sin datos para analizar.")
        return

    summary = pd.DataFrame(rows)
    out_csv = os.path.join(results_dir, "cs2_whitt_summary.csv")
    summary.to_csv(out_csv, index=False, float_format="%.6f")

    _print_summary(summary, baseline_us, es_us, args.ca2)
    _plot(summary, results_dir)


def _print_summary(df: pd.DataFrame, baseline_us: float,
                   es_us: float, ca2: float):
    print("\n" + "=" * 70)
    print("  CARACTERIZACIÓN C²[S] — DISPOSITIVO OVS/RPi  [Whitt 1983 QNA]")
    print("=" * 70)
    print(f"  Baseline (2·d):      {baseline_us:.2f} µs")
    print(f"  E[S] dispositivo:    {es_us:.3f} µs   →  μ = {1/es_us*1e6:.0f} pkt/s")
    print(f"  C²[A] generador:     {ca2:.1f}  "
          f"({'Poisson' if ca2==1.0 else 'Determinístico' if ca2==0.0 else 'Mixto'})")

    print(f"\n  {'λ [pps]':>9} {'ρ':>6} {'C²[S] def':>11} "
          f"{'C²[S] Ec.5':>12} {'C²[D] Ec.4':>12} "
          f"{'jitter µs':>11} {'Mbps':>8}")
    print("  " + "-" * 73)
    for _, r in df.iterrows():
        print(f"  {r.rate_pps:>9.0f} {r.rho:>6.3f} "
              f"{r.cs2_definition:>11.4f} {r.cs2_whitt_eq5:>12.4f} "
              f"{r.cd2_whitt_eq4:>12.4f} {r.jitter_us:>11.2f} "
              f"{r.throughput_mbps:>8.2f}")

    # C²[S] representativo: mediana en rango de carga media
    mid = df[(df["rho"] > 0.1) & (df["rho"] < 0.7)]
    if len(mid) == 0:
        mid = df
    cs2_rep = float(mid["cs2_definition"].median())
    jitter_rep = float(df["jitter_us"].median())
    max_tp = float(df["throughput_mbps"].max())

    print(f"\n  C²[S] representativo del dispositivo: {cs2_rep:.4f}")
    print(f"  Jitter representativo:                {jitter_rep:.2f} µs")
    print(f"  Throughput máximo observado:          {max_tp:.2f} Mbps")
    print()
    print("  Este C²[S] es el 'cs2_real' que entra en is_hardware_viable()")
    print("  de service_coefficient.py — allí Perez lo usa a nivel de red.")


def _plot(df: pd.DataFrame, results_dir: str):
    fig, axes = plt.subplots(1, 3, figsize=(15, 5))
    fig.suptitle(
        "Caracterización G/G/1 OVS — Whitt (1983) QNA\n"
        "Ec. 5: E[W_q]=(C²[A]+C²[S])/2·E[S]·ρ/(1-ρ)   "
        "Ec. 4: C²[D]=(1-ρ²)·C²[A]+ρ²·C²[S]",
        fontsize=10)

    rho = df["rho"].values

    # --- Panel 1: C²[S] vs ρ ---
    ax = axes[0]
    ax.plot(rho, df["cs2_definition"],  "o-",  color="steelblue",
            label="C²[S] definición directa\nVar(S)/E[S]²")
    mask = df["cs2_whitt_eq5"].notna() & (df["cs2_whitt_eq5"] > -10)
    ax.plot(rho[mask], df["cs2_whitt_eq5"].values[mask], "s--", color="darkorange",
            label="C²[S] Whitt Ec.5 invertida\n(válido ρ>0.05)")
    ax.plot(rho, df["cd2_whitt_eq4"],   "^:",  color="purple",
            label="C²[D] proceso de salida\nWhitt Ec.4")
    ax.axhline(0, color="red", linewidth=0.7, linestyle=":")
    ax.set_xlabel("Utilización ρ")
    ax.set_ylabel("Coef. Cuadrático de Variación")
    ax.set_title("C²[S] del dispositivo OVS")
    ax.legend(fontsize=7)
    ax.grid(True, alpha=0.3)

    # --- Panel 2: Jitter vs ρ ---
    ax = axes[1]
    ax.plot(rho, df["jitter_us"], "o-", color="tomato")
    ax.set_xlabel("Utilización ρ")
    ax.set_ylabel("Jitter = std(ΔT) [µs]")
    ax.set_title("Jitter del dispositivo vs carga")
    ax.grid(True, alpha=0.3)

    # --- Panel 3: Throughput vs ρ ---
    ax = axes[2]
    ax.plot(rho, df["throughput_mbps"], "o-", color="seagreen")
    ax.set_xlabel("Utilización ρ")
    ax.set_ylabel("Throughput [Mbps]")
    ax.set_title("Throughput vs carga")
    ax.grid(True, alpha=0.3)

    plt.tight_layout()
    out_fig = os.path.join(results_dir, "cs2_whitt_analysis.png")
    plt.savefig(out_fig, dpi=150)
    print(f"\n  Gráfica guardada: {out_fig}")


if __name__ == "__main__":
    run(parse_args())
