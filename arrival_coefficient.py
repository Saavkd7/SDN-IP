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
                       edge_traffic_pps: Dict[Tuple[int, int], float],
                       per_flow_ca2_map: Dict[Tuple[int, int], float] = None,
                       default_ca2: float = DEFAULT_CA2_PER_FLOW,
                       per_node_ca2_map: Dict = None
                       ) -> List[Tuple[float, float]]:
    """
    Enumerate the (rate, C^2[T]) pairs of all independent flows
    superposed at `node`.

    A hero node receives:
    - Its own baseline traffic (node_traffic_pps[node]), if non-zero.
    - One rescue flow per protected failure (edge_traffic_pps[edge]),
      one entry per (u,v) in cand_table where `node` is a valid hero.

    Each entry carries its own C^2[T]_i, taken from `per_flow_ca2_map`
    when available (empirical estimate from
    sndlib_loader.compute_per_flow_ca2_from_dataset) or `default_ca2`
    otherwise (Poisson baseline = 1.0).

    Parameters
    ----------
    node : int
        Hero node ID.
    cand_table : dict
        Candidate table: {(u, v): [valid_hero_nodes, ...]}.
    node_traffic_pps : dict
        Baseline node traffic [pps].
    edge_traffic_pps : dict
        Edge load [pps]; keys are sorted tuples.
    per_flow_ca2_map : dict, optional
        Empirical C^2[T]_i per directed O-D pair (u, v). Falls back to
        `default_ca2` for missing keys. When None, all flows use
        `default_ca2` (legacy Poisson behaviour).
    default_ca2 : float
        Fallback C^2[T]_i for flows not in `per_flow_ca2_map`.

    Returns
    -------
    list of (float, float)
        Pairs (rate_pps, ca2_per_flow) for each superposed flow.
    """
    per_flow_ca2_map = per_flow_ca2_map or {}
    flows: List[Tuple[float, float]] = []

    base_lam = node_traffic_pps.get(node, 0.0)
    if base_lam > 0:
        if per_node_ca2_map is not None and node in per_node_ca2_map:
            # Node-specific C²[T]: mean over flows whose SPF path traverses
            # this node (built once by build_node_ca2_map in MCS.py).
            base_ca2 = per_node_ca2_map[node]
        elif per_flow_ca2_map:
            # Fallback: global mean over all flows — imprecise but safe.
            vals = list(per_flow_ca2_map.values())
            base_ca2 = sum(vals) / len(vals)
        else:
            base_ca2 = default_ca2
        flows.append((base_lam, base_ca2))

    for (u, v), valid_heroes in cand_table.items():
        if node in valid_heroes:
            edge_key = tuple(sorted((u, v)))
            edge_load = edge_traffic_pps.get(edge_key, 0.0)
            if edge_load > 0:
                # Rescue flow C^2[T]_i: try (u, v) then (v, u) then default.
                # The O-D pair representing this rescued link is best
                # approximated by the directed demand on either endpoint.
                ca2_i = per_flow_ca2_map.get((u, v),
                          per_flow_ca2_map.get((v, u), default_ca2))
                flows.append((edge_load, ca2_i))

    return flows


def collect_node_flow_rates(node,
                            cand_table: Dict[Tuple[int, int], List[int]],
                            node_traffic_pps: Dict[int, float],
                            edge_traffic_pps: Dict[Tuple[int, int], float]
                            ) -> List[float]:
    """
    Legacy helper kept for backward compatibility: returns rates only.
    Prefer `collect_node_flows` (which carries per-flow C^2[T]).
    """
    pairs = collect_node_flows(node, cand_table,
                               node_traffic_pps, edge_traffic_pps)
    return [r for r, _ in pairs]


