import networkx as nx
import os, json, logging, itertools
from green_models import NEC_PF5240, ZodiacFX, GreenNormalizer, HardwareFactory
from sndlib_loader import SNDLibXMLParser, IMIX_PROFILES, imix_effective_avg
from arrival_coefficient import compute_node_ca2_from_topology
import csv
import pandas as pd
import numpy as np
import random
import math

# EL ANCLA DE DETERMINISMO ABSOLUTO
random.seed(42)
np.random.seed(42)
os.environ['PYTHONHASHSEED'] = '42'

#==================================================================
# 1. UTILS & LOADING
# ==============================================================================
def get_config():
    """
    Loads configuration from config.json. Supported keys:
      - topology         : path to the SNDLib XML topology
      - dataset          : path to the traffic-matrix folder
    """
    defaults = {
        "topology": "Top/abilene.xml",
        "dataset": "Dataset/TestSet/Abilene",
    }
    if not os.path.exists('config.json'):
        return defaults
    try:
        with open('config.json', 'r') as f:
            cfg = json.load(f)
        # Merge with defaults so missing keys get safe values.
        for k, v in defaults.items():
            cfg.setdefault(k, v)
        return cfg
    except Exception:
        return defaults

def get_active_topology():
    config = get_config()
    filename = config.get('topology', 'abilene.xml')
    xml_filename = filename if filename.startswith('Top/') else f"Top/{filename}"
    return SNDLibXMLParser(xml_filename)

def get_active_dataset():
    config = get_config()
    dataset_name = config.get('dataset', 'Abilene')
    
    if dataset_name.startswith('~'):
        return os.path.expanduser(dataset_name)
    
    if dataset_name.startswith('/') or dataset_name.startswith('Dataset'):
        return dataset_name
    
    base_dir = "Dataset/TestSet"
    return os.path.join(base_dir, dataset_name)
    
def get_traffic_profile(loader, G, dataset_folder, burst_multiplier, imix_profile):
    """Load peak traffic, converting Mbps → pps via IMIX effective average (RFC 6985)."""
    eff = imix_effective_avg(imix_profile)
    if dataset_folder and os.path.isdir(dataset_folder):
        print(f"[OK] Detected Folder: {dataset_folder}. IMIX eff_avg={eff:.1f} B ...")
        raw_nodes, raw_edges = loader.get_peak_traffic_from_folder(
            G=G, folder_path=dataset_folder, imix_profile=imix_profile
        )
    else:
        print(f"[WARNING] No se encontró la carpeta: {dataset_folder}")
        print(f"[FALLBACK] Usando carga básica desde el archivo de topología.")
        raw_nodes, raw_edges = loader.calculate_full_network_load(G=G, imix_profile=imix_profile)

    adjusted_nodes = {n: t * burst_multiplier for n, t in raw_nodes.items()}
    adjusted_edges = {e: t * burst_multiplier for e, t in raw_edges.items()}
    return adjusted_nodes, adjusted_edges

def build_node_ca2_map(G, per_flow_ca2_map: dict, weight: str = 'delay') -> dict:
    """
    Pre-compute node-specific C²[T] from per-flow data.

    For each node n: mean C²[T] of O-D flows whose delay-shortest path
    traverses n.  Call once after computing per_flow_ca2_map; pass the
    result as per_node_ca2_map to avoid the global-mean fallback (BUG 2).
    """
    node_vals = {n: [] for n in G.nodes()}
    for (src, dst), ca2_val in per_flow_ca2_map.items():
        try:
            path = nx.shortest_path(G, src, dst, weight=weight)
            for n in path:
                node_vals[n].append(ca2_val)
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            pass
    return {n: (sum(v) / len(v) if v else 1.0) for n, v in node_vals.items()}

# ==============================================================================
# 3. SELECTION & GREEDY LOGIC
# ==============================================================================
def get_affected_destinations(G, u, v, weight_attr='delay'):
    affected = set()
    try:
        base_paths = nx.single_source_dijkstra_path(G, u, weight=weight_attr)
    except nx.NetworkXException:
        return affected

    for dest, path in base_paths.items():
        if dest != u and len(path) > 1:
            if path[1] == v:
                affected.add(dest)

    return affected

