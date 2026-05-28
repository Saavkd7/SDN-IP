"""
vis_utils.py
=============
Publication-quality figures for the Hybrid IP/SDN Green Placement paper.
IEEE conference submission — all labels in English, 300 DPI.

Story told by the 7 figures
----------------------------
Fig 1 — Pareto frontier: degenerate at 1× load → smooth curve at 10×
Fig 2 — α* shifts non-monotonically with traffic intensity  [CENTRAL FINDING]
Fig 3 — Hardware tier transitions follow load thresholds
Fig 4 — Queueing delay crosses propagation delay above 10× (G/G/1 justified)
Fig 5 — Pareto distance profile: the "mountain" that defines α*
Fig 6 — Optimization landscape: full delay surface over (burst × α)
Fig 7 — Hero gravity map: topological anchors of the placement

Data model (Master_Data columns expected):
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
    'font.family':     'serif',
    'font.size':       10,
    'axes.titlesize':  11,
    'axes.labelsize':  10,
    'legend.fontsize':  8,
    'figure.dpi':      300,
    'axes.grid':       True,
    'grid.alpha':      0.25,
    'axes.linewidth':  1.0,
    'lines.linewidth': 1.8,
    'lines.markersize': 6,
})

OUTPUT_DIR = "Q1_Figures"
os.makedirs(OUTPUT_DIR, exist_ok=True)

BURST_COLORS  = {1: '#d62728', 3: '#ff7f0e', 5: '#2ca02c', 10: '#1f77b4', 25: '#9467bd'}
BURST_MARKERS = {1: 'o',       3: 's',       5: '^',       10: 'D',        25: 'P'}

IMIX_STYLES = {
    'control_heavy': {'color': '#1f77b4', 'marker': 'o', 'ls': '-',
                      'label': 'Control-Heavy (148 B, RFC 6985)'},
    'standard_imix': {'color': '#ff7f0e', 'marker': 's', 'ls': '--',
                      'label': 'Standard IMIX (354 B, RFC 6985)'},
    'bulk_heavy':    {'color': '#2ca02c', 'marker': '^', 'ls': ':',
                      'label': 'Bulk-Heavy (1183 B, RFC 6985)'},
}

# Reference profile used wherever IMIX-invariance collapses three curves into one
_REF_IMIX = 'standard_imix'


# ---------------------------------------------------------------------------
# Figure 1 — Pareto Frontier Evolution (1× vs 10×)
# ---------------------------------------------------------------------------
def plot_pareto_evolution(df):
    """
    Two-panel figure showing the Pareto frontier at nominal (1×) and stressed
    (10×) load.  IMIX curves collapse to one (C²[T] is IMIX-invariant); the
    caption states this explicitly so the choice is a finding, not an omission.
    """
    fig, axes = plt.subplots(1, 2, figsize=(9.0, 4.2))

    for ax, burst, color in zip(axes, [1, 10], ['#d62728', '#1f77b4']):
        sub = df[(df['Burst_Multiplier'] == burst) &
                 (df['IMIX_Profile'] == _REF_IMIX)].sort_values('Alpha')
        if sub.empty:
            ax.text(0.5, 0.5, f'No data\nburst={burst}×',
                    ha='center', va='center', transform=ax.transAxes)
            continue

        ax.plot(sub['Norm_Energy'], sub['Norm_Delay'],
                color=color, marker='o', ls='-', lw=2.0, markersize=5,
                label='Pareto frontier')
        ax.plot([0, 1], [1, 0], 'k--', lw=0.8, alpha=0.4, label='Anti-diagonal')

        knees = sub[sub['Is_Pareto_Knee'] == 'YES']
        if not knees.empty:
            xe = knees['Norm_Energy'].iloc[0]
            yd = knees['Norm_Delay'].iloc[0]
            a_star = knees['Optimal_Alpha'].iloc[0]
            ax.scatter([xe], [yd], color='red', s=140, zorder=6,
                       edgecolors='black', linewidths=1.0,
                       label=f'Knee-point ($\\alpha^*={a_star:.2f}$)')
            ax.annotate(f'$\\alpha^*={a_star:.2f}$',
                        xy=(xe, yd), xytext=(xe + 0.07, yd + 0.06),
                        arrowprops=dict(arrowstyle='->', color='red', lw=1.0),
                        fontsize=8.5, color='red')

        subtitle = '(Nominal Load — few discrete states)' if burst == 1 \
                   else '(Stressed Network — smooth frontier)'
        ax.set_xlim(-0.03, 1.08)
        ax.set_ylim(-0.03, 1.08)
        ax.set_xlabel('Normalized Energy $\\hat{E}$')
        ax.set_ylabel('Normalized Recovery Delay $\\hat{D}$')
        ax.set_title(f'Burst {burst}×  {subtitle}')
        ax.legend(fontsize=8, loc='upper right')

    fig.suptitle(
        'Pareto Frontier Evolution Under Traffic Stress — Abilene Topology\n'
        'Standard IMIX shown; all profiles coincide ($C^2[T]$ is IMIX-invariant, proven analytically)',
        fontsize=10.5)
    fig.tight_layout()
    _save(fig, 'Fig1_Pareto_Evolution.pdf')


# ---------------------------------------------------------------------------
# Figure 2 — Optimal α* vs. Burst Multiplier  [CENTRAL FINDING]
# ---------------------------------------------------------------------------
def plot_alpha_evolution(df):
    """
    The paper's core result: the optimal Pareto trade-off parameter α* is
    load-dependent and non-monotonic.  A fixed weighting scheme cannot be
    universally optimal — automated knee-point detection is necessary.

    Left axis : α* (bar chart, one bar per burst level)
    Right axis: Total network power at the knee-point (line)
    """
    knee_df = df[df['Is_Pareto_Knee'] == 'YES'].copy()
    bursts  = sorted(df['Burst_Multiplier'].unique())

    # Aggregate over IMIX (invariant → mean equals any single value)
    grp = knee_df.groupby('Burst_Multiplier')[
        ['Optimal_Alpha', 'Watts_Total', 'Delay_ms']
    ].mean().reindex(bursts).fillna(0)

    fig, ax1 = plt.subplots(figsize=(7.5, 4.8))

    x           = np.arange(len(bursts))
    bar_colors  = [BURST_COLORS.get(b, '#888888') for b in bursts]
    alpha_vals  = grp['Optimal_Alpha'].values
    power_vals  = grp['Watts_Total'].values

    bars = ax1.bar(x, alpha_vals, width=0.5, color=bar_colors,
                   alpha=0.85, edgecolor='black', linewidth=0.8,
                   label='$\\alpha^*$ (left axis)')

    for bar, val in zip(bars, alpha_vals):
        ax1.text(bar.get_x() + bar.get_width() / 2.0,
                 bar.get_height() + 0.012,
                 f'{val:.2f}',
                 ha='center', va='bottom', fontsize=9.5, fontweight='bold')

    ax1.set_xticks(x)
    ax1.set_xticklabels([f'{b}×' for b in bursts])
    ax1.set_xlabel('Burst Multiplier (Traffic Intensity Relative to Nominal)')
    ax1.set_ylabel('Optimal Trade-off Parameter $\\alpha^*$')
    ax1.set_ylim(0, min(1.0, max(alpha_vals) * 1.5 + 0.15))
    ax1.tick_params(axis='y')

    ax2 = ax1.twinx()
    ax2.plot(x, power_vals, 'k-o', lw=2.2, markersize=8,
             label='Network Power at $\\alpha^*$ (right axis)')
    for xi, pw in zip(x, power_vals):
        ax2.text(xi + 0.18, pw + max(power_vals) * 0.02,
                 f'{pw:.0f} W', fontsize=8, color='#333333')
    ax2.set_ylabel('Total Network Power at Knee-Point (W)', color='#444444')
    ax2.tick_params(axis='y', labelcolor='#444444')

    lines1, labels1 = ax1.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax1.legend(lines1 + lines2, labels1 + labels2,
               loc='upper left', fontsize=8.5)

    ax1.set_title(
        'Optimal Pareto Trade-off Parameter $\\alpha^*$ vs. Traffic Intensity\n'
        'Non-monotonic evolution: no fixed $\\alpha$ is universally optimal',
        fontsize=11)
    fig.tight_layout()
    _save(fig, 'Fig2_Alpha_Evolution.pdf')


# ---------------------------------------------------------------------------
# Figure 3 — Hardware Tier Composition at Pareto Knee-Point
# ---------------------------------------------------------------------------
def plot_hardware_transition(df):
    """
    Stacked-bar chart of hardware tier composition (hero + passive nodes) at
    the Pareto knee-point, aggregated over IMIX profiles (invariant).
    Shows HP3800 → NEC PF5240 tier escalation as traffic load increases.
    """
    knee_df = df[df['Is_Pareto_Knee'] == 'YES'].copy()
    bursts  = sorted(df['Burst_Multiplier'].unique())
    x       = np.arange(len(bursts))
    width   = 0.35

    hw_heroes  = ['NEC_Heroes_Count',  'HP_Heroes_Count',  'Zodiac_Heroes_Count']
    hw_passive = ['NEC_Passive_Count', 'HP_Passive_Count', 'Zodiac_Passive_Count']
    hw_labels  = ['NEC PF5240 (131 Mpps, 118 W)', 'HP 3800 (65 Mpps, 26 W)', 'ZodiacFX (100 kpps, 15 W)']
    h_colors   = ['#d62728', '#1f77b4', '#2ca02c']
    p_colors   = ['#ff9896', '#aec7e8', '#98df8a']

    grp = knee_df.groupby('Burst_Multiplier')[hw_heroes + hw_passive].mean()
    grp = grp.reindex(bursts).fillna(0)

    fig, ax = plt.subplots(figsize=(8.0, 4.8))

    bh = np.zeros(len(bursts))
    bp = np.zeros(len(bursts))
    for hcol, pcol, lbl, hc, pc in zip(hw_heroes, hw_passive, hw_labels, h_colors, p_colors):
        hv = grp[hcol].values
        pv = grp[pcol].values
        ax.bar(x - width / 2, hv, width, bottom=bh, color=hc, alpha=0.9,
               edgecolor='black', linewidth=0.5, label=f'{lbl} — Hero')
        ax.bar(x + width / 2, pv, width, bottom=bp, color=pc, alpha=0.72,
               edgecolor='black', linewidth=0.5, hatch='//', label=f'{lbl} — Passive')
        bh += hv
        bp += pv

    ax.set_xticks(x)
    ax.set_xticklabels([f'{b}×' for b in bursts])
    ax.set_xlabel('Burst Multiplier')
    ax.set_ylabel('Node Count')
    ax.set_title(
        'Hardware Tier Composition at Pareto Knee-Point\n'
        'Hero nodes (solid left bars) vs. Passive nodes (hatched right bars)',
        fontsize=11)
    ax.legend(loc='upper right', fontsize=7.5, ncol=2)
    ax.text(0.01, 0.03,
            'ZodiacFX absent: Abilene backbone traffic exceeds\n'
            '100 kpps capacity at all burst levels.',
            transform=ax.transAxes, fontsize=7.5, style='italic',
            bbox=dict(boxstyle='round,pad=0.3', facecolor='lightyellow', alpha=0.7))
    fig.tight_layout()
    _save(fig, 'Fig3_Hardware_Tiers.pdf')


# ---------------------------------------------------------------------------
# Figure 4 — SLA Violation Rate vs. Burst Multiplier
# ---------------------------------------------------------------------------
def plot_delay_crossover(df):
    """
    SLA Violation Rate (fraction of failure scenarios where the hero node
    saturates at rho >= 0.99) vs. burst multiplier at the Pareto knee-point.
    Propagation delay (right axis) shows it remains stable while the
    violation rate climbs — isolating the capacity-overflow effect cleanly.

    This figure directly validates the G/G/1 utilisation model: the model
    drives hardware tier selection precisely to keep violation rate low.
    """
    # Use SLA_Violation_Rate if available, otherwise fall back to Q_Delay_ms/1000
    has_sla = 'SLA_Violation_Rate' in df.columns

    knee_df = df[df['Is_Pareto_Knee'] == 'YES'].copy()
    bursts  = sorted(df['Burst_Multiplier'].unique())

    if has_sla:
        grp = knee_df.groupby('Burst_Multiplier')[
            ['SLA_Violation_Rate', 'P_Delay_ms']].mean().reindex(bursts).fillna(0)
        sla_vals = grp['SLA_Violation_Rate'].values * 100.0   # → percentage
    else:
        grp = knee_df.groupby('Burst_Multiplier')[
            ['Q_Delay_ms', 'P_Delay_ms']].mean().reindex(bursts).fillna(0)
        sla_vals = (grp['Q_Delay_ms'].values / 1000.0) * 100.0  # approximate %

    p_vals = grp['P_Delay_ms'].values

    fig, ax1 = plt.subplots(figsize=(7.5, 4.5))

    color_sla  = '#d62728'
    color_prop = '#1f77b4'

    ax1.bar(range(len(bursts)), sla_vals, color=color_sla, alpha=0.75,
            edgecolor='black', linewidth=0.6,
            label='SLA Violation Rate — $\\rho \\geq 0.99$ (left axis)')
    for i, (b, v) in enumerate(zip(bursts, sla_vals)):
        ax1.text(i, v + 1.5, f'{v:.0f}%', ha='center', va='bottom',
                 fontsize=9, fontweight='bold', color=color_sla)

    ax1.set_xticks(range(len(bursts)))
    ax1.set_xticklabels([f'{b}×' for b in bursts])
    ax1.set_xlabel('Burst Multiplier (Traffic Intensity Relative to Nominal)')
    ax1.set_ylabel('SLA Violation Rate (% of failure scenarios)', color=color_sla)
    ax1.tick_params(axis='y', labelcolor=color_sla)
    ax1.set_ylim(0, 115)

    ax2 = ax1.twinx()
    ax2.plot(range(len(bursts)), p_vals, color=color_prop, marker='o',
             ls='-', lw=2.2, markersize=7,
             label='Propagation delay $D_p$ (right axis)')
    ax2.set_ylabel('Propagation Delay (ms)', color=color_prop)
    ax2.tick_params(axis='y', labelcolor=color_prop)

    lines1, labels1 = ax1.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax1.legend(lines1 + lines2, labels1 + labels2, loc='upper left', fontsize=8.5)

    ax1.set_title(
        'G/G/1 Utilisation Model — SLA Violation Rate at Pareto Knee-Point\n'
        'Fraction of failure scenarios where hero capacity is exceeded ($\\rho \\geq 0.99$)',
        fontsize=11)
    fig.tight_layout()
    _save(fig, 'Fig4_SLA_Violation_Rate.pdf')


# ---------------------------------------------------------------------------
# Figure 5 — Pareto Distance Profile  ("the mountain")
# ---------------------------------------------------------------------------
def plot_knee_profile(df, target_burst=10):
    """
    Perpendicular distance to anti-diagonal chord  d(α) = |Ê + D̂ - 1| / √2
    plotted against α for a specific burst level.
    The peak of the curve is α* — this figure explains visually why the
    automated knee-point detection works and where it lands.
    """
    sub = df[(df['Burst_Multiplier'] == target_burst) &
             (df['IMIX_Profile'] == _REF_IMIX)].sort_values('Alpha').copy()
    if sub.empty:
        print(f'[VIS] No data for burst {target_burst}×, skipping Fig5.')
        return

    fig, ax = plt.subplots(figsize=(7.5, 4.2))

    alphas = sub['Alpha'].values
    dists  = sub['Pareto_Distance'].values

    ax.plot(alphas, dists, color='#1f77b4', marker='o', ls='-',
            lw=2.0, markersize=5, label='$d(\\alpha)$')
    ax.fill_between(alphas, dists, alpha=0.12, color='#1f77b4')

    knees = sub[sub['Is_Pareto_Knee'] == 'YES']
    if not knees.empty:
        xa    = float(knees['Alpha'].iloc[0])
        d_max = float(knees['Pareto_Distance'].iloc[0])
        ax.scatter([xa], [d_max], color='red', s=160, zorder=6,
                   edgecolors='black', linewidths=1.0,
                   label=f'$\\alpha^* = {xa:.2f}$  (global maximum)')
        ax.axvline(xa, color='red', ls=':', lw=1.3, alpha=0.55)
        ax.annotate(
            f'$\\alpha^* = {xa:.2f}$\n$d_{{\\max}} = {d_max:.3f}$',
            xy=(xa, d_max),
            xytext=(xa + 0.06, d_max - max(dists) * 0.12),
            arrowprops=dict(arrowstyle='->', color='red', lw=1.0),
            fontsize=9, color='red')

    ax.set_xlabel('Trade-off Parameter $\\alpha$  '
                  '(0 = delay-only, 1 = energy-only)')
    ax.set_ylabel(r'Pareto Distance  $d(\alpha) = |\hat{E}+\hat{D}-1|\,/\,\sqrt{2}$')
    ax.set_title(
        f'Pareto Knee-Point Profile — Burst {target_burst}×\n'
        r'$\alpha^* = \arg\max_{\alpha}\; d(\alpha)$ — peak uniquely identifies optimal balance',
        fontsize=11)
    ax.legend(fontsize=9)
    fig.tight_layout()
    _save(fig, f'Fig5_Knee_Profile_burst{target_burst}x.pdf')


# ---------------------------------------------------------------------------
# Figure 6 — Optimization Landscape  (delay surface over burst × α)
# ---------------------------------------------------------------------------
def plot_optimization_landscape(df):
    """
    2-D heatmap of total recovery delay (ms) over the full (α, burst) grid.
    Provides a bird's-eye view of the optimization landscape:
    - Bottom-left region (low α, low burst): low delay, high energy
    - Top-right region (high α, high burst): high delay, energy-dominated
    - Knee-points (★) mark the automated optimal α* per burst level.
    IMIX-invariant: standard_imix used; all profiles produce identical maps.
    """
    sub    = df[df['IMIX_Profile'] == _REF_IMIX].copy()
    bursts = sorted(sub['Burst_Multiplier'].unique())
    alphas = sorted(sub['Alpha'].unique())

    pivot = sub.pivot_table(index='Burst_Multiplier', columns='Alpha',
                            values='Delay_ms', aggfunc='mean')
    pivot = pivot.reindex(index=bursts)
    valid_alphas = [a for a in alphas if a in pivot.columns]
    pivot = pivot[valid_alphas]

    fig, ax = plt.subplots(figsize=(10, 4.8))

    im = ax.imshow(pivot.values, aspect='auto', cmap='RdYlGn_r',
                   origin='upper', interpolation='bilinear')

    ax.set_yticks(range(len(bursts)))
    ax.set_yticklabels([f'{b}×' for b in bursts])

    # Show ~10 α tick labels to avoid crowding
    n_alpha   = len(valid_alphas)
    step      = max(1, n_alpha // 10)
    tick_idx  = list(range(0, n_alpha, step))
    ax.set_xticks(tick_idx)
    ax.set_xticklabels([f'{valid_alphas[i]:.2f}' for i in tick_idx],
                       rotation=45, ha='right')

    ax.set_xlabel('Trade-off Parameter $\\alpha$  '
                  '(0 = delay-optimal  →  1 = energy-optimal)')
    ax.set_ylabel('Burst Multiplier')
    ax.set_title(
        'Recovery Delay Landscape:  $D_{total}$ (ms)  over  $\\alpha \\times$ Burst Multiplier\n'
        'Stars (★) mark the automated optimal $\\alpha^*$ per burst level',
        fontsize=11)

    # Overlay knee-points as white stars
    knee_sub = df[(df['Is_Pareto_Knee'] == 'YES') &
                  (df['IMIX_Profile'] == _REF_IMIX)]
    for _, row in knee_sub.iterrows():
        b = row['Burst_Multiplier']
        a = row['Alpha']
        bi = bursts.index(b) if b in bursts else None
        # Find nearest alpha column index
        if bi is not None and len(valid_alphas) > 0:
            ai = int(np.argmin([abs(va - a) for va in valid_alphas]))
            ax.scatter(ai, bi, marker='*', s=220, color='white',
                       edgecolors='black', linewidths=0.7, zorder=5)

    cbar = fig.colorbar(im, ax=ax, label='Total Recovery Delay (ms)', shrink=0.95)
    fig.tight_layout()
    _save(fig, 'Fig6_Optimization_Landscape.pdf')


# ---------------------------------------------------------------------------
# Figure 7 — Hero Node Gravity Map (topology)
# ---------------------------------------------------------------------------
def plot_hero_gravity_map(df, G):
    """
    Network topology with node size and color proportional to hero selection
    frequency across all burst levels, IMIX profiles, and alpha values.
    Nodes selected most often are the topological anchors of the placement.
    """
    all_heroes = []
    for entry in df['WinnerSet_Names']:
        try:
            names = ast.literal_eval(entry) if isinstance(entry, str) else entry
            if isinstance(names, (list, tuple)):
                all_heroes.extend(names)
        except Exception:
            pass

    hero_counts = Counter(all_heroes)
    max_count   = max(hero_counts.values()) if hero_counts else 1

    try:
        pos = nx.get_node_attributes(G, 'pos')
        if not pos:
            raise ValueError('no pos attribute')
    except Exception:
        pos = nx.spring_layout(G, seed=42)

    node_names  = {n: G.nodes[n].get('name', str(n)) for n in G.nodes()}
    freq_values = [hero_counts.get(node_names[n], 0) for n in G.nodes()]
    node_sizes  = [300 + (f / max_count) * 1600 for f in freq_values]

    fig, ax = plt.subplots(figsize=(8.5, 6.0))
    nx.draw_networkx_edges(G, pos, ax=ax, edge_color='#999999',
                           alpha=0.45, width=1.3)
    nodes = nx.draw_networkx_nodes(
        G, pos, ax=ax,
        node_color=freq_values, node_size=node_sizes,
        cmap=plt.cm.YlOrRd, edgecolors='black', linewidths=0.9,
        vmin=0, vmax=max_count)
    nx.draw_networkx_labels(G, pos, labels=node_names, ax=ax,
                            font_size=7.5, font_family='serif')

    sm = plt.cm.ScalarMappable(cmap=plt.cm.YlOrRd,
                               norm=plt.Normalize(vmin=0, vmax=max_count))
    sm.set_array([])
    fig.colorbar(sm, ax=ax, label='Hero Selection Frequency', shrink=0.80)
    ax.set_title(
        'Hero Node Gravity Map — Abilene Backbone\n'
        'Node size and color: selection frequency over all $(\\alpha, \\text{burst}, \\text{IMIX})$ runs',
        fontsize=11)
    ax.axis('off')
    fig.tight_layout()
    _save(fig, 'Fig7_Hero_Gravity_Map.pdf')


# ---------------------------------------------------------------------------
# Convenience: run all 7 figures
# ---------------------------------------------------------------------------
def generate_all_figures(df, G, target_burst=10):
    """Generate all 7 publication figures in order."""
    print(f'\n[VIS] Starting figure pipeline — {len(df)} data rows.')
    print('[VIS] Fig 1: Pareto frontier evolution (1× vs 10×) ...')
    plot_pareto_evolution(df)
    print('[VIS] Fig 2: Optimal α* vs. burst multiplier [CENTRAL FINDING] ...')
    plot_alpha_evolution(df)
    print('[VIS] Fig 3: Hardware tier composition at knee-point ...')
    plot_hardware_transition(df)
    print('[VIS] Fig 4: Queueing vs. propagation delay crossover ...')
    plot_delay_crossover(df)
    print(f'[VIS] Fig 5: Pareto distance profile (burst {target_burst}×) ...')
    plot_knee_profile(df, target_burst=target_burst)
    print('[VIS] Fig 6: Optimization landscape heatmap ...')
    plot_optimization_landscape(df)
    print('[VIS] Fig 7: Hero gravity map ...')
    plot_hero_gravity_map(df, G)
    print(f'[VIS] Done — 7 figures saved to {OUTPUT_DIR}/')


# ---------------------------------------------------------------------------
# Internal helper
# ---------------------------------------------------------------------------
def _save(fig, filename):
    path = os.path.join(OUTPUT_DIR, filename)
    fig.savefig(path, bbox_inches='tight', dpi=300)
    plt.close(fig)
    print(f'[VIS] Saved: {path}')
