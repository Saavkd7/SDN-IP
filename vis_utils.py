"""
vis_utils.py
=============
Publication-quality figures for the Hybrid IP/SDN Green Placement paper.
All labels and titles in English for IEEE conference submission.

Data model (Master_Data columns):
  Burst_Multiplier, IMIX_Profile, Alpha, Watts_Total, Delay_ms,
  Q_Delay_ms, P_Delay_ms, Norm_Energy, Norm_Delay, Pareto_Distance,
  NEC_Heroes_Count, HP_Heroes_Count, Zodiac_Heroes_Count,
  NEC_Passive_Count, HP_Passive_Count, Zodiac_Passive_Count,
  WinnerSet_Names, Optimal_Alpha, Is_Pareto_Knee
"""

import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import networkx as nx
import numpy as np
import pandas as pd
import ast
import os
from collections import Counter

plt.rcParams.update({
    'font.family':    'serif',
    'font.size':      10,
    'axes.titlesize': 11,
    'axes.labelsize': 10,
    'legend.fontsize': 8,
    'figure.dpi':     300,
    'axes.grid':      True,
    'grid.alpha':     0.25,
    'axes.linewidth': 1.0,
    'lines.linewidth': 1.8,
    'lines.markersize': 6,
})

OUTPUT_DIR = "Q1_Figures"
os.makedirs(OUTPUT_DIR, exist_ok=True)

# Consistent style across all figures
IMIX_STYLES = {
    'control_heavy': {'color': '#1f77b4', 'marker': 'o', 'ls': '-',
                      'label': 'Control-Heavy (148 B, RFC 6985)'},
    'standard_imix': {'color': '#ff7f0e', 'marker': 's', 'ls': '--',
                      'label': 'Standard IMIX (354 B, RFC 6985)'},
    'bulk_heavy':    {'color': '#2ca02c', 'marker': '^', 'ls': ':',
                      'label': 'Bulk-Heavy (1183 B, RFC 6985)'},
}

BURST_COLORS = {1: '#d62728', 3: '#ff7f0e', 5: '#2ca02c', 10: '#1f77b4', 25: '#9467bd'}


