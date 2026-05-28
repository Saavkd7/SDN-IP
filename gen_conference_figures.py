"""
gen_conference_figures.py
Generate all conference paper figures across all 3 topologies.
Output → conference/Figures/
"""
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np
import os, warnings
warnings.filterwarnings('ignore')

OUT = 'conference/Figures'
os.makedirs(OUT, exist_ok=True)

TOPOS   = ['Abilene', 'Geant', 'Nobel-Germany']
LABELS  = ['Abilene', 'GÉANT', 'Nobel-Germany']
COLORS  = ['#1f77b4', '#d62728', '#2ca02c']
MARKERS = ['o', 's', '^']
BURSTS  = [1, 3, 5, 10, 25]

# ── load data ──────────────────────────────────────────────────────────────
knee = {}
burst_sheets = {}
for t in TOPOS:
    xls = f'kevin/{t}/Network_Optimization_Results.xlsx'
    df_knee = pd.read_excel(xls, sheet_name='Knee_Point_Evolution')
    knee[t] = df_knee[df_knee['IMIX_Profile'] == 'standard_imix'].copy()
    burst_sheets[t] = {}
    for b in BURSTS:
        df = pd.read_excel(xls, sheet_name=f'burst_{b}x')
        burst_sheets[t][b] = df[df['IMIX_Profile'] == 'standard_imix'].copy()

# helper: energy saving at knee vs alpha=0 row
def energy_saving(topo, burst):
    kdf = knee[topo]
    row = kdf[kdf['Burst_Multiplier'] == burst]
    if row.empty:
        return 0.0
    knee_w = row['Watts_Total'].iloc[0]
    all_rows = burst_sheets[topo][burst]
    max_w = all_rows['Watts_Total'].max()
    if max_w == 0:
        return 0.0
    return max(0.0, (max_w - knee_w) / max_w * 100)

def alpha_star(topo, burst):
    row = knee[topo][knee[topo]['Burst_Multiplier'] == burst]
    return float(row['Optimal_Alpha'].iloc[0]) if not row.empty else 0.0

def sla_at_knee(topo, burst):
    row = knee[topo][knee[topo]['Burst_Multiplier'] == burst]
    return float(row['SLA_Violation_Rate'].iloc[0]) * 100 if not row.empty else 0.0

# ══════════════════════════════════════════════════════════════════════
# FIGURE 1 — α* Non-Monotone Load-Adaptive Behavior (all 3 topologies)
# ══════════════════════════════════════════════════════════════════════
fig, ax = plt.subplots(figsize=(6, 3.4))

for t, lbl, col, mk in zip(TOPOS, LABELS, COLORS, MARKERS):
    y = [alpha_star(t, b) for b in BURSTS]
    ax.plot(BURSTS, y, color=col, marker=mk, linewidth=2.0,
            markersize=7, label=lbl, zorder=3)

ax.axhline(0.5, color='gray', linestyle='--', linewidth=0.8,
           label='Fixed $\\alpha=0.5$ (static baseline)')
ax.set_xlabel('Traffic Burst Multiplier', fontsize=11)
ax.set_ylabel('Optimal $\\alpha^{*}$', fontsize=11)
ax.set_title('Load-Adaptive Knee Parameter $\\alpha^{*}$ — All Topologies',
             fontsize=11)
ax.set_xticks(BURSTS)
ax.set_xticklabels([f'{b}×' for b in BURSTS])
ax.set_ylim(-0.05, 1.05)
ax.legend(fontsize=9, loc='upper left')
ax.grid(True, linestyle=':', alpha=0.5)
ax.set_facecolor('#fafafa')

# annotate collapse
ax.annotate('GÉANT collapses\n(100% SLA viol.)',
            xy=(3, 0.00), xytext=(3.5, 0.22),
            arrowprops=dict(arrowstyle='->', color='#d62728', lw=1.2),
            fontsize=8, color='#d62728')
ax.annotate('Nobel late jump\n(hardware equalizes)',
            xy=(10, 0.93), xytext=(6.5, 0.75),
            arrowprops=dict(arrowstyle='->', color='#2ca02c', lw=1.2),
            fontsize=8, color='#2ca02c')
ax.annotate('Abilene reversal\n(set transition)',
            xy=(5, 0.10), xytext=(5.5, 0.30),
            arrowprops=dict(arrowstyle='->', color='#1f77b4', lw=1.2),
            fontsize=8, color='#1f77b4')

plt.tight_layout()
fig.savefig(f'{OUT}/Fig1_Alpha_Evolution_AllTopos.pdf', bbox_inches='tight')
fig.savefig(f'{OUT}/Fig1_Alpha_Evolution_AllTopos.png', dpi=150, bbox_inches='tight')
plt.close()
print('Fig1 done')

