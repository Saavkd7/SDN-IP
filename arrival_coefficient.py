"""
arrival_coefficient.py
======================

Estimation of the squared coefficient of variation of the aggregate
arrival process at a network node, C^2[T] (a.k.a. ca2 or C_a^2), based
on the Queueing Network Analyzer (QNA) framework of Whitt (1983).

Theoretical foundation
----------------------
A hero node in our hybrid IP/SDN network acts as a single-server queue
(G/G/1) whose arrival process is the *superposition* of multiple
independent flows: its own baseline traffic plus all rescue flows it
absorbs upon link failures. QNA prescribes (Whitt 1983, Eq. 33):

    C^2[T]_agg = w * sum_i (lambda_i / sum_k lambda_k) * C^2[T]_i + (1 - w)

where

    w  = [ 1 + 4 * (1 - rho)^2 * (nu - 1) ]^(-1)               (Eq. 29)
    nu = [ sum_i p_i^2 ]^(-1)        with  p_i = lambda_i/Lambda  (Eq. 30)

Interpretation:
- nu is the "equivalent number of streams": nu = k when k flows have
  equal rate; nu < k as the flow heterogeneity grows.
- w is a hybrid weight that interpolates between the asymptotic method
  (w -> 1, accurate at low rho or many balanced streams) and the
  Poisson-equivalent (w -> 0, accurate when one stream dominates or
  rho is high).
- The result depends on (i) the number of superposed flows, (ii) their
  relative rates, and (iii) the utilisation rho.

Why this is preferable to the previous heuristic `ca = sigma / lambda`
---------------------------------------------------------------------
1. Dimensionality: the previous heuristic divided [bytes] by [packets/s],
   yielding [byte * s / pkt], which is NOT a dimensionless coefficient.
2. Lack of theoretical support: there was no queueing-theoretic
   justification for that quotient.
3. QNA's superposition formula is the canonical, peer-reviewed approach
   for multi-flow aggregation in general (non-Markov) queueing networks
   and is consistent with the Palm-Khinchine theorem (cf. Perez et al.
   2018, Sec. IV.B and Fig. 4, where C^2[T] of the aggregate is shown
   to stabilise as the number of superposed flows grows).

Per-flow assumption
-------------------
Since SNDLib traffic matrices provide *mean* demand values only (no
empirical variance), we assume each individual flow is Poissonian:
C^2[T]_i = 1.0 (default). This is the standard, conservative baseline
in queueing-network dimensioning. If empirical evidence of burstiness
becomes available, `ca2_per_flow` can be tuned upward (e.g., > 1 for
heavy-tailed flows).

References
----------
[1] Whitt, W. (1983). The Queueing Network Analyzer. Bell Sys. Tech. J.,
    Vol. 62, No. 9, pp. 2779-2815. (QNA original paper.)
[2] Perez et al. (2018). Fronthaul Network Modeling and Dimensioning
    Meeting Ultra-Low Latency Requirements for 5G. J. Opt. Commun.
    Netw., Vol. 10, No. 6. (Fig. 4: empirical validation of C^2[T]
    convergence under superposition.)
[3] Kingman, J. F. C. (1962). On queues in heavy traffic. J. Royal
    Stat. Soc. B, Vol. 24, No. 2, pp. 383-392.
"""

from typing import Dict, Iterable, List, Tuple

# Default: each individual flow is Poissonian (C^2[T]_i = 1.0).
DEFAULT_CA2_PER_FLOW = 1.0

# Stability cutoff (Kingman 1962 requires rho < 1; we cap at 0.99).
RHO_HARD_LIMIT = 0.99