def build_failure_dict(G, weight_attr='delay'):
    failures = {}
    for (u, v) in G.edges():
        failures[(u, v)] = get_affected_destinations(G, u, v, weight_attr)
        failures[(v, u)] = get_affected_destinations(G, v, u, weight_attr)
    return failures

def get_valid_candidates(G, nodes_list, failures_dict, weight_attr='delay'):
    candidate_table = {}
    
    for (u, v), affected in failures_dict.items():
        valid_candidates = []
        edge_data = G.get_edge_data(u, v)
        if edge_data is not None: G.remove_edge(u, v)
            
        try:
            for c in nodes_list:
                if c == u: continue
                if not nx.has_path(G, source=u, target=c): continue
                    
                can_repair_all = True
                for d in affected:
                    if not nx.has_path(G, source=c, target=d):
                        can_repair_all = False
                        break 
                        
                if can_repair_all:
                    valid_candidates.append(c)
                    
            candidate_table[(u, v)] = valid_candidates
        finally:
            if edge_data is not None: G.add_edge(u, v, **edge_data)
            
    return candidate_table

def find_minimum_set(candidate_table, all_nodes):
    node_coverage = {n: set() for n in all_nodes}
    for fail, heroes in candidate_table.items():
        for h_node in heroes: node_coverage[h_node].add(fail)
    uncovered = set(candidate_table.keys())
    base_set = []
    while uncovered:
        best = max(all_nodes, key=lambda n: len(node_coverage[n] & uncovered))
        if len(node_coverage[best] & uncovered) == 0: return None
        base_set.append(best)
        uncovered -= node_coverage[best]
    res = [tuple(sorted(base_set))]
    others = [n for n in all_nodes if n not in base_set]
    for n in others: res.append(tuple(sorted(base_set + [n])))
    for pair in itertools.combinations(others, 2): res.append(tuple(sorted(base_set + list(pair))))
    return list(set(res))

