#!/usr/bin/env python3
"""
fit_cs2_formula.py
==================

Ajuste de fórmula empírica C²[S] = f(ρ) a partir de datos experimentales.

FUNDAMENTO FÍSICO — Por qué el CPU introduce jitter (C²[S] > 0)
-----------------------------------------------------------------
En un switch software (OVS sobre RPi), el tiempo de servicio S de un paquete
tiene cuatro componentes estocásticos ligados al CPU:

    S = S_base + S_irq(ρ) + S_sched(ρ) + S_cache(ρ)

    S_base  : procesamiento determinístico OVS (lookup, forwarding table)
              Constante. No contribuye a Var(S).

    S_irq(ρ): coalescing de interrupciones (NAPI).
              A bajo ρ: una IRQ por paquete → latencia baja y predecible.
              A ρ medio: NAPI activa polling → batching → jitter de lote.
              Var(S_irq) crece con ρ.

    S_sched(ρ): preempción por el scheduler del kernel.
                A bajo ρ: el proceso OVS rara vez es desalojado.
                A alto ρ: contención de CPU → preemptions frecuentes → picos.
                Var(S_sched) ∝ exp(ρ) cerca de saturación.

    S_cache(ρ): cache misses (L1/L2/L3).
                A bajo ρ: tablas OVS en caché caliente.
                A alto ρ: thrashing → latencias variables de memoria.
                Var(S_cache) crece superlinealmente con ρ.

Resultado: Var(S) = ΣVar(componentes) crece con ρ.
Por tanto: C²[S] = Var(S)/E[S]² es una función CRECIENTE de ρ.

MODELO EMPÍRICO (3 candidatos)
-------------------------------
Se ajustan tres formas paramétricas y se selecciona por AIC:

    M1 (exponencial):   C²[S] = α · exp(β·ρ) + γ
    M2 (potencia):      C²[S] = α · ρ^β + γ
    M3 (log-lineal):    log(C²[S]) = α·ρ + β   [como Emmerich 2018]

El mejor modelo se reporta como fórmula empírica del dispositivo.

USO
---
    python3 fit_cs2_formula.py --csv results/cs2_whitt_summary.csv

SALIDA
------
    - Tabla comparativa de modelos (AIC, R², parámetros)
    - Gráfica publication-ready (PNG 300 dpi)
    - Fórmula empírica lista para el paper
"""

import argparse
import warnings
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.optimize import curve_fit
from scipy.stats import pearsonr

warnings.filterwarnings("ignore")


# ---------------------------------------------------------------------------
# Modelos paramétricos
# ---------------------------------------------------------------------------

def m1_exponential(rho, alpha, beta, gamma):
    """C²[S] = α·exp(β·ρ) + γ  — captura explosión exponencial cerca de ρ=1"""
    return alpha * np.exp(beta * rho) + gamma


def m2_power(rho, alpha, beta, gamma):
    """C²[S] = α·ρ^β + γ  — crecimiento en ley de potencias"""
    return alpha * np.power(np.maximum(rho, 1e-9), beta) + gamma


def m3_loglinear(rho, alpha, beta):
    """log(C²[S]) = α·ρ + β  →  C²[S] = exp(α·ρ + β)"""
    return np.exp(alpha * rho + beta)


MODELS = {
    "M1_exponencial": (m1_exponential, [0.1, 2.0, 0.05],
                       "C²[S] = {α:.4f}·exp({β:.4f}·ρ) + {γ:.4f}"),
    "M2_potencia":    (m2_power,       [0.1, 1.5, 0.05],
                       "C²[S] = {α:.4f}·ρ^{β:.4f} + {γ:.4f}"),
    "M3_loglineal":   (m3_loglinear,   [2.0, -3.0],
                       "C²[S] = exp({α:.4f}·ρ + {β:.4f})"),
}


# ---------------------------------------------------------------------------
# AIC para selección de modelo
# ---------------------------------------------------------------------------

def compute_aic(y_obs, y_pred, n_params):
    n = len(y_obs)
    residuals = y_obs - y_pred
    sse = np.sum(residuals ** 2)
    if sse <= 0:
        return -np.inf
    sigma2 = sse / n
    log_likelihood = -n / 2 * np.log(2 * np.pi * sigma2) - sse / (2 * sigma2)
    aic = 2 * n_params - 2 * log_likelihood
    return aic


def r_squared(y_obs, y_pred):
    ss_res = np.sum((y_obs - y_pred) ** 2)
    ss_tot = np.sum((y_obs - np.mean(y_obs)) ** 2)
    return 1 - ss_res / ss_tot if ss_tot > 0 else 0.0