# ══════════════════════════════════════════════════════════════════════
# FIGURE 2 — Pareto Frontiers at Burst 1× (all 3 topologies, 3 IMIX profiles)
# ══════════════════════════════════════════════════════════════════════
fig, axes = plt.subplots(1, 3, figsize=(8.5, 2.9))
imix_styles = {
    'control_heavy': ('#1f77b4', 'o', 'Control-heavy'),
    'standard_imix':  ('#ff7f0e', 's', 'Standard IMIX'),
    'bulk_heavy':     ('#2ca02c', '^', 'Bulk-heavy'),
}

for ax, topo, lbl in zip(axes, TOPOS, LABELS):
    xls = f'kevin/{topo}/Network_Optimization_Results.xlsx'
    df_all = pd.read_excel(xls, sheet_name='burst_1x')

    for imix, (col, mk, ilbl) in imix_styles.items():
        sub = df_all[df_all['IMIX_Profile'] == imix].sort_values('Alpha')
        ax.scatter(sub['Norm_Energy'], sub['Norm_Delay'],
                   color=col, marker=mk, s=20, alpha=0.6, zorder=2)

    # Mark knee (standard_imix)
    sub_std = df_all[(df_all['IMIX_Profile'] == 'standard_imix') &
                     (df_all['Is_Pareto_Knee'] == 'YES')]
    if not sub_std.empty:
        ax.scatter(sub_std['Norm_Energy'].iloc[0], sub_std['Norm_Delay'].iloc[0],
                   color='red', marker='*', s=160, zorder=5,
                   label='$\\alpha^{*}$ (knee)')

    # anti-diagonal
    ax.plot([0, 1], [1, 0], 'k--', linewidth=0.7, alpha=0.4)

    ax.set_xlabel('Norm. Energy', fontsize=9)
    ax.set_ylabel('Norm. Delay', fontsize=9)
    ax.set_title(lbl, fontsize=10, fontweight='bold')
    ax.set_xlim(-0.05, 1.05)
    ax.set_ylim(-0.05, 1.05)
    ax.grid(True, linestyle=':', alpha=0.4)
    ax.set_facecolor('#fafafa')
    if ax == axes[0]:
        ax.legend(fontsize=7.5, loc='upper right',
                  handles=[mpatches.Patch(color=c, label=l)
                           for c, _, l in imix_styles.values()] +
                          [plt.scatter([], [], color='red', marker='*', s=60,
                                       label='$\\alpha^{*}$')],
                  handlelength=1.0)

fig.suptitle('Pareto Frontier at Burst $1\\times$ — IMIX Invariance Confirmed',
             fontsize=10, y=1.01)
plt.tight_layout()
fig.savefig(f'{OUT}/Fig2_Pareto_AllTopos.pdf', bbox_inches='tight')
fig.savefig(f'{OUT}/Fig2_Pareto_AllTopos.png', dpi=150, bbox_inches='tight')
plt.close()
print('Fig2 done')

# ══════════════════════════════════════════════════════════════════════
# FIGURE 3 — Energy Savings at α* vs Minimum-Delay Placement
# ══════════════════════════════════════════════════════════════════════
fig, ax = plt.subplots(figsize=(6, 3.2))

x = np.arange(len(BURSTS))
width = 0.25

for i, (t, lbl, col) in enumerate(zip(TOPOS, LABELS, COLORS)):
    savings = [energy_saving(t, b) for b in BURSTS]
    bars = ax.bar(x + i * width, savings, width, label=lbl, color=col,
                  alpha=0.85, edgecolor='white', linewidth=0.5)
    for bar, s in zip(bars, savings):
        if s >= 5:
            ax.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.8,
                    f'{s:.0f}%', ha='center', va='bottom', fontsize=7.5,
                    fontweight='bold', color=col)

ax.set_xlabel('Traffic Burst Multiplier', fontsize=11)
ax.set_ylabel('Energy Saving (%)', fontsize=11)
ax.set_title('Energy Savings at $\\alpha^{*}$ vs.\ Minimum-Delay Placement',
             fontsize=11)
ax.set_xticks(x + width)
ax.set_xticklabels([f'{b}×' for b in BURSTS])
ax.set_ylim(0, 65)
ax.legend(fontsize=9)
ax.grid(True, axis='y', linestyle=':', alpha=0.5)
ax.set_facecolor('#fafafa')

ax.annotate('GÉANT: energy axis\nnear-flat at all bursts',
            xy=(0 + 1*width, 0.3), xytext=(0.5, 40),
            arrowprops=dict(arrowstyle='->', color='#d62728', lw=1.1),
            fontsize=8, color='#d62728')

plt.tight_layout()
fig.savefig(f'{OUT}/Fig3_Energy_Savings.pdf', bbox_inches='tight')
fig.savefig(f'{OUT}/Fig3_Energy_Savings.png', dpi=150, bbox_inches='tight')
plt.close()
print('Fig3 done')