# ==============================================================================
# 4. THE TRIBUNAL (MULTI-OBJECTIVE OPTIMIZATION)
# ==============================================================================
def get_pure_recovery_delay(G, placement_set, h_dict, cand_table,
                            node_traffic_pps, edge_traffic_pps,
                            hero_hw_map, eff_avg_bytes: float = 800.0,
                            per_flow_ca2_map=None, per_node_ca2_map=None):
    """
    Compute the recovery delay per failure using:
    - QNA superposition (Whitt 1983, Eq. 33) for C^2[T] at each hero.
    - Static C^2[S] per hardware class (cs_justification.py).
    - Allen-Cunneen G/G/1 MEAN queueing delay:
        E[W_q] = rho/(1-rho) * (C^2[T] + C^2[S])/2 * E[S]

    Returns (5-tuple):
      avg_honest_delay_ms    : prop + real Kingman [ms]; SLA scenarios contribute propagation only
      avg_kingman_ms         : avg real G/G/1 queueing [ms]; NaN when all scenarios violate SLA
      avg_p_delay_ms         : pure propagation delay [ms]
      sla_violation_rate     : fraction of failure scenarios where rho >= 0.99 (0.0–1.0)
      avg_q_kingman_us       : avg real G/G/1 queueing [µs]; NaN when all scenarios violate SLA
    """
    total_honest_delay = 0.0     # prop + real Kingman; 0 Kingman contribution for SLA scenarios
    total_p_delay      = 0.0
    sla_violations     = 0       # count of failure scenarios where best hero saturates
    kingman_q_us_sum   = 0.0     # sum of actual G/G/1 delay in µs (non-SLA scenarios only)
    kingman_count      = 0       # denominator for Kingman average
    evaluated_failures = 0
    
    for (u, v), affected in h_dict.items():
        if not affected: continue
        
        valid_heroes = [h for h in placement_set if h in cand_table.get((u, v), [])]
        if not valid_heroes: return float('inf'), float('inf'), float('inf')
        
        broken_link = tuple(sorted((u, v)))
        lost_traffic = edge_traffic_pps.get(broken_link, 0.0)
            
        best_hero_delay = float('inf')
        best_hero_p= float('inf')
        best_hero_q= float('inf')

        for h in valid_heroes:
            # 1. Propagación
            edge_data = G.get_edge_data(u, v)
            if edge_data: G.remove_edge(u, v)
            try:
                lengths = nx.single_source_dijkstra_path_length(G, h, weight='delay')
                tunnel=lengths.get(u,float('inf'))
                repair = sum(lengths.get(d, 100.0) for d in affected) / len(affected)
                prop_delay = tunnel + repair
            except nx.NetworkXNoPath: 
                prop_delay = float('inf')
            finally:
                if edge_data: G.add_edge(u, v, **edge_data)
            
            # 2. Sincronización con el Arquitecto (Hardware Inyectado por la IA)
            base_lam = node_traffic_pps.get(h, 0.0)
            
            # MAGIA: Leemos la decisión del optimizador
            hw_instance = hero_hw_map[h]
            hw_type = hw_instance.__class__.__name__
            # Layer-1-gated capacity: min(μ_sw, degree × PORT_BW / (eff_avg × 8))
            mu = hw_instance.effective_mu(G.degree(h), eff_avg_bytes)

            # 3. La Falla Real
            lam_post_fail = base_lam + lost_traffic
            rho = lam_post_fail / mu if mu > 0 else 0
            
            if 0 < rho < 0.99:
                # C^2[T]: QNA superposition (Whitt 1983, Eq. 33).
                ca2 = compute_node_ca2_from_topology(
                    h, cand_table, node_traffic_pps, edge_traffic_pps, rho,
                    per_flow_ca2_map=per_flow_ca2_map,
                    per_node_ca2_map=per_node_ca2_map
                )

                # Allen-Cunneen G/G/1 mean queueing delay.
                cs2_device = hw_instance.CS2
                es_seconds = 1.0 / mu
                wq_seconds = (rho / (1.0 - rho)) * ((ca2 + cs2_device) / 2.0) * es_seconds
                node_delay = (wq_seconds + es_seconds) * 1000.0
            else:
                node_delay = 1000.0 # SLA Explotó
            
            total_falla = prop_delay + node_delay
            if total_falla < best_hero_delay:
                best_hero_delay = total_falla
                best_hero_q=node_delay
                best_hero_p=prop_delay
                
        total_p_delay += best_hero_p
        if best_hero_q >= 999.0:                          # SLA violated: rho >= 0.99
            sla_violations += 1
            total_honest_delay += best_hero_p             # queueing undefined; propagation only
        else:
            kingman_q_us_sum += best_hero_q * 1000.0      # ms → µs
            kingman_count += 1
            total_honest_delay += best_hero_p + best_hero_q  # prop + real Kingman
        evaluated_failures += 1

    if evaluated_failures == 0:
        return float('inf'), float('nan'), float('inf'), 0.0, float('nan')

    sla_rate       = sla_violations / evaluated_failures
    avg_kingman_us = (kingman_q_us_sum / kingman_count)          if kingman_count > 0 else float('nan')
    avg_kingman_ms = (kingman_q_us_sum / kingman_count / 1000.0) if kingman_count > 0 else float('nan')
    return (total_honest_delay / evaluated_failures,   # prop + real Kingman (no 1000ms penalty)
            avg_kingman_ms,                             # honest Q delay [ms]; NaN if all SLA
            total_p_delay      / evaluated_failures,
            sla_rate,
            avg_kingman_us)