# ---------------------------------------------------------------------------
# Figure 1: Pareto Front — Normalized Energy vs. Normalized Delay
# ---------------------------------------------------------------------------
def plot_pareto_front(df, bursts_to_show=None):
    """
    Normalized Pareto frontier for each IMIX profile across selected burst
    levels.  One subplot per burst level; 3 colored curves per subplot.
    """
    if bursts_to_show is None:
        bursts_to_show = sorted(df['Burst_Multiplier'].unique())

    n_cols = min(3, len(bursts_to_show))
    n_rows = (len(bursts_to_show) + n_cols - 1) // n_cols
    fig, axes = plt.subplots(n_rows, n_cols,
                             figsize=(4.5 * n_cols, 3.8 * n_rows),
                             squeeze=False)

    for idx, burst in enumerate(bursts_to_show):
        ax = axes[idx // n_cols][idx % n_cols]
        sub = df[df['Burst_Multiplier'] == burst]

        for profile, style in IMIX_STYLES.items():
            pdata = sub[sub['IMIX_Profile'] == profile].sort_values('Alpha')
            if pdata.empty:
                continue
            ax.plot(pdata['Norm_Energy'], pdata['Norm_Delay'],
                    color=style['color'], marker=style['marker'],
                    ls=style['ls'], label=style['label'], alpha=0.85)
            knees = pdata[pdata['Is_Pareto_Knee'] == 'YES']
            if not knees.empty:
                ax.scatter(knees['Norm_Energy'], knees['Norm_Delay'],
                           color=style['color'], s=80, zorder=5,
                           edgecolors='black', linewidths=0.8)

        # Chord (anti-diagonal)
        ax.plot([0, 1], [1, 0], 'k--', lw=0.8, alpha=0.4, label='Anti-diagonal')
        ax.set_xlim(-0.02, 1.05)
        ax.set_ylim(-0.02, 1.05)
        ax.set_xlabel('Normalized Energy $\\hat{E}$')
        ax.set_ylabel('Normalized Delay $\\hat{D}$')
        ax.set_title(f'Burst {burst}×')
        if idx == 0:
            ax.legend(loc='upper right', fontsize=7)

    # Hide unused subplots
    for idx in range(len(bursts_to_show), n_rows * n_cols):
        axes[idx // n_cols][idx % n_cols].set_visible(False)

    fig.suptitle('Pareto Frontier: Energy vs. Recovery Delay\n'
                 'Hybrid IP/SDN Green Placement (Abilene Topology)',
                 fontsize=12, y=1.01)
    fig.tight_layout()
    _save(fig, 'Fig1_Pareto_Front.pdf')


# ---------------------------------------------------------------------------
# Figure 2: Hardware Tier Transition vs. Burst Multiplier
# ---------------------------------------------------------------------------
def plot_hardware_transition(df):
    """
    Stacked-bar chart of hardware tier composition (heroes + passive nodes)
    at each burst level, aggregated at the Pareto knee-point.
    One column of subplots per IMIX profile.
    """
    knee_df = df[df['Is_Pareto_Knee'] == 'YES'].copy()
    profiles = list(IMIX_STYLES.keys())
    bursts   = sorted(df['Burst_Multiplier'].unique())
    x        = np.arange(len(bursts))
    width    = 0.35

    fig, axes = plt.subplots(1, len(profiles), figsize=(5 * len(profiles), 4.5), sharey=True)
    if len(profiles) == 1:
        axes = [axes]

    hw_cols_heroes  = ['NEC_Heroes_Count',  'HP_Heroes_Count',  'Zodiac_Heroes_Count']
    hw_cols_passive = ['NEC_Passive_Count', 'HP_Passive_Count', 'Zodiac_Passive_Count']
    hw_labels  = ['NEC PF5240', 'HP 3800', 'ZodiacFX']
    hero_colors   = ['#d62728', '#1f77b4', '#2ca02c']
    passive_colors= ['#ff9896', '#aec7e8', '#98df8a']

    for ax, profile in zip(axes, profiles):
        pdata = knee_df[knee_df['IMIX_Profile'] == profile]
        grp   = pdata.groupby('Burst_Multiplier')[hw_cols_heroes + hw_cols_passive].mean()
        grp   = grp.reindex(bursts).fillna(0)

        bottom_h = np.zeros(len(bursts))
        bottom_p = np.zeros(len(bursts))
        for i, (hcol, pcol, lbl, hc, pc) in enumerate(
                zip(hw_cols_heroes, hw_cols_passive, hw_labels, hero_colors, passive_colors)):
            h_vals = grp[hcol].values
            p_vals = grp[pcol].values
            ax.bar(x - width/2, h_vals, width, bottom=bottom_h,
                   color=hc, label=f'{lbl} (Hero)' if profile == profiles[0] else '', alpha=0.9)
            ax.bar(x + width/2, p_vals, width, bottom=bottom_p,
                   color=pc, label=f'{lbl} (Passive)' if profile == profiles[0] else '', alpha=0.7,
                   hatch='//')
            bottom_h += h_vals
            bottom_p += p_vals

        ax.set_xticks(x)
        ax.set_xticklabels([f'{b}×' for b in bursts])
        ax.set_xlabel('Burst Multiplier')
        ax.set_title(IMIX_STYLES[profile]['label'])
        if ax is axes[0]:
            ax.set_ylabel('Node Count')

    axes[0].legend(loc='upper left', fontsize=7, ncol=2)
    fig.suptitle('Hardware Tier Composition at Pareto Knee-Point\n'
                 'Hero Nodes (left bars) vs. Passive Nodes (right bars, hatched)',
                 fontsize=11)
    fig.tight_layout()
    _save(fig, 'Fig2_Hardware_Transition.pdf')


# ---------------------------------------------------------------------------
# Figure 3: Queueing vs. Propagation Delay Breakdown
# ---------------------------------------------------------------------------
def plot_delay_breakdown(df):
    """
    Semi-log plot of Q_Delay and P_Delay at the Pareto knee-point vs burst
    multiplier.  One subplot per IMIX profile.
    Shows when queueing transitions from negligible to dominant.
    """
    knee_df  = df[df['Is_Pareto_Knee'] == 'YES'].copy()
    profiles = list(IMIX_STYLES.keys())
    bursts   = sorted(df['Burst_Multiplier'].unique())

    fig, axes = plt.subplots(1, len(profiles), figsize=(5 * len(profiles), 4), sharey=True)
    if len(profiles) == 1:
        axes = [axes]

    for ax, profile in zip(axes, profiles):
        style = IMIX_STYLES[profile]
        pdata = knee_df[knee_df['IMIX_Profile'] == profile]
        grp   = pdata.groupby('Burst_Multiplier')[['Q_Delay_ms', 'P_Delay_ms']].mean()
        grp   = grp.reindex(bursts).fillna(0)

        ax.semilogy(bursts, grp['P_Delay_ms'], color=style['color'],
                    marker=style['marker'], ls='-',  label='Propagation delay')
        ax.semilogy(bursts, grp['Q_Delay_ms'].replace(0, 1e-6),
                    color=style['color'], marker=style['marker'],
                    ls='--', label='Queueing delay')
        ax.set_xticks(bursts)
        ax.set_xticklabels([f'{b}×' for b in bursts])
        ax.set_xlabel('Burst Multiplier')
        ax.set_title(style['label'])
        if ax is axes[0]:
            ax.set_ylabel('Delay (ms, log scale)')
        ax.legend(fontsize=8)

    fig.suptitle('Queueing vs. Propagation Delay at Pareto Knee-Point\n'
                 'G/G/1 Allen-Cunneen model (Whitt 1983 QNA)',
                 fontsize=11)
    fig.tight_layout()
    _save(fig, 'Fig3_Delay_Breakdown.pdf')


# ---------------------------------------------------------------------------
# Figure 4: Energy Sensitivity Surface (Heatmap)
# ---------------------------------------------------------------------------
def plot_energy_sensitivity_surface(df):
    """
    Heatmap of total network power (W) at the Pareto knee-point as a function
    of burst multiplier (rows) and IMIX profile (columns).
    """
    knee_df = df[df['Is_Pareto_Knee'] == 'YES'].copy()
    pivot   = knee_df.pivot_table(
        index='Burst_Multiplier', columns='IMIX_Profile',
        values='Watts_Total', aggfunc='mean'
    )
    col_order = [p for p in IMIX_STYLES if p in pivot.columns]
    pivot = pivot[col_order]

    fig, ax = plt.subplots(figsize=(6, 4))
    im = ax.imshow(pivot.values, aspect='auto', cmap='YlOrRd', origin='upper')

    ax.set_xticks(range(len(col_order)))
    ax.set_xticklabels([IMIX_STYLES[p]['label'].split('(')[0].strip() for p in col_order],
                       rotation=15, ha='right')
    ax.set_yticks(range(len(pivot.index)))
    ax.set_yticklabels([f'{b}×' for b in pivot.index])
    ax.set_xlabel('IMIX Profile')
    ax.set_ylabel('Burst Multiplier')
    ax.set_title('Network Energy at Pareto Knee-Point (W)')

    for i in range(len(pivot.index)):
        for j in range(len(col_order)):
            val = pivot.values[i, j]
            ax.text(j, i, f'{val:.0f}', ha='center', va='center',
                    fontsize=9, color='black' if val < pivot.values.max() * 0.7 else 'white')

    fig.colorbar(im, ax=ax, label='Total Network Power (W)')
    fig.tight_layout()
    _save(fig, 'Fig4_Energy_Surface.pdf')


# ---------------------------------------------------------------------------
# Figure 5: Pareto Knee-Point Geometry (chord distance)
# ---------------------------------------------------------------------------
def plot_pareto_geometry(df, target_burst=10):
    """
    Normalized Pareto frontier at a specific burst level showing the
    geometric knee-point isolation (maximum perpendicular distance to chord).
    One subplot per IMIX profile.
    """
    sub      = df[df['Burst_Multiplier'] == target_burst]
    profiles = list(IMIX_STYLES.keys())

    fig, axes = plt.subplots(1, len(profiles), figsize=(4.5 * len(profiles), 4.2))
    if len(profiles) == 1:
        axes = [axes]

    for ax, profile in zip(axes, profiles):
        style = IMIX_STYLES[profile]
        pdata = sub[sub['IMIX_Profile'] == profile].sort_values('Alpha')
        if pdata.empty:
            continue

        ax.plot(pdata['Norm_Energy'], pdata['Norm_Delay'],
                color=style['color'], marker=style['marker'],
                ls='-', alpha=0.7, label='Pareto frontier')
        ax.plot([0, 1], [1, 0], 'k--', lw=0.9, alpha=0.5, label='Anti-diagonal chord')

        knees = pdata[pdata['Is_Pareto_Knee'] == 'YES']
        if not knees.empty:
            xe = knees['Norm_Energy'].iloc[0]
            yd = knees['Norm_Delay'].iloc[0]
            ax.scatter([xe], [yd], color='red', s=80, zorder=6,
                       edgecolors='black', lw=0.8, label=f'Knee ($\\alpha$={knees["Optimal_Alpha"].iloc[0]:.2f})')
            # Perpendicular foot on chord  x+y=1
            px, py = (1 + xe - yd) / 2, (1 - xe + yd) / 2
            ax.annotate('', xy=(px, py), xytext=(xe, yd),
                        arrowprops=dict(arrowstyle='->', color='red', lw=1.2))
            mid_x, mid_y = (xe + px) / 2, (yd + py) / 2
            ax.text(mid_x + 0.03, mid_y, '$d_{\\max}$', color='red', fontsize=9)

        ax.set_xlim(-0.05, 1.1)
        ax.set_ylim(-0.05, 1.1)
        ax.set_xlabel('Normalized Energy $\\hat{E}$')
        ax.set_ylabel('Normalized Delay $\\hat{D}$')
        ax.set_title(f'{style["label"].split("(")[0].strip()}\nBurst {target_burst}×')
        ax.legend(fontsize=7)

    fig.suptitle('Geometric Knee-Point Isolation on the Pareto Frontier\n'
                 'Maximum perpendicular distance to anti-diagonal chord',
                 fontsize=11)
    fig.tight_layout()
    _save(fig, f'Fig5_Pareto_Geometry_burst{target_burst}x.pdf')


# ---------------------------------------------------------------------------
# Figure 6: Hero Node Gravity Map (topology)
# ---------------------------------------------------------------------------
def plot_hero_gravity_map(df, G):
    """
    Network topology with node size/color proportional to hero selection
    frequency across all burst levels, IMIX profiles, and alpha values.
    """
    all_heroes = []
    for entry in df['WinnerSet_Names']:
        try:
            names = ast.literal_eval(entry) if isinstance(entry, str) else entry
            all_heroes.extend(names)
        except Exception:
            pass

    hero_counts = Counter(all_heroes)
    max_count   = max(hero_counts.values()) if hero_counts else 1

    try:
        pos = nx.get_node_attributes(G, 'pos')
        if not pos:
            raise ValueError
    except Exception:
        pos = nx.spring_layout(G, seed=42)

    node_names  = {n: G.nodes[n].get('name', str(n)) for n in G.nodes()}
    freq_values = [hero_counts.get(node_names[n], 0) for n in G.nodes()]
    node_sizes  = [300 + (f / max_count) * 1500 for f in freq_values]

    fig, ax = plt.subplots(figsize=(8, 6))
    nx.draw_networkx_edges(G, pos, ax=ax, edge_color='gray', alpha=0.45, width=1.2)
    nodes = nx.draw_networkx_nodes(
        G, pos, ax=ax,
        node_color=freq_values, node_size=node_sizes,
        cmap=plt.cm.YlOrRd, edgecolors='black', linewidths=0.8,
        vmin=0, vmax=max_count
    )
    nx.draw_networkx_labels(G, pos, labels=node_names, ax=ax, font_size=7, font_family='serif')

    sm = plt.cm.ScalarMappable(cmap=plt.cm.YlOrRd,
                               norm=plt.Normalize(vmin=0, vmax=max_count))
    sm.set_array([])
    fig.colorbar(sm, ax=ax, label='Hero Selection Frequency', shrink=0.8)
    ax.set_title('Topological Anchor Nodes: Hero Selection Gravity Map\n'
                 'Abilene Backbone — Hybrid IP/SDN Placement', fontsize=11)
    ax.axis('off')
    fig.tight_layout()
    _save(fig, 'Fig6_Hero_Gravity_Map.pdf')


# ---------------------------------------------------------------------------
# Internal helper
# ---------------------------------------------------------------------------
def _save(fig, filename):
    path = os.path.join(OUTPUT_DIR, filename)
    fig.savefig(path, bbox_inches='tight', dpi=300)
    plt.close(fig)
    print(f"[VIS] Saved: {path}")