# ══════════════════════════════════════════════════════════════════════
# FIGURE 4 — SLA Violation Rate vs Burst (Operating Regime Detection)
# ══════════════════════════════════════════════════════════════════════
fig, ax = plt.subplots(figsize=(5.8, 3.0))

for t, lbl, col, mk in zip(TOPOS, LABELS, COLORS, MARKERS):
    y = [sla_at_knee(t, b) for b in BURSTS]
    ax.plot(BURSTS, y, color=col, marker=mk, linewidth=2.0,
            markersize=7, label=lbl, zorder=3)

ax.axhline(50, color='gray', linestyle=':', linewidth=0.8, alpha=0.5)
ax.set_xlabel('Traffic Burst Multiplier', fontsize=11)
ax.set_ylabel('SLA Violation Rate (%)', fontsize=11)
ax.set_title('Operating Regime Detection via SLA Violation', fontsize=11)
ax.set_xticks(BURSTS)
ax.set_xticklabels([f'{b}×' for b in BURSTS])
ax.set_ylim(-5, 108)
ax.legend(fontsize=9)
ax.grid(True, linestyle=':', alpha=0.5)
ax.set_facecolor('#fafafa')

# Regime labels
ax.text(12, 96, 'GÉANT: over-capacity\n(3× onward)', fontsize=8,
        color='#d62728', ha='center',
        bbox=dict(boxstyle='round,pad=0.3', fc='#ffe0e0', alpha=0.7))
ax.text(21, 55, 'Abilene: 93%\nat 25×', fontsize=8,
        color='#1f77b4', ha='center')
ax.text(19, 8, 'Nobel-Germany:\nalways feasible', fontsize=8,
        color='#2ca02c', ha='center')

plt.tight_layout()
fig.savefig(f'{OUT}/Fig4_SLA_AllTopos.pdf', bbox_inches='tight')
fig.savefig(f'{OUT}/Fig4_SLA_AllTopos.png', dpi=150, bbox_inches='tight')
plt.close()
print('Fig4 done')

# ══════════════════════════════════════════════════════════════════════
# FIGURE 5 — Hardware Class Distribution at Knee (demonstrates Level-2)
# ══════════════════════════════════════════════════════════════════════
fig, axes = plt.subplots(1, 3, figsize=(8.5, 2.8), sharey=False)

hw_cols = ['NEC_Heroes_Count', 'HP_Heroes_Count', 'Zodiac_Heroes_Count']
hw_labels = ['NEC PF5240\n(10G)', 'HP 3800\n(1G)', 'ZodiacFX\n(100M)']
hw_colors = ['#9467bd', '#8c564b', '#bcbd22']

for ax, t, lbl in zip(axes, TOPOS, LABELS):
    nec  = [int(knee[t][knee[t]['Burst_Multiplier'] == b]['NEC_Heroes_Count'].iloc[0])
            for b in BURSTS]
    hp   = [int(knee[t][knee[t]['Burst_Multiplier'] == b]['HP_Heroes_Count'].iloc[0])
            for b in BURSTS]
    zfx  = [int(knee[t][knee[t]['Burst_Multiplier'] == b]['Zodiac_Heroes_Count'].iloc[0])
            for b in BURSTS]
    x = np.arange(len(BURSTS))
    ax.bar(x, nec, color='#9467bd', label='NEC PF5240 (10G)', alpha=0.85)
    ax.bar(x, hp,  bottom=nec, color='#8c564b', label='HP 3800 (1G)', alpha=0.85)
    bottom2 = [a+b for a,b in zip(nec,hp)]
    ax.bar(x, zfx, bottom=bottom2, color='#bcbd22', label='ZodiacFX (100M)', alpha=0.85)
    ax.set_title(lbl, fontsize=10, fontweight='bold')
    ax.set_xticks(x)
    ax.set_xticklabels([f'{b}×' for b in BURSTS], fontsize=8)
    ax.set_xlabel('Burst', fontsize=9)
    ax.set_ylabel('Hero count', fontsize=9)
    ax.grid(True, axis='y', linestyle=':', alpha=0.4)
    ax.set_facecolor('#fafafa')
    if ax == axes[0]:
        ax.legend(fontsize=7.5, loc='upper left')

fig.suptitle('Hardware Class Assignment at $\\alpha^{*}$ (Level-2 Selection)',
             fontsize=10, y=1.01)
plt.tight_layout()
fig.savefig(f'{OUT}/Fig5_Hardware_AllTopos.pdf', bbox_inches='tight')
fig.savefig(f'{OUT}/Fig5_Hardware_AllTopos.png', dpi=150, bbox_inches='tight')
plt.close()
print('Fig5 done')

print(f'\nAll figures → {OUT}/')