# ---------------------------------------------------------------------------
# Ajuste y comparación
# ---------------------------------------------------------------------------

def fit_all_models(rho: np.ndarray, cs2: np.ndarray) -> dict:
    results = {}
    for name, (func, p0, fmt) in MODELS.items():
        try:
            n_p = len(p0)
            popt, pcov = curve_fit(func, rho, cs2, p0=p0,
                                   maxfev=10000, bounds=(0, np.inf)
                                   if name != "M3_loglineal" else (-np.inf, np.inf))
            y_pred = func(rho, *popt)
            aic    = compute_aic(cs2, y_pred, n_p)
            r2     = r_squared(cs2, y_pred)
            perr   = np.sqrt(np.diag(pcov))

            param_names = ["α", "β", "γ"][:n_p]
            param_dict  = dict(zip(param_names, popt))
            formula_str = fmt.format(**param_dict)

            results[name] = {
                "popt":       popt,
                "perr":       perr,
                "aic":        aic,
                "r2":         r2,
                "y_pred":     y_pred,
                "formula":    formula_str,
                "func":       func,
                "param_names": param_names,
            }
        except Exception as e:
            print(f"  AVISO: {name} no convergió ({e})")

    return results


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run(args):
    df = pd.read_csv(args.csv)

    # Usar C²[S] de la definición directa (más robusto)
    col_cs2 = "cs2_definition" if "cs2_definition" in df.columns else "cs2_direct"
    if col_cs2 not in df.columns:
        print(f"ERROR: columna {col_cs2} no encontrada en {args.csv}")
        print(f"  Columnas disponibles: {list(df.columns)}")
        return

    # Filtrar filas válidas (C²[S] > 0, ρ en (0,1))
    mask = (df["rho"] > 0.01) & (df["rho"] < 0.98) & (df[col_cs2] > 0) & df[col_cs2].notna()
    data = df[mask].sort_values("rho")

    rho  = data["rho"].values
    cs2  = data[col_cs2].values
    n    = len(rho)

    if n < 4:
        print(f"ERROR: se necesitan al menos 4 puntos válidos (hay {n}).")
        print("  Ejecutar más niveles de carga con run_experiment.sh")
        return

    print(f"Ajustando modelos sobre {n} puntos experimentales...")
    print(f"  ρ ∈ [{rho.min():.3f}, {rho.max():.3f}]")
    print(f"  C²[S] ∈ [{cs2.min():.4f}, {cs2.max():.4f}]")

    results = fit_all_models(rho, cs2)
    if not results:
        print("No se pudo ajustar ningún modelo.")
        return

    # Seleccionar mejor modelo por AIC mínimo
    best_name = min(results, key=lambda k: results[k]["aic"])
    best      = results[best_name]

    # --- Tabla comparativa ---
    print("\n" + "=" * 70)
    print("  COMPARACIÓN DE MODELOS EMPÍRICOS")
    print("=" * 70)
    print(f"  {'Modelo':<20} {'AIC':>10} {'R²':>8}  Fórmula")
    print("  " + "-" * 68)
    for name, res in sorted(results.items(), key=lambda x: x[1]["aic"]):
        marker = " ← MEJOR" if name == best_name else ""
        print(f"  {name:<20} {res['aic']:>10.2f} {res['r2']:>8.4f}  "
              f"{res['formula']}{marker}")

    print(f"\n  FÓRMULA EMPÍRICA SELECCIONADA ({best_name}):")
    print(f"  {best['formula']}")
    print()
    print("  Parámetros con error estándar:")
    for pname, pval, perr in zip(best["param_names"], best["popt"], best["perr"]):
        print(f"    {pname} = {pval:.6f} ± {perr:.6f}")

    # --- Tabla de valores medidos vs predichos ---
    print(f"\n  {'ρ':>7} {'C²[S] medido':>15} {'C²[S] predicho':>16} {'error%':>8}")
    print("  " + "-" * 50)
    for r, c_meas, c_pred in zip(rho, cs2, best["y_pred"]):
        err_pct = 100 * abs(c_meas - c_pred) / c_meas if c_meas > 0 else 0
        print(f"  {r:>7.3f} {c_meas:>15.4f} {c_pred:>16.4f} {err_pct:>7.1f}%")

    # Correlación Pearson
    r_val, p_val = pearsonr(rho, cs2)
    print(f"\n  Correlación Pearson(ρ, C²[S]) = {r_val:.4f}  (p={p_val:.4e})")

    # --- Gráfica publication-ready ---
    _plot(rho, cs2, results, best_name, args.output)

    # --- Snippet Python para el paper ---
    _print_paper_snippet(best_name, best)