def best_green_placement(G, valid_sets, alpha, node_traffic_pps, edge_traffic_pps, h_dict, cand_table,
                         eff_avg_bytes: float = 800.0, per_flow_ca2_map=None, per_node_ca2_map=None):
    raw_results = []
    
    degrees = dict(G.degree()).values()
    max_degree = max(degrees) if degrees else 48
    MAX_POWER = GreenNormalizer.get_max_power(max_degree)
    MAX_DELAY_MS = GreenNormalizer.get_worst_delay_threshold() * 1000.0 

    for s in valid_sets:
        watts = 0.0
        current_hero_hw_map = {} 
        
        # --- ETAPA 1: EL ARQUITECTO ESPECULATIVO (Cálculo de E_falla Total) ---
        total_scenario_watts = 0.0
        
        for node in G.nodes():
            base_traffic = node_traffic_pps.get(node, 0.0)
            
            if node in s: # ES UN HÉROE
                possible_rescues = [edge_traffic_pps.get(tuple(sorted(fail)), 0.0) 
                                    for fail, heroes in cand_table.items() if node in heroes]
                worst_rescue_load = max(possible_rescues) if possible_rescues else 0.0
                lam_max_theoretical = base_traffic + worst_rescue_load
                
                viable_hardware = HardwareFactory.get_viable_devices(
                    lam_max_theoretical, G.degree(node), eff_avg_bytes, node)
                best_local_score = float('inf')
                best_hw = None

                for hw in viable_hardware:
                    hw_watts = (hw.get_base_power()
                                + hw.get_port_power(G.degree(node))
                                + hw.get_dynamic_power(lam_max_theoretical, G.degree(node), eff_avg_bytes))
                    mu = hw.effective_mu(G.degree(node), eff_avg_bytes)
                    rho = lam_max_theoretical / mu
                    
                    if rho >= 0.99: continue 
                    
                    # C^2[T]: QNA superposition (Whitt 1983, Eq. 33).
                    ca2 = compute_node_ca2_from_topology(
                        node, cand_table, node_traffic_pps, edge_traffic_pps, rho,
                        per_flow_ca2_map=per_flow_ca2_map,
                        per_node_ca2_map=per_node_ca2_map
                    )

                    # Allen-Cunneen G/G/1 mean sojourn time W = W_q + E[S].
                    cs2_device = hw.CS2
                    es_ms      = (1.0 / mu) * 1000.0
                    q_delay    = ((rho / (1.0 - rho))
                                  * ((ca2 + cs2_device) / 2.0)
                                  * es_ms) + es_ms
                    
                    norm_e = hw_watts / MAX_POWER
                    norm_d = min(q_delay / MAX_DELAY_MS, 1.0)
                    local_score = (alpha * norm_e) + ((1 - alpha) * norm_d)
                    
                    if local_score < best_local_score:
                        best_local_score = local_score
                        best_hw = hw
                
                # --- NUEVO: EL SALVAVIDAS FRENTE A COLAPSOS MASIVOS ---
                # Si el tráfico destruyó todas las opciones (rho > 0.99 en todo), best_hw seguirá siendo None.
                # En ese caso, forzamos a la IA a elegir el switch más potente para evitar el crash.
                if best_hw is None:
                    best_hw = HardwareFactory.get_device(lam_max_theoretical, G.degree(node), eff_avg_bytes, node)

                current_hero_hw_map[node] = best_hw
                total_scenario_watts += (best_hw.get_base_power()
                                         + best_hw.get_port_power(G.degree(node))
                                         + best_hw.get_dynamic_power(lam_max_theoretical, G.degree(node), eff_avg_bytes))

            else: # ES UN NODO PASIVO
                hw_pasivo = HardwareFactory.get_device(base_traffic, G.degree(node), eff_avg_bytes, node)
                energia_pasivo = (hw_pasivo.get_base_power()
                                  + hw_pasivo.get_port_power(G.degree(node))
                                  + hw_pasivo.get_dynamic_power(base_traffic, G.degree(node), eff_avg_bytes))
                total_scenario_watts += energia_pasivo
                
        # Guardamos la energía TOTAL de la red para este escenario
        watts = total_scenario_watts
                                                     
        # --- ETAPA 2: EL TRIBUNAL (Inyectando la decisión temporal) ---
        pure_delay, q_delay, p_delay, sla_rate, kingman_us = get_pure_recovery_delay(
            G, s, h_dict, cand_table, node_traffic_pps, edge_traffic_pps,
            current_hero_hw_map, eff_avg_bytes=eff_avg_bytes,
            per_flow_ca2_map=per_flow_ca2_map, per_node_ca2_map=per_node_ca2_map
        )

        raw_results.append({
            'set': s, 'watts': watts, 'delay': pure_delay,
            'q_delay': q_delay, 'p_delay': p_delay,
            'sla_rate': sla_rate, 'kingman_us': kingman_us,
            'hw_map': current_hero_hw_map
        })

    es, ds = [r['watts'] for r in raw_results], [r['delay'] for r in raw_results]
    min_e, max_e = min(es), max(es)
    min_d, max_d = min(ds), max(ds)
    e_range = (max_e - min_e) or 1.0
    d_range = (max_d - min_d) or 1.0

    best_score, winner = float('inf'), None
    for r in raw_results:
        norm_e = (r['watts'] - min_e) / e_range
        norm_d = (r['delay'] - min_d) / d_range
        
        score = (alpha * norm_e) + ((1 - alpha) * norm_d)
        
        r.update({'norm_e': norm_e, 'norm_d': norm_d, 'score': score})
        if score < best_score: 
            best_score, winner = score, r
        
    return (winner['set'], winner['watts'], winner['delay'],
            winner['q_delay'], winner['p_delay'],
            winner['sla_rate'], winner['kingman_us'],
            best_score, winner['hw_map'], raw_results)

