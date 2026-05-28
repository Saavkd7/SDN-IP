"""
PapersFig.py
============
Generates the four figures used in the conference paper:

  Fig 1 → Fig1_Alpha_Evolution_AllTopos.pdf
           "Load-Adaptive Knee Parameter α* — All Topologies"
           (paper Fig. 1, Section IV-B)

  Fig 2 → Fig2_Pareto_AllTopos.pdf
           "Pareto Frontier at Burst 1× — IMIX Invariance Confirmed"
           (paper Fig. 2, Section IV-D)

  Fig 3 → Fig3_Energy_Savings.pdf
           "Energy Savings at α* vs. Minimum-Delay Placement"
           (paper Fig. 3, Section IV-C)
           NOTE: IMIX-invariant — Watts cancels L̄ via ρ = demand_bps/(degree×PORT_BW).
           Identical result for all three RFC 6985 profiles.

  Fig 4 → Fig4_SLA_AllTopos.pdf
           "Operating Regime Detection via SLA Violation"
           (paper Fig. 4, Section IV-E)

Data source: kevin/<Topo>/Network_Optimization_Results.xlsx
Output:      conference/Figures/

Run from project root:
    python3 PapersFig.py
"""

import os
import warnings
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches

warnings.filterwarnings('ignore')

# ── paths ──────────────────────────────────────────────────────────────────
OUT    = 'conference/Figures'
os.makedirs(OUT, exist_ok=True)

# ── topology configuration ──────────────────────────────────────────────────
TOPOS   = ['Abilene', 'Geant', 'Nobel-Germany']
LABELS  = ['Abilene', 'GÉANT', 'Nobel-Germany']
COLORS  = ['#1f77b4', '#d62728', '#2ca02c']
MARKERS = ['o',       's',       '^'          ]
BURSTS  = [1, 3, 5, 10, 25]

IMIX_STYLES = {
    'control_heavy': ('#1f77b4', 'o', 'Control-heavy (RFC 6985 §5)'),
    'standard_imix': ('#ff7f0e', 's', 'Standard IMIX (RFC 6985 §6)'),
    'bulk_heavy':    ('#2ca02c', '^', 'Bulk-heavy (RFC 6985 §5)'),
}

# ── load data (once) ────────────────────────────────────────────────────────
print("Loading Excel files …")
knee         = {}   # knee[topo]    → DataFrame (standard_imix rows only)
burst_all    = {}   # burst_all[topo][b] → full DataFrame (all 3 IMIX profiles)
burst_std    = {}   # burst_std[topo][b] → standard_imix only

for t in TOPOS:
    xls = f'kevin/{t}/Network_Optimization_Results.xlsx'
    df_k = pd.read_excel(xls, sheet_name='Knee_Point_Evolution')
    knee[t]      = df_k[df_k['IMIX_Profile'] == 'standard_imix'].copy()
    burst_all[t] = {}
    burst_std[t] = {}
    for b in BURSTS:
        df = pd.read_excel(xls, sheet_name=f'burst_{b}x')
        burst_all[t][b] = df.copy()
        burst_std[t][b] = df[df['IMIX_Profile'] == 'standard_imix'].copy()
    print(f"  {t} OK")

# ── helper functions ────────────────────────────────────────────────────────

def alpha_star(topo, burst):
    """Optimal α* at the Pareto knee."""
    row = knee[topo][knee[topo]['Burst_Multiplier'] == burst]
    return float(row['Optimal_Alpha'].iloc[0]) if not row.empty else 0.0


def energy_saving_pct(topo, burst):
    """
    % energy saved at α* vs. minimum-delay placement (α=0, all-NEC).

    IMIX-invariant: Watts = f(ρ) and ρ = demand_bps/(degree×PORT_BW),
    so L̄ cancels exactly — result is the same for all three profiles.
    We use standard_imix for consistency.
    """
    row = knee[topo][knee[topo]['Burst_Multiplier'] == burst]
    if row.empty:
        return 0.0
    knee_w = row['Watts_Total'].iloc[0]
    max_w  = burst_std[topo][burst]['Watts_Total'].max()
    if max_w == 0:
        return 0.0
    return max(0.0, (max_w - knee_w) / max_w * 100.0)


def sla_at_knee(topo, burst):
    """SLA Violation Rate [%] at the α* knee row."""
    row = knee[topo][knee[topo]['Burst_Multiplier'] == burst]
    return float(row['SLA_Violation_Rate'].iloc[0]) * 100.0 if not row.empty else 0.0


# ══════════════════════════════════════════════════════════════════════════════
# FIG 1 — α* Non-Monotone Load-Adaptive Behavior (all 3 topologies)
# Paper claim: no fixed α is universally optimal; trajectory differs per regime.
# ══════════════════════════════════════════════════════════════════════════════
print("\nFig 1: α* evolution …")
fig, ax = plt.subplots(figsize=(6, 3.5))