def collect_node_flows(node,
                       cand_table: Dict[Tuple[int, int], List[int]],
                       node_traffic_pps: Dict[int, float],
                       edge_traffic_pps: Dict[Tuple[int, int], float]
                       ) -> List[float]:
    """
    Enumerate the rates [pps] of all independent flows superposed at `node`.

    A hero node receives:
    - Its own baseline traffic (node_traffic_pps[node]), if non-zero.
    - One rescue flow per protected failure (edge_traffic_pps[edge]),
      one entry per (u,v) in cand_table where `node` is a valid hero.

    Each rescue is treated as an independent flow contribution. This is
    consistent with the QNA model where superposed flows are assumed
    independent (Whitt 1983, Sec. 4.3).

    Returns
    -------
    list of float
        Rates of the superposed flows (pps). May be empty if the node
        absorbs no traffic at all.
    """
    flow_rates: List[float] = []

    base_lam = node_traffic_pps.get(node, 0.0)
    if base_lam > 0:
        flow_rates.append(base_lam)

    for (u, v), valid_heroes in cand_table.items():
        if node in valid_heroes:
            edge_key = tuple(sorted((u, v)))
            edge_load = edge_traffic_pps.get(edge_key, 0.0)
            if edge_load > 0:
                flow_rates.append(edge_load)

    return flow_rates


def compute_node_ca2(rho: float,
                     flow_rates: Iterable[float],
                     ca2_per_flow: float = DEFAULT_CA2_PER_FLOW
                     ) -> float:
    """
    Compute the aggregate C^2[T] at a node via QNA superposition.

    Formula (Whitt 1983, Eq. 33):
        C^2[T]_agg = w * ca2_asympt + (1 - w)
        ca2_asympt = sum_i p_i * C^2[T]_i      with p_i = lambda_i/Lambda
        w          = [1 + 4 (1-rho)^2 (nu - 1)]^(-1)
        nu         = [ sum_i p_i^2 ]^(-1)

    Parameters
    ----------
    rho : float
        Utilisation at the node, 0 <= rho < 1.
    flow_rates : iterable of float
        Rates [pps] of the superposed flows.
    ca2_per_flow : float, optional
        C^2[T] assumed for each individual flow (default 1.0, Poisson).

    Returns
    -------
    float
        Aggregate C^2[T] at the node. Returns ca2_per_flow as a safe
        fallback if the input is degenerate (no flows or zero total rate).
    """
    rates = [r for r in flow_rates if r > 0]
    total = sum(rates)

    # Degenerate case: no flows. Return Poisson baseline.
    if not rates or total <= 0:
        return ca2_per_flow

    # Single-flow case: no superposition; aggregate equals the input.
    if len(rates) == 1:
        return ca2_per_flow

    # Mixing proportions p_i (Whitt notation).
    p_props = [r / total for r in rates]

    # Equivalent number of streams nu = 1 / sum(p_i^2)  (Whitt Eq. 30).
    sum_p_sq = sum(p * p for p in p_props)
    if sum_p_sq <= 0:
        return ca2_per_flow
    nu = 1.0 / sum_p_sq

    # Hybrid weight w  (Whitt Eq. 29).
    rho_clip = max(0.0, min(rho, RHO_HARD_LIMIT))
    w_denom = 1.0 + 4.0 * ((1.0 - rho_clip) ** 2) * (nu - 1.0)
    w = 1.0 / w_denom if w_denom > 0 else 1.0

    # Asymptotic-method weighted sum (Whitt Eq. 31).
    # With ca2_per_flow constant, this collapses to ca2_per_flow itself.
    ca2_asymptotic = sum(p * ca2_per_flow for p in p_props)

    # Hybrid combination (Whitt Eq. 33).
    ca2_agg = w * ca2_asymptotic + (1.0 - w)

    # Numerical guard: C^2 must be non-negative.
    return max(ca2_agg, 0.0)


def compute_node_ca2_from_topology(node,
                                   cand_table: Dict,
                                   node_traffic_pps: Dict,
                                   edge_traffic_pps: Dict,
                                   rho: float,
                                   ca2_per_flow: float = DEFAULT_CA2_PER_FLOW
                                   ) -> float:
    """
    Convenience wrapper: collect the flows superposed at `node` from the
    topology + candidate table, then compute C^2[T] via QNA.

    See `collect_node_flows` and `compute_node_ca2` for details.
    """
    flows = collect_node_flows(node, cand_table,
                               node_traffic_pps, edge_traffic_pps)
    return compute_node_ca2(rho, flows, ca2_per_flow=ca2_per_flow)