#======================================================================================================================================================================================================
# Optimal Alpha Computation
#======================================================================================================================================================================================================
def calculate_optimal_alpha(G, valid_sets, node_traffic_pps, edge_traffic_pps, h_dict, cand_table,
                            eff_avg_bytes: float = 800.0, per_flow_ca2_map=None, per_node_ca2_map=None):
    print("\n[ANALYSIS] Calculating analytical Pareto Knee-Point (Optimal Alpha)...")
    alphas_to_test = np.linspace(0, 1, 31)
    raw_results = []
    
    for a in alphas_to_test:
        _, w_watts, w_delay, _, _, _, _, _, _, _ = best_green_placement(
            G, valid_sets, a, node_traffic_pps, edge_traffic_pps, h_dict, cand_table,
            eff_avg_bytes=eff_avg_bytes, per_flow_ca2_map=per_flow_ca2_map,
            per_node_ca2_map=per_node_ca2_map
        )
        raw_results.append({'alpha': a, 'watts': w_watts, 'delay': w_delay})
        
    e_vals = [r['watts'] for r in raw_results]
    d_vals = [r['delay'] for r in raw_results]
    
    e_min, e_max = min(e_vals), max(e_vals)
    d_min, d_max = min(d_vals), max(d_vals)
    
    e_range = (e_max - e_min) if (e_max - e_min) > 0 else 1.0
    d_range = (d_max - d_min) if (d_max - d_min) > 0 else 1.0

    best_alpha = None
    max_distance = -1.0
    
    for r in raw_results:
        e_norm = (r['watts'] - e_min) / e_range
        d_norm = (r['delay'] - d_min) / d_range
        
        distance = abs(e_norm + d_norm - 1.0) / math.sqrt(2)
        
        if distance > max_distance:
            max_distance = distance
            best_alpha = r['alpha']
            
    if best_alpha is None:
        raise ValueError("[CRITICAL] Pareto Optimization Failed.")
            
    print(f"[WINNER] Optimal Knee-Point Alpha analytically locked at: {best_alpha}")
    return best_alpha