for t, lbl, col, mk in zip(TOPOS, LABELS, COLORS, MARKERS):
    y = [alpha_star(t, b) for b in BURSTS]
    ax.plot(BURSTS, y, color=col, marker=mk, linewidth=2.0,
            markersize=7, label=lbl, zorder=3)

ax.axhline(0.5, color='gray', linestyle='--', linewidth=0.9,
           label=r'Static $\alpha=0.5$ (baseline)')

ax.annotate('GÉANT collapses\n(100% SLA viol.)',
            xy=(3, 0.00), xytext=(3.6, 0.22),
            arrowprops=dict(arrowstyle='->', color='#d62728', lw=1.2),
            fontsize=8, color='#d62728')
ax.annotate('Nobel late jump\n(hardware equalizes)',
            xy=(10, 0.93), xytext=(6.2, 0.76),
            arrowprops=dict(arrowstyle='->', color='#2ca02c', lw=1.2),
            fontsize=8, color='#2ca02c')
ax.annotate('Abilene reversal\n(set transition at 5×)',
            xy=(5, 0.10), xytext=(5.6, 0.30),
            arrowprops=dict(arrowstyle='->', color='#1f77b4', lw=1.2),
            fontsize=8, color='#1f77b4')

ax.set_xlabel('Traffic Burst Multiplier', fontsize=11)
ax.set_ylabel(r'Optimal $\alpha^{*}$', fontsize=11)
ax.set_title(r'Load-Adaptive $\alpha^{*}$ — All Topologies', fontsize=11)
ax.set_xticks(BURSTS)
ax.set_xticklabels([f'{b}×' for b in BURSTS])
ax.set_ylim(-0.05, 1.08)
ax.legend(fontsize=9, loc='upper left')
ax.grid(True, linestyle=':', alpha=0.5)
ax.set_facecolor('#fafafa')

plt.tight_layout()
fig.savefig(f'{OUT}/Fig1_Alpha_Evolution_AllTopos.pdf', bbox_inches='tight')
fig.savefig(f'{OUT}/Fig1_Alpha_Evolution_AllTopos.png', dpi=150, bbox_inches='tight')
plt.close()
print("  → Fig1 saved")

# ══════════════════════════════════════════════════════════════════════════════
# FIG 2 — Pareto Frontiers at Burst 1× (all 3 topologies, all 3 IMIX profiles)
# Paper claim: three IMIX profiles overlap exactly → IMIX Invariance Theorem.
# ══════════════════════════════════════════════════════════════════════════════
print("Fig 2: Pareto frontiers …")
fig, axes = plt.subplots(1, 3, figsize=(8.5, 2.9))

for ax, topo, lbl in zip(axes, TOPOS, LABELS):
    df_all = burst_all[topo][1]   # burst 1× all profiles

    for imix, (col, mk, _) in IMIX_STYLES.items():
        sub = df_all[df_all['IMIX_Profile'] == imix].sort_values('Alpha')
        ax.scatter(sub['Norm_Energy'], sub['Norm_Delay'],
                   color=col, marker=mk, s=22, alpha=0.65, zorder=2)

    # knee marker (standard_imix)
    knee_row = df_all[(df_all['IMIX_Profile'] == 'standard_imix') &
                      (df_all['Is_Pareto_Knee'] == 'YES')]
    if not knee_row.empty:
        ax.scatter(knee_row['Norm_Energy'].iloc[0],
                   knee_row['Norm_Delay'].iloc[0],
                   color='red', marker='*', s=180, zorder=5)

    ax.plot([0, 1], [1, 0], 'k--', linewidth=0.7, alpha=0.35)
    ax.set_xlabel('Norm. Energy', fontsize=9)
    ax.set_ylabel('Norm. Delay',  fontsize=9)
    ax.set_title(lbl, fontsize=10, fontweight='bold')
    ax.set_xlim(-0.05, 1.05)
    ax.set_ylim(-0.05, 1.05)
    ax.grid(True, linestyle=':', alpha=0.4)
    ax.set_facecolor('#fafafa')

# shared legend on first panel
legend_handles = [mpatches.Patch(color=c, label=l)
                  for c, _, l in IMIX_STYLES.values()]
legend_handles.append(plt.Line2D([0], [0], marker='*', color='w',
                                  markerfacecolor='red', markersize=10,
                                  label=r'$\alpha^{*}$ knee'))
axes[0].legend(handles=legend_handles, fontsize=7.5, loc='upper right',
               handlelength=1.0)

fig.suptitle(r'Pareto Frontier — Burst $1\times$ — IMIX Invariance Confirmed',
             fontsize=10, y=1.01)
plt.tight_layout()
fig.savefig(f'{OUT}/Fig2_Pareto_AllTopos.pdf', bbox_inches='tight')
fig.savefig(f'{OUT}/Fig2_Pareto_AllTopos.png', dpi=150, bbox_inches='tight')
plt.close()
print("  → Fig2 saved")