def _plot(rho, cs2, results, best_name, outpath):
    fig, axes = plt.subplots(1, 2, figsize=(12, 5))
    fig.suptitle(
        "Caracterización empírica C²[S] — OVS sobre Raspberry Pi\n"
        "Ajuste de modelos paramétricos (método científico)",
        fontsize=11)

    colors = {"M1_exponencial": "steelblue",
              "M2_potencia":    "darkorange",
              "M3_loglineal":   "seagreen"}
    rho_dense = np.linspace(rho.min(), min(rho.max() * 1.1, 0.99), 200)

    # Panel 1: datos + modelos ajustados
    ax = axes[0]
    ax.scatter(rho, cs2, color="black", zorder=5, s=50,
               label="Datos experimentales")
    for name, res in results.items():
        y_fit = res["func"](rho_dense, *res["popt"])
        lw    = 2.5 if name == best_name else 1.0
        ls    = "-" if name == best_name else "--"
        label = f"{name}  R²={res['r2']:.3f}" + (" ★" if name == best_name else "")
        ax.plot(rho_dense, y_fit, color=colors.get(name, "gray"),
                lw=lw, ls=ls, label=label)

    ax.set_xlabel("Utilización ρ = λ·E[S]", fontsize=11)
    ax.set_ylabel("C²[S]  =  Var(S) / E[S]²", fontsize=11)
    ax.set_title("Ajuste empírico C²[S] = f(ρ)")
    ax.legend(fontsize=8)
    ax.grid(True, alpha=0.3)

    # Panel 2: residuos del mejor modelo
    ax = axes[1]
    best = results[best_name]
    residuals = cs2 - best["y_pred"]
    ax.bar(range(len(residuals)), residuals, color="steelblue", alpha=0.7)
    ax.axhline(0, color="red", lw=1)
    ax.set_xlabel("Índice de punto experimental")
    ax.set_ylabel("Residuo (medido − predicho)")
    ax.set_title(f"Residuos — {best_name}\n{best['formula']}")
    ax.grid(True, alpha=0.3)

    plt.tight_layout()
    plt.savefig(outpath, dpi=300, bbox_inches="tight")
    print(f"\n  Gráfica guardada: {outpath}")


def _print_paper_snippet(name, res):
    print("\n" + "=" * 70)
    print("  SNIPPET PYTHON PARA INCLUIR EN EL PAPER (cs2_rpi_model.py)")
    print("=" * 70)
    params = dict(zip(res["param_names"], res["popt"]))
    p = res["popt"]

    if "exp" in res["formula"]:
        print(f"""
import numpy as np

def cs2_rpi_ovs(rho: float) -> float:
    \"\"\"
    C²[S] empírico para OVS sobre Raspberry Pi 4.
    Derivado experimentalmente con PTP IEEE 1588.
    Whitt (1983) QNA — modelo {name}.

    C²[S] = {p[0]:.6f} · exp({p[1]:.6f}·ρ) + {p[2]:.6f}
    \"\"\"
    rho = max(0.0, min(rho, 0.999))
    return {p[0]:.6f} * np.exp({p[1]:.6f} * rho) + {p[2]:.6f}
""")
    elif "^" in res["formula"]:
        print(f"""
import numpy as np

def cs2_rpi_ovs(rho: float) -> float:
    \"\"\"
    C²[S] empírico para OVS sobre Raspberry Pi 4.
    Derivado experimentalmente con PTP IEEE 1588.
    Whitt (1983) QNA — modelo {name}.

    C²[S] = {p[0]:.6f} · ρ^{p[1]:.6f} + {p[2]:.6f}
    \"\"\"
    rho = max(1e-9, min(rho, 0.999))
    return {p[0]:.6f} * (rho ** {p[1]:.6f}) + {p[2]:.6f}
""")
    else:
        print(f"""
import numpy as np

def cs2_rpi_ovs(rho: float) -> float:
    \"\"\"
    C²[S] empírico para OVS sobre Raspberry Pi 4.
    Derivado experimentalmente con PTP IEEE 1588.
    Whitt (1983) QNA — modelo {name}.

    C²[S] = exp({p[0]:.6f}·ρ + {p[1]:.6f})
    \"\"\"
    rho = max(0.0, min(rho, 0.999))
    return np.exp({p[0]:.6f} * rho + {p[1]:.6f})
""")
    print("=" * 70)


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--csv",    default="results/cs2_whitt_summary.csv")
    p.add_argument("--output", default="results/cs2_empirical_fit.png")
    return p.parse_args()


if __name__ == "__main__":
    run(parse_args())