#=======================================================================================================================================================================================================
# Exporting Data
#=======================================================================================================================================================================================================
def export_research_data_to_excel(G, valid_sets, loader, dataset_folder, h_dict, cand_table,
                                  per_flow_ca2_map=None, per_node_ca2_map=None):
    """
    Burst×IMIX Pareto sweep for the green hardware-aware SDN placement optimizer.

    Sweeps 5 traffic intensity levels × 3 RFC 6985 IMIX profiles:
      Burst levels   : 1×, 3×, 5×, 10×, 25× (peak-snapshot baseline)
      control_heavy  : eff_avg≈148B — ACK/DNS/control-plane dominated
      standard_imix  : eff_avg≈354B — canonical Internet Mix (RFC 6985 §6)
      bulk_heavy     : eff_avg≈1183B — CDN/streaming/bulk transfer

    5 bursts × 3 profiles × 31 alphas = 465 deterministic runs.
    C²[T] is IMIX-invariant and burst-invariant (Var/Mean² cancels linear
    scaling), so the empirical per-flow C²[T] map is shared across all runs.
    """
    BURST_MULTIPLIERS = [1, 3, 5, 10, 25]
    filename      = "Network_Optimization_Results.xlsx"
    alphas_to_test = np.linspace(0, 1, 31)

    total_runs = len(BURST_MULTIPLIERS) * len(IMIX_PROFILES) * len(alphas_to_test)
    print(f"\n[EXCEL ENGINE] Burst×IMIX Pareto sweep: {total_runs} deterministic runs "
          f"({len(BURST_MULTIPLIERS)} bursts × {len(IMIX_PROFILES)} profiles × {len(alphas_to_test)} alphas)")
    print(f"[DELAY MODEL] Allen-Cunneen G/G/1: E[W_q] = rho/(1-rho) × (C²[T]+C²[S])/2 × E[S]")
    print(f"[C²[S]] ZodiacFX=1.2, HP3800=0.05, NEC_PF5240=0.002 (cs_justification.py)")
    print(f"[C²[T]] Empirical, IMIX- and burst-invariant — shared across all configurations")
    for pname, prof in IMIX_PROFILES.items():
        print(f"  {pname:15s} eff_avg={imix_effective_avg(prof):.1f} B  [{prof['citation']}]")

    all_data = []

    for burst in BURST_MULTIPLIERS:
        print(f"\n[BURST] {burst}× traffic intensity ...")

        for profile_name, imix_profile in IMIX_PROFILES.items():
            eff_avg = imix_effective_avg(imix_profile)
            print(f"  > Profile: {profile_name}  (eff_avg={eff_avg:.1f} B) ...")

            node_traffic_pps, edge_traffic_pps = get_traffic_profile(
                loader, G, dataset_folder, burst, imix_profile
            )

            # Single pass: collect all alpha results (no redundant sweeps).
            profile_results = []
            for alpha in alphas_to_test:
                w_set, w_watts, w_delay, w_q_delay, w_p_delay, w_sla_rate, w_kingman_us, b_score, w_hw_map, _ = best_green_placement(
                    G, valid_sets, alpha, node_traffic_pps, edge_traffic_pps, h_dict, cand_table,
                    eff_avg_bytes=eff_avg, per_flow_ca2_map=per_flow_ca2_map,
                    per_node_ca2_map=per_node_ca2_map
                )
                profile_results.append({
                    'alpha': alpha, 'set': w_set, 'watts': w_watts, 'delay': w_delay,
                    'q_delay': w_q_delay, 'p_delay': w_p_delay,
                    'sla_rate': w_sla_rate, 'kingman_us': w_kingman_us,
                    'score': b_score, 'hw_map': w_hw_map
                })

            e_vals = [r['watts'] for r in profile_results]
            d_vals = [r['delay'] for r in profile_results]
            e_min, e_max = min(e_vals), max(e_vals)
            d_min, d_max = min(d_vals), max(d_vals)
            e_range = (e_max - e_min) or 1.0
            d_range = (d_max - d_min) or 1.0

            kp_alpha = max(
                profile_results,
                key=lambda r: abs((r['watts'] - e_min)/e_range + (r['delay'] - d_min)/d_range - 1.0)
            )['alpha']
            print(f"    [WINNER] Knee-point alpha: {kp_alpha:.2f}")

            for r in profile_results:
                alpha     = r['alpha']
                w_set     = r['set']
                w_watts   = r['watts']
                w_delay   = r['delay']
                w_q_delay    = r['q_delay']
                w_p_delay    = r['p_delay']
                w_sla_rate   = r['sla_rate']
                w_kingman_us = r['kingman_us']
                b_score      = r['score']
                w_hw_map     = r['hw_map']

                norm_e = (w_watts - e_min) / e_range
                norm_d = (w_delay - d_min) / d_range
                pareto_dist = abs(norm_e + norm_d - 1.0) / math.sqrt(2)

                h_nec, h_zod, p_nec, p_zod, h_hp, p_hp = 0, 0, 0, 0, 0, 0
                for n in G.nodes():
                    t = node_traffic_pps.get(n, 0.0)
                    if n in w_set:
                        hw_t = w_hw_map[n].__class__.__name__
                        if hw_t == "NEC_PF5240": h_nec += 1
                        elif hw_t == "HP3800":   h_hp  += 1
                        else:                    h_zod += 1
                    else:
                        hw_t = HardwareFactory.get_device(t, G.degree(n), eff_avg).__class__.__name__
                        if hw_t == "NEC_PF5240": p_nec += 1
                        elif hw_t == "HP3800":   p_hp  += 1
                        else:                    p_zod += 1

                winner_names = [G.nodes[nid].get('name', str(nid)) for nid in w_set]
                is_knee = "YES" if np.isclose(alpha, kp_alpha, atol=0.02) else "no"

                all_data.append({
                    'Burst_Multiplier':    burst,
                    'IMIX_Profile':        profile_name,
                    'IMIX_Eff_Avg_B':      round(eff_avg, 1),
                    'IMIX_Citation':       imix_profile['citation'],
                    'Alpha':               round(alpha, 2),
                    'Watts_Total':         round(w_watts, 2),
                    'Delay_ms':            round(w_delay, 4),
                    'Q_Delay_ms':          round(w_q_delay, 4),        # avg real G/G/1 queueing [ms]; NaN when all scenarios violate SLA
                    'P_Delay_ms':          round(w_p_delay, 4),
                    'SLA_Violation_Rate':  round(w_sla_rate, 4),       # fraction of failures where rho>=0.99
                    'Q_Delay_Kingman_us':  round(w_kingman_us, 4),     # actual G/G/1 delay [µs], rho<0.99 only
                    'Pareto_Distance':     round(pareto_dist, 4),
                    'Norm_Energy':         round(norm_e, 4),
                    'Norm_Delay':          round(norm_d, 4),
                    'Hybrid_Score':        round(b_score, 4),
                    'NEC_Heroes_Count':    h_nec,
                    'HP_Heroes_Count':     h_hp,
                    'Zodiac_Heroes_Count': h_zod,
                    'NEC_Passive_Count':   p_nec,
                    'HP_Passive_Count':    p_hp,
                    'Zodiac_Passive_Count':p_zod,
                    'WinnerSet_Names':     str(winner_names),
                    'Optimal_Alpha':       round(kp_alpha, 2),
                    'Is_Pareto_Knee':      is_knee,
                })

    df_master = pd.DataFrame(all_data)
    df_knee   = df_master[df_master['Is_Pareto_Knee'] == 'YES'].copy()

    df_breakdown = (
        df_knee
        .groupby(['Burst_Multiplier', 'IMIX_Profile', 'IMIX_Eff_Avg_B'], as_index=False)
        .agg(
            Q_Delay_ms    =('Q_Delay_ms',   'mean'),
            P_Delay_ms    =('P_Delay_ms',   'mean'),
            Total_Delay_ms=('Delay_ms',     'mean'),
            Watts_Total   =('Watts_Total',  'mean'),
            Optimal_Alpha =('Optimal_Alpha','mean'),
        )
    )
    df_breakdown['Q_Fraction_pct'] = (
        df_breakdown['Q_Delay_ms'] / df_breakdown['Total_Delay_ms'] * 100
    ).round(2)
    df_breakdown['P_Fraction_pct'] = (
        df_breakdown['P_Delay_ms'] / df_breakdown['Total_Delay_ms'] * 100
    ).round(2)

    df_pareto = df_master[['Burst_Multiplier', 'IMIX_Profile', 'IMIX_Eff_Avg_B', 'Alpha',
                            'Norm_Energy', 'Norm_Delay', 'Pareto_Distance',
                            'Watts_Total', 'Delay_ms', 'Optimal_Alpha',
                            'Is_Pareto_Knee']].copy()

    with pd.ExcelWriter(filename, engine='openpyxl') as writer:
        for burst in BURST_MULTIPLIERS:
            sheet_df = df_master[df_master['Burst_Multiplier'] == burst]
            sheet_df.to_excel(writer, sheet_name=f'burst_{burst}x', index=False)
        df_pareto.to_excel(   writer, sheet_name='Pareto_Frontiers',    index=False)
        df_breakdown.to_excel(writer, sheet_name='Delay_Breakdown_QvP', index=False)
        df_knee.to_excel(     writer, sheet_name='Knee_Point_Evolution', index=False)
        df_master.to_excel(   writer, sheet_name='Master_Data',         index=False)

    print(f"\n[SUCCESS] {filename}")
    print(f"  {total_runs} runs: {len(BURST_MULTIPLIERS)} bursts × "
          f"{len(IMIX_PROFILES)} profiles × {len(alphas_to_test)} alphas")
    sheets = " | ".join(f"burst_{b}x" for b in BURST_MULTIPLIERS)
    print(f"  Sheets: {sheets} | Pareto_Frontiers | Delay_Breakdown_QvP | Knee_Point_Evolution | Master_Data")
    return df_master