# ══════════════════════════════════════════════════════════════════════════════
# FIG 3 — Energy Savings at α* vs Minimum-Delay Placement
# IMIX-invariant: ρ = demand_bps/(degree×PORT_BW), L̄ cancels → Watts unchanged.
# Comparison baseline: α=0 (all-NEC, maximum-energy / minimum-delay placement).
# ══════════════════════════════════════════════════════════════════════════════
print("Fig 3: energy savings …")
fig, ax = plt.subplots(figsize=(6.2, 3.2))

x     = np.arange(len(BURSTS))
width = 0.25

for i, (t, lbl, col) in enumerate(zip(TOPOS, LABELS, COLORS)):
    savings = [energy_saving_pct(t, b) for b in BURSTS]
    bars = ax.bar(x + i * width, savings, width, label=lbl,
                  color=col, alpha=0.85, edgecolor='white', linewidth=0.5)
    for bar, s in zip(bars, savings):
        if s >= 5:
            ax.text(bar.get_x() + bar.get_width() / 2,
                    bar.get_height() + 0.8,
                    f'{s:.0f}%', ha='center', va='bottom',
                    fontsize=7.5, fontweight='bold', color=col)

ax.annotate('GÉANT: energy axis\nnear-flat at all bursts',
            xy=(0 + 1 * width, 0.5), xytext=(0.6, 38),
            arrowprops=dict(arrowstyle='->', color='#d62728', lw=1.1),
            fontsize=8, color='#d62728')

ax.set_xlabel('Traffic Burst Multiplier', fontsize=11)
ax.set_ylabel('Energy Saving (%)', fontsize=11)
ax.set_title(r'Energy Savings at $\alpha^{*}$ vs.\ Min-Delay Placement', fontsize=11)
ax.set_xticks(x + width)
ax.set_xticklabels([f'{b}×' for b in BURSTS])
ax.set_ylim(0, 65)
ax.legend(fontsize=9)
ax.grid(True, axis='y', linestyle=':', alpha=0.5)
ax.set_facecolor('#fafafa')

# footnote: IMIX invariance
fig.text(0.01, -0.04,
         'Identical for all three RFC 6985 IMIX profiles (IMIX Invariance Theorem).',
         fontsize=7.5, color='gray', style='italic')

plt.tight_layout()
fig.savefig(f'{OUT}/Fig3_Energy_Savings.pdf', bbox_inches='tight')
fig.savefig(f'{OUT}/Fig3_Energy_Savings.png', dpi=150, bbox_inches='tight')
plt.close()
print("  → Fig3 saved")

# ══════════════════════════════════════════════════════════════════════════════
# FIG 4 — SLA Violation Rate vs Burst (Operating Regime Detection)
# Three curves span full regime spectrum: normal / capacity-collapse / feasible.
# ══════════════════════════════════════════════════════════════════════════════
print("Fig 4: SLA violation rates …")
fig, ax = plt.subplots(figsize=(5.8, 3.0))

for t, lbl, col, mk in zip(TOPOS, LABELS, COLORS, MARKERS):
    y = [sla_at_knee(t, b) for b in BURSTS]
    ax.plot(BURSTS, y, color=col, marker=mk, linewidth=2.0,
            markersize=7, label=lbl, zorder=3)

ax.axhline(50, color='gray', linestyle=':', linewidth=0.8, alpha=0.5)

ax.text(12, 96, 'GÉANT: over-capacity\n(burst 3× onward)', fontsize=8,
        color='#d62728', ha='center',
        bbox=dict(boxstyle='round,pad=0.3', fc='#ffe0e0', alpha=0.7))
ax.text(21.5, 53, 'Abilene:\n93% at 25×', fontsize=8,
        color='#1f77b4', ha='center')
ax.text(19, 7, 'Nobel-Germany:\nalways feasible', fontsize=8,
        color='#2ca02c', ha='center')

ax.set_xlabel('Traffic Burst Multiplier', fontsize=11)
ax.set_ylabel(r'SLA Violation Rate (%)', fontsize=11)
ax.set_title('Operating Regime Detection via SLA Violation', fontsize=11)
ax.set_xticks(BURSTS)
ax.set_xticklabels([f'{b}×' for b in BURSTS])
ax.set_ylim(-5, 108)
ax.legend(fontsize=9)
ax.grid(True, linestyle=':', alpha=0.5)
ax.set_facecolor('#fafafa')

plt.tight_layout()
fig.savefig(f'{OUT}/Fig4_SLA_AllTopos.pdf', bbox_inches='tight')
fig.savefig(f'{OUT}/Fig4_SLA_AllTopos.png', dpi=150, bbox_inches='tight')
plt.close()
print("  → Fig4 saved")

# ── summary ──────────────────────────────────────────────────────────────────
print(f"""
All 4 paper figures saved to {OUT}/
  Fig1_Alpha_Evolution_AllTopos.pdf   ← paper Fig. 1
  Fig2_Pareto_AllTopos.pdf            ← paper Fig. 2
  Fig3_Energy_Savings.pdf             ← paper Fig. 3  (IMIX-invariant)
  Fig4_SLA_AllTopos.pdf               ← paper Fig. 4
""")