def compute_node_ca2(rho: float,
                     flows,
                     ca2_per_flow: float = DEFAULT_CA2_PER_FLOW
                     ) -> float:
    """
    Aggregate C^2[T] at a node via QNA superposition (Whitt 1983, Eq. 33).

    Formula:
        ca2_asympt = sum_i p_i * C^2[T]_i      with p_i = lambda_i/Lambda
        nu         = [ sum_i p_i^2 ]^(-1)                       (Eq. 30)
        w          = [1 + 4 (1-rho)^2 (nu - 1)]^(-1)            (Eq. 29)
        C^2[T]_agg = w * ca2_asympt + (1 - w)                   (Eq. 33)

    Parameters
    ----------
    rho : float
        Utilisation at the node, 0 <= rho < 1.
    flows : iterable
        Either:
        - a sequence of (rate_pps, ca2_per_flow) tuples (preferred:
          allows heterogeneous per-flow burstiness from the dataset), or
        - a sequence of plain rates [pps] (legacy: each flow uses the
          single `ca2_per_flow` scalar).
    ca2_per_flow : float
        Scalar C^2[T]_i used when `flows` contains plain rates.

    Returns
    -------
    float
        Aggregate C^2[T] at the node.
    """
    # Normalise input: accept both (rate, ca2_i) tuples and bare rates.
    pairs = []
    for f in flows:
        if isinstance(f, (tuple, list)):
            r, c = f
        else:
            r, c = f, ca2_per_flow
        if r > 0:
            pairs.append((r, c))

    total = sum(r for r, _ in pairs)

    # Degenerate cases.
    if not pairs or total <= 0:
        return ca2_per_flow
    if len(pairs) == 1:
        # Single flow: aggregate equals that flow's C^2[T]_i.
        return pairs[0][1]

    # Mixing proportions and equivalent stream count (Whitt Eq. 30).
    p_props = [r / total for r, _ in pairs]
    sum_p_sq = sum(p * p for p in p_props)
    if sum_p_sq <= 0:
        return ca2_per_flow
    nu = 1.0 / sum_p_sq

    # Hybrid weight w (Whitt Eq. 29).
    rho_clip = max(0.0, min(rho, RHO_HARD_LIMIT))
    w_denom = 1.0 + 4.0 * ((1.0 - rho_clip) ** 2) * (nu - 1.0)
    w = 1.0 / w_denom if w_denom > 0 else 1.0

    # Asymptotic-method weighted sum with HETEROGENEOUS C^2[T]_i
    # (Whitt Eq. 31). When per-flow C^2[T]_i differ, this term is no
    # longer a trivial constant: it captures the bias toward bursty
    # streams that carry larger fraction of the load.
    ca2_asymptotic = sum(p * c for p, (_, c) in zip(p_props, pairs))

    # Hybrid combination (Whitt Eq. 33).
    ca2_agg = w * ca2_asymptotic + (1.0 - w)
    return max(ca2_agg, 0.0)


def compute_node_ca2_from_topology(node,
                                   cand_table: Dict,
                                   node_traffic_pps: Dict,
                                   edge_traffic_pps: Dict,
                                   rho: float,
                                   per_flow_ca2_map: Dict = None,
                                   ca2_per_flow: float = DEFAULT_CA2_PER_FLOW,
                                   per_node_ca2_map: Dict = None
                                   ) -> float:
    """
    Convenience wrapper: collect the flows superposed at `node`, attach
    the empirical C^2[T]_i from `per_flow_ca2_map` (when provided), and
    compute the aggregate via Whitt 1983 Eq. (33).

    When `per_node_ca2_map` is provided (built by build_node_ca2_map in
    MCS.py), the baseline flow uses node-specific C²[T] instead of the
    global-network mean.  When None, falls back to legacy behaviour.
    """
    flows = collect_node_flows(node, cand_table,
                               node_traffic_pps, edge_traffic_pps,
                               per_flow_ca2_map=per_flow_ca2_map,
                               default_ca2=ca2_per_flow,
                               per_node_ca2_map=per_node_ca2_map)
    return compute_node_ca2(rho, flows, ca2_per_flow=ca2_per_flow)