# ==============================================================================
# MAIN EXECUTION
# ==============================================================================
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format='%(message)s')

    loader = get_active_topology()

    BURST_MULTIPLIER = 1
    # Standard IMIX (RFC 6985 §6) as the canonical operating profile.
    # Full sensitivity sweep across all three IMIX profiles runs in export_research_data_to_excel.
    IMIX_PROFILE = IMIX_PROFILES['standard_imix']
    EFF_AVG      = imix_effective_avg(IMIX_PROFILE)   # shared by all capacity calls

    dataset_folder = get_active_dataset()
    G = loader.get_graph()

    if os.path.isdir(dataset_folder):
        print(f"\n[INFO] Scanning real traffic patterns from: {os.path.basename(dataset_folder)}")
        print(f"[IMIX] {IMIX_PROFILE['description']}  [{IMIX_PROFILE['citation']}]")
        print(f"[IMIX] effective_avg={EFF_AVG:.1f} B  →  Layer-1-gated capacity enforced")
        node_traffic_pps, edge_traffic_pps = get_traffic_profile(
            loader, G, dataset_folder, BURST_MULTIPLIER, IMIX_PROFILE
        )
        # C²[T] is IMIX-invariant (Var/Mean² cancels linear pkt-size scaling).
        per_flow_ca2_map = loader.compute_per_flow_ca2_from_dataset(
            G, dataset_folder, avg_packet_size_bytes=800
        )
    else:
        print("[WARNING] Traffic folder not found. Falling back to default.")
        node_traffic_pps, edge_traffic_pps = loader.calculate_full_network_load(
            G=G, imix_profile=IMIX_PROFILE
        )
        per_flow_ca2_map = {}

    h_dict = build_failure_dict(G)
    cand_table = get_valid_candidates(G, G.nodes(), h_dict)
    valid_sets = find_minimum_set(cand_table, G.nodes())

    per_node_ca2_map = build_node_ca2_map(G, per_flow_ca2_map)

    optimal_alpha = calculate_optimal_alpha(
        G, valid_sets, node_traffic_pps, edge_traffic_pps, h_dict, cand_table,
        eff_avg_bytes=EFF_AVG, per_flow_ca2_map=per_flow_ca2_map,
        per_node_ca2_map=per_node_ca2_map
    )

    w_set, w_watts, w_delay, w_q_delay, w_p_delay, w_sla_rate, w_kingman_us, b_score, w_hw_map, raw_results = best_green_placement(
        G, valid_sets, optimal_alpha, node_traffic_pps, edge_traffic_pps, h_dict, cand_table,
        eff_avg_bytes=EFF_AVG, per_flow_ca2_map=per_flow_ca2_map,
        per_node_ca2_map=per_node_ca2_map
    )

    h_nec, h_zodiac, h_hp, p_nec, p_zodiac, p_hp = 0, 0, 0, 0, 0, 0

    for node in w_set:
        hw_t = w_hw_map[node].__class__.__name__
        if hw_t == "NEC_PF5240": h_nec += 1
        elif hw_t == "HP3800":   h_hp  += 1
        else:                    h_zodiac += 1

    for n in G.nodes():
        if n not in w_set:
            traffic = node_traffic_pps.get(n, 0.0)
            hw_t = HardwareFactory.get_device(traffic, G.degree(n), EFF_AVG).__class__.__name__
            if hw_t == "NEC_PF5240": p_nec += 1
            elif hw_t == "HP3800":   p_hp  += 1
            else:                    p_zodiac += 1
            
    # w_watts ya es la red completa.
    total_network_power = w_watts 
    hero_names = [G.nodes[n].get('name', str(n)) for n in w_set]

    print("\n" + "="*60)
    print(f"   FINAL SIMULATION: PAR={BURST_MULTIPLIER}x | IMIX={IMIX_PROFILE['description']}")
    print("="*60)
    print(f" [★] OPTIMAL ALPHA    : {optimal_alpha} (Pareto Knee-Point)")
    print(f" [★] WINNER HERO SET  : {hero_names}") 
    print(f" [🛠] HERO HW MIX     : {h_nec} NEC, {h_hp} HP, {h_zodiac} Zodiac")  
    print(f" [📡] PASSIVE HW MIX  : {p_nec} NEC, {p_hp} HP, {p_zodiac} Zodiac")  
    print(f" [🌍] TOTAL NET POWER  : {total_network_power:.2f} Watts")
    print(f" [⏱] AVG RESP. DELAY  : {w_delay:.2f} ms")
    print(f" [⚖] ALPHA SCORE      : {b_score:.4f}")
    print("="*60 + "\n")

    export_research_data_to_excel(G, valid_sets, loader, dataset_folder, h_dict, cand_table,
                                  per_flow_ca2_map=per_flow_ca2_map,
                                  per_node_ca2_map=per_node_ca2_map)
