import networkx as nx
import os, json, logging, itertools
from green_models import NEC_PF5240, ZodiacFX, GreenNormalizer, HardwareFactory
from sndlib_loader import SNDLibXMLParser
from arrival_coefficient import compute_node_ca2_from_topology
from service_coefficient import compute_w_target_local, compute_cs2_max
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
      - sla_total_ms     : end-to-end URLLC SLA budget [ms] (default: 0.5)
      - sla_percentile   : percentile p for W_q^(p) (default: 0.99)
    """
    defaults = {
        "topology": "Top/abilene.xml",
        "dataset": "Dataset/TestSet/Abilene",
        "sla_total_ms": 0.5,
        "sla_percentile": 0.99,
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
    
def get_traffic_profile(loader, G, dataset_folder, burst_multiplier, avg_packet, sigma):
    if dataset_folder and os.path.isdir(dataset_folder):
        print(f"[OK] Detected Folder: {dataset_folder}. Parsing Starting XML FILES...")
        raw_nodes, raw_edges = loader.get_peak_traffic_from_folder(
            G=G, folder_path=dataset_folder, avg_packet_size_bytes=avg_packet, sigma=sigma
        )    
    else:
        print(f"[WARNING] No se encontró la carpeta: {dataset_folder}")
        print(f"[FALLBACK] Usando carga básica desde el archivo de topología.")
        raw_nodes, raw_edges = loader.calculate_full_network_load(G=G, avg_packet_size_bytes=avg_packet, sigma=sigma)
        
    adjusted_nodes = {n: traffic * burst_multiplier for n, traffic in raw_nodes.items()}
    adjusted_edges = {e: traffic * burst_multiplier for e, traffic in raw_edges.items()}
    
    return adjusted_nodes, adjusted_edges

# ==============================================================================
# 3. SELECTION & GREEDY LOGIC
# ==============================================================================
def get_affected_destinations(G, u, v, weight_attr='score'):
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

def build_failure_dict(G, weight_attr='score'):
    failures = {}
    for (u, v) in G.edges():
        failures[(u, v)] = get_affected_destinations(G, u, v, weight_attr)
        failures[(v, u)] = get_affected_destinations(G, v, u, weight_attr)
    return failures

def get_valid_candidates(G, nodes_list, failures_dict, weight_attr='score'):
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
                            node_traffic_pps, edge_traffic_pps, sigma,
                            hero_hw_map,
                            sla_total_ms=0.5, sla_percentile=0.99,
                            cs_zodiac=1.2,
                            per_flow_ca2_map=None):
    """
    Compute the recovery delay per failure, using:
    - QNA superposition (Whitt 1983) for the arrival coefficient C^2[T].
    - Inverted Perez Eq. (7) to derive C^2[S]_max (max tolerable service
      variability under URLLC SLA at percentile sla_percentile).
    - The percentile delay W_q^(p) of Perez Eq. (7) as the queueing
      contribution, rather than the mean (which is inadequate for URLLC).

    `sigma` is retained as a function argument for backward compatibility
    with the export pipeline but is NO LONGER used to compute C^2[T];
    it remains the burst parameter that shapes the traffic matrix in
    sndlib_loader.

    `cs_zodiac` is retained for backward compatibility but is no longer
    used as a free parameter: a hero's hardware is now evaluated against
    C^2[S]_max (compute_cs2_max). When the latter is negative, the SLA
    is unmet by construction and the node_delay is set to a large value.
    """
    total_delay = 0.0
    evaluated_failures = 0
    total_q_delay=0
    total_p_delay=0
    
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
            mu = hw_instance.get_capacity()
            
            # 3. La Falla Real
            lam_post_fail = base_lam + lost_traffic
            rho = lam_post_fail / mu if mu > 0 else 0
            
            if 0 < rho < 0.99:
                # C^2[T]: QNA superposition (Whitt 1983, Eq. 33), with
                # per-flow burstiness empirically estimated from the
                # dataset when available (per_flow_ca2_map).
                ca2 = compute_node_ca2_from_topology(
                    h, cand_table, node_traffic_pps, edge_traffic_pps, rho,
                    per_flow_ca2_map=per_flow_ca2_map
                )

                # Local SLA budget for the queue at this hero, in ms.
                w_target_ms = compute_w_target_local(sla_total_ms, prop_delay)

                # C^2[S]_max: inversion of Perez Eq. (7).
                cs2_max = compute_cs2_max(
                    w_target_ms=w_target_ms, rho=rho, mu_pps=mu,
                    ca2=ca2, percentile=sla_percentile
                )

                if cs2_max == float('-inf') or cs2_max < 0:
                    # Hero infeasible at this load/SLA: no real hardware
                    # can keep W_q^(p) under budget. Penalise heavily.
                    node_delay = 1000.0
                else:
                    # Effective C^2[S] used in W_q^(p) is capped at the
                    # derived tolerance: the switch *can*, in principle,
                    # be as variable as cs2_max and still meet the SLA.
                    cs2_eff = cs2_max if math.isfinite(cs2_max) else 0.0

                    # W_q^(p) — Perez Eq. (7), in seconds; convert to ms.
                    es_seconds = 1.0 / mu
                    log_factor = math.log(rho / (1.0 - sla_percentile))
                    if log_factor <= 0:
                        # Very-light-load regime: SLA met trivially.
                        wq_seconds = 0.0
                    else:
                        wq_seconds = (es_seconds
                                      * (1.0 / (1.0 - rho))
                                      * ((ca2 + cs2_eff) / 2.0)
                                      * log_factor)
                    node_delay = (wq_seconds + es_seconds) * 1000.0
            else:
                node_delay = 1000.0 # SLA Explotó
            
            total_falla = prop_delay + node_delay
            if total_falla < best_hero_delay:
                best_hero_delay = total_falla
                best_hero_q=node_delay
                best_hero_p=prop_delay
                
        total_delay += best_hero_delay
        total_q_delay += best_hero_q
        total_p_delay += best_hero_p
        evaluated_failures += 1
        
    if evaluated_failures == 0:
        return float('inf'), float('inf'), float('inf')
        
    return total_delay / evaluated_failures, total_q_delay/evaluated_failures, total_p_delay/evaluated_failures 

def best_green_placement(G, valid_sets, alpha, node_traffic_pps, edge_traffic_pps, h_dict, cand_table, sigma,
                         sla_total_ms=0.5, sla_percentile=0.99, cs_zodiac=1.2,
                         per_flow_ca2_map=None):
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
                
                viable_hardware = HardwareFactory.get_viable_devices(lam_max_theoretical, node)
                best_local_score = float('inf')
                best_hw = None
                
                for hw in viable_hardware:
                    # NUEVO: Base + Puertos Dinámicos + Tráfico Dinámico
                    hw_watts = hw.get_base_power() + hw.get_port_power(G.degree(node)) + hw.get_dynamic_power(lam_max_theoretical)
                    mu = hw.get_capacity()
                    rho = lam_max_theoretical / mu
                    
                    if rho >= 0.99: continue 
                    
                    # C^2[T]: QNA superposition (Whitt 1983, Eq. 33), with
                    # per-flow burstiness from the empirical dataset map.
                    ca2 = compute_node_ca2_from_topology(
                        node, cand_table, node_traffic_pps, edge_traffic_pps, rho,
                        per_flow_ca2_map=per_flow_ca2_map
                    )

                    # Worst-case (speculative) propagation budget is unknown at
                    # this stage; we use the full SLA as W_target, which is the
                    # most permissive assumption. The Tribunal stage refines
                    # this per-failure using the actual prop_delay.
                    cs2_max = compute_cs2_max(
                        w_target_ms=sla_total_ms, rho=rho, mu_pps=mu,
                        ca2=ca2, percentile=sla_percentile
                    )
                    cs2_eff = (cs2_max
                               if math.isfinite(cs2_max) and cs2_max >= 0
                               else 0.0)

                    # W_q^(p) — Perez Eq. (7).
                    log_factor = math.log(rho / (1.0 - sla_percentile)) if rho > 0 else 0.0
                    if log_factor <= 0:
                        q_delay = 0.0
                    else:
                        q_delay = (((rho / (1.0 - rho))
                                    * ((ca2 + cs2_eff) / 2.0)
                                    * (1.0 / mu)
                                    * log_factor) * 1000.0)
                    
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
                    best_hw = HardwareFactory.get_device(lam_max_theoretical, node)
                
                current_hero_hw_map[node] = best_hw
                total_scenario_watts += best_hw.get_base_power() + best_hw.get_port_power(G.degree(node)) + best_hw.get_dynamic_power(lam_max_theoretical)
                
            else: # ES UN NODO PASIVO (Ruido de fondo y fricción de transporte)
                hw_pasivo = HardwareFactory.get_device(base_traffic, node)
                energia_pasivo = hw_pasivo.get_base_power() + hw_pasivo.get_port_power(G.degree(node)) + hw_pasivo.get_dynamic_power(base_traffic)
                total_scenario_watts += energia_pasivo
                
        # Guardamos la energía TOTAL de la red para este escenario
        watts = total_scenario_watts
                                                     
        # --- ETAPA 2: EL TRIBUNAL (Inyectando la decisión temporal) ---
        pure_delay, q_delay, p_delay = get_pure_recovery_delay(
            G, s, h_dict, cand_table, node_traffic_pps, edge_traffic_pps, sigma,
            current_hero_hw_map,
            sla_total_ms=sla_total_ms, sla_percentile=sla_percentile,
            cs_zodiac=cs_zodiac,
            per_flow_ca2_map=per_flow_ca2_map
        )        
        
        raw_results.append({
            'set': s, 'watts': watts, 'delay': pure_delay, 
            'q_delay': q_delay, 'p_delay': p_delay, 'hw_map': current_hero_hw_map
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
        
    return winner['set'], winner['watts'], winner['delay'], winner['q_delay'], winner['p_delay'], best_score, winner['hw_map'], raw_results

#======================================================================================================================================================================================================
# Optimal Alpha Computation
#======================================================================================================================================================================================================
def calculate_optimal_alpha(G, valid_sets, node_traffic_pps, edge_traffic_pps, h_dict, cand_table, sigma,
                            sla_total_ms=0.5, sla_percentile=0.99, cs_zodiac=1.2,
                            per_flow_ca2_map=None):
    print("\n[ANALYSIS] Calculating analytical Pareto Knee-Point (Optimal Alpha)...")
    alphas_to_test = np.linspace(0, 1, 31)
    raw_results = []
    
    for a in alphas_to_test:
        _, w_watts, w_delay, _, _, _, _, _ = best_green_placement(
            G, valid_sets, a, node_traffic_pps, edge_traffic_pps, h_dict, cand_table, sigma,
            sla_total_ms=sla_total_ms, sla_percentile=sla_percentile, cs_zodiac=cs_zodiac,
            per_flow_ca2_map=per_flow_ca2_map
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
def export_research_data_to_excel(G, valid_sets, loader, dataset_folder, h_dict, cand_table, avg_packet=800,
                                  sla_total_ms=0.5, sla_percentile=0.99,
                                  per_flow_ca2_map=None):
    filename = "Network_Optimization_Results.xlsx"
    sigmas_to_test = [0, 100, 250, 500, 700]
    alphas_to_test = np.linspace(0, 1, 31)
    
    all_data = []
    summary_data = []
    pareto_distances_master = [] 
    cs_sensitivity_data=[]
    SENSITIVITY_MULTIPLIER = 0.08 
    
    print(f"\n[EXCEL ENGINE] Iniciando barrido masivo. Objetivo: {len(sigmas_to_test) * len(alphas_to_test)} simulaciones.")
    print(f"[SLA CONFIG] Target = {sla_total_ms} ms at p = {sla_percentile} (Perez et al. 2018)")

    print("[SENSITIVITY ANALYSIS] Ejecutando barrido de c_s para ZODIACFX...")
    fixed_sigma_for_cs_test=700
    cs_test_values=[0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0, 2.2, 2.4, 2.6, 2.8, 3.0]
    node_traffic_pps_sens, edge_traffic_pps_sens=get_traffic_profile(loader, G, dataset_folder, SENSITIVITY_MULTIPLIER, avg_packet, fixed_sigma_for_cs_test)
    
    for test_cs in cs_test_values:
        kp_alpha_cs = calculate_optimal_alpha(G,valid_sets, node_traffic_pps_sens,edge_traffic_pps_sens,h_dict,cand_table, fixed_sigma_for_cs_test,
                                              sla_total_ms=sla_total_ms, sla_percentile=sla_percentile, cs_zodiac=test_cs,
                                              per_flow_ca2_map=per_flow_ca2_map)
        
        w_set_cs, w_watts_cs, w_delay_cs, w_q_delay_cs, w_p_delay_cs, b_score_cs, w_hw_map_cs, _ = best_green_placement(
            G, valid_sets, kp_alpha_cs, node_traffic_pps_sens, edge_traffic_pps_sens, h_dict, cand_table, fixed_sigma_for_cs_test,
            sla_total_ms=sla_total_ms, sla_percentile=sla_percentile, cs_zodiac=test_cs,
            per_flow_ca2_map=per_flow_ca2_map)
            
        cs_sensitivity_data.append({
            'Zodiac_CS_Value': test_cs, 'Sigma_Fixed': fixed_sigma_for_cs_test,
            'Optimal_Alpha_Knee': round(kp_alpha_cs, 2),
            'WinnerSet_Names': str([G.nodes[n].get('name', str(n)) for n in w_set_cs]),
            'Total_Delay_ms': round(w_delay_cs, 2), 'Queue_Delay_ms': round(w_q_delay_cs, 2),
            'Prop_Delay_ms': round(w_p_delay_cs, 2), 'Hero_Watts': round(w_watts_cs, 2),
            'Hybrid_Score': round(b_score_cs, 4)
        })

    for sigma in sigmas_to_test:
        print(f" > Procesando Sigma: {sigma} ...")
        node_traffic_pps, edge_traffic_pps = get_traffic_profile(loader, G, dataset_folder, 1.0, avg_packet, sigma)
        
        temp_results = []
        for a in alphas_to_test:
            _, w_watts, w_delay, _, _, _, _, _ = best_green_placement(
                G, valid_sets, a, node_traffic_pps, edge_traffic_pps, h_dict, cand_table, sigma,
                sla_total_ms=sla_total_ms, sla_percentile=sla_percentile,
                per_flow_ca2_map=per_flow_ca2_map)
            temp_results.append({'watts': w_watts, 'delay': w_delay})
        
        e_vals = [r['watts'] for r in temp_results]
        d_vals = [r['delay'] for r in temp_results]
        e_min, e_max = min(e_vals), max(e_vals)
        d_min, d_max = min(d_vals), max(d_vals)
        e_range = (e_max - e_min) or 1.0
        d_range = (d_max - d_min) or 1.0

        kp_alpha = calculate_optimal_alpha(G, valid_sets, node_traffic_pps, edge_traffic_pps, h_dict, cand_table, sigma,
                                           sla_total_ms=sla_total_ms, sla_percentile=sla_percentile,
                                           per_flow_ca2_map=per_flow_ca2_map)
        
        for alpha in alphas_to_test:
            w_set, w_watts, w_delay, w_q_delay, w_p_delay, b_score, w_hw_map, _ = best_green_placement(
                G, valid_sets, alpha, node_traffic_pps, edge_traffic_pps, h_dict, cand_table, sigma,
                sla_total_ms=sla_total_ms, sla_percentile=sla_percentile,
                per_flow_ca2_map=per_flow_ca2_map
            )
            
            norm_e = (w_watts - e_min) / e_range
            norm_d = (w_delay - d_min) / d_range
            pareto_dist = abs(norm_e + norm_d - 1.0) / math.sqrt(2)
            
            passive_p = 0.0
            h_nec, h_zod, p_nec, p_zod, h_hp, p_hp = 0, 0, 0, 0, 0, 0

           # [!] AUDITORÍA CORREGIDA PARA NUEVOS MÉTODOS
            for n in G.nodes():
                t = node_traffic_pps.get(n, 0.0)
                if n in w_set:
                    hw_t = w_hw_map[n].__class__.__name__
                    if hw_t == "NEC_PF5240": h_nec += 1
                    elif hw_t == "HP3800": h_hp += 1
                    else: h_zod += 1
                else:
                    hw_inst = HardwareFactory.get_device(t)
                    hw_t = hw_inst.__class__.__name__
                    if hw_t == "NEC_PF5240": p_nec += 1
                    elif hw_t == "HP3800": p_hp += 1
                    else: p_zod += 1

            winner_names = [G.nodes[node_id].get('name', str(node_id)) for node_id in w_set]
            
            row = {
                'Sigma': sigma,
                'Alpha': round(alpha, 2),
                'Watts_Total': round(w_watts, 2), # <-- w_watts YA CONTIENE TODA LA RED
                'Delay_ms': round(w_delay, 2),
                'Pareto_Distance': round(pareto_dist, 4),
                'Hybrid_Score': round(b_score, 4),
                'NEC_Heros_Count': h_nec,
                'HP_Heroes_Count': h_hp,
                'Zodiac_Heros_Count': h_zod,
                'NEC_Passive_Count': p_nec,
                'HP_Passive_Count':p_hp,
                'Zodiac_Passive_Count': p_zod,
                'WinnerSet_Names': winner_names,
                'Is_Pareto_Knee': "YES" if np.isclose(alpha, kp_alpha, atol=0.02) else "no"
            }
            
            dist_row = {
                'Sigma': sigma,
                'Alpha': round(alpha, 2),
                'Norm_Energy': round(norm_e, 4),
                'Norm_Delay': round(norm_d, 4),
                'Distance_d': round(pareto_dist, 4),
                'Is_Optimal': row['Is_Pareto_Knee']
            }
            
            all_data.append(row)
            pareto_distances_master.append(dist_row)
            if row['Is_Pareto_Knee'] == "YES":
                summary_data.append(row)

    df_master = pd.DataFrame(all_data)
    df_summary = pd.DataFrame(summary_data)
    df_distances = pd.DataFrame(pareto_distances_master)
    
    with pd.ExcelWriter(filename, engine='openpyxl') as writer:
        pd.DataFrame(cs_sensitivity_data).to_excel(writer, sheet_name="CS_Sensitivity_Zodiac",index=False)
        for sigma in sigmas_to_test:
            df_master[df_master['Sigma'] == sigma].to_excel(writer, sheet_name=f"Sigma_{sigma}", index=False)     
        df_summary.to_excel(writer, sheet_name="Knee_Point_Evolution", index=False)
        df_distances.to_excel(writer, sheet_name="Pareto_Distances_Geometry", index=False) 
        df_master.to_excel(writer, sheet_name="Master_Data", index=False)

    print(f"\n[SUCCESS] Reporte generado con Tabla de Distancias: {filename}")
    return df_master

# ==============================================================================
# MAIN EXECUTION
# ==============================================================================
if __name__ == "__main__": 
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    
    # Load SLA parameters from config.json (with safe defaults).
    _cfg = get_config()
    SLA_TOTAL_MS   = float(_cfg.get('sla_total_ms', 0.5))
    SLA_PERCENTILE = float(_cfg.get('sla_percentile', 0.99))
    print(f"[CONFIG] URLLC SLA target = {SLA_TOTAL_MS} ms @ p = {SLA_PERCENTILE}")

    loader = get_active_topology() 
    
    BURST_MULTIPLIER = 1   
    SIGMA_FACTOR = 700     
    AVG_PACKET_SIZE = 800
    dataset_folder = get_active_dataset()
    G = loader.get_graph() 
    Z_CAP = ZodiacFX.MU * 0.95
    
    if os.path.isdir(dataset_folder):
        print(f"\n[INFO] Scanning real traffic patterns from: {os.path.basename(dataset_folder)}")
        node_traffic_pps, edge_traffic_pps = get_traffic_profile(
            loader, G, dataset_folder, BURST_MULTIPLIER, AVG_PACKET_SIZE, SIGMA_FACTOR
        )
        # Empirical per-flow burstiness from the full snapshot series.
        # Replaces the previous C^2[T]_i = 1.0 (Poisson) assumption.
        # See sndlib_loader.compute_per_flow_ca2_from_dataset for the
        # Var/Mean^2 estimator (Whitt 1983 + Tune & Roughan 2013).
        per_flow_ca2_map = loader.compute_per_flow_ca2_from_dataset(
            G, dataset_folder, avg_packet_size_bytes=AVG_PACKET_SIZE
        )
    else:
        print("[WARNING] Traffic folder not found. Falling back to default.")
        node_traffic_pps, edge_traffic_pps = loader.calculate_full_network_load(G=G, avg_packet_size_bytes=AVG_PACKET_SIZE, sigma=SIGMA_FACTOR)
        per_flow_ca2_map = {}  # No dataset -> Poisson fallback per-flow.
        
    h_dict = build_failure_dict(G)
    cand_table = get_valid_candidates(G, G.nodes(), h_dict)
    valid_sets = find_minimum_set(cand_table, G.nodes())

    optimal_alpha = calculate_optimal_alpha(
        G, valid_sets, node_traffic_pps, edge_traffic_pps, h_dict, cand_table, SIGMA_FACTOR,
        sla_total_ms=SLA_TOTAL_MS, sla_percentile=SLA_PERCENTILE,
        per_flow_ca2_map=per_flow_ca2_map
    )

    w_set, w_watts, w_delay, w_q_delay, w_p_delay, b_score, w_hw_map, raw_results = best_green_placement(
        G, valid_sets, optimal_alpha, node_traffic_pps, edge_traffic_pps, h_dict, cand_table, SIGMA_FACTOR,
        sla_total_ms=SLA_TOTAL_MS, sla_percentile=SLA_PERCENTILE,
        per_flow_ca2_map=per_flow_ca2_map
    )    
    
    h_nec, h_zodiac, h_hp, p_nec, p_zodiac, p_hp, passive_power = 0, 0, 0, 0, 0, 0, 0.0
    
    # AUDITORÍA FINAL
    for node in w_set:
        hw_t = w_hw_map[node].__class__.__name__
        if hw_t == "NEC_PF5240": h_nec += 1
        elif hw_t == "HP3800": h_hp += 1
        else: h_zodiac += 1
        
    for n in G.nodes():
        if n not in w_set:
            traffic = node_traffic_pps.get(n, 0.0)
            hw_inst = HardwareFactory.get_device(traffic)
            hw_t = hw_inst.__class__.__name__
            if hw_t == "NEC_PF5240": p_nec += 1
            elif hw_t == "HP3800": p_hp += 1
            else: p_zodiac += 1
            
    # w_watts ya es la red completa.
    total_network_power = w_watts 
    hero_names = [G.nodes[n].get('name', str(n)) for n in w_set]

    print("\n" + "="*60)
    print(f"   FINAL SIMULATION: PAR={BURST_MULTIPLIER}x | SIGMA={SIGMA_FACTOR}")
    print("="*60)
    print(f" [★] OPTIMAL ALPHA    : {optimal_alpha} (Pareto Knee-Point)")
    print(f" [★] WINNER HERO SET  : {hero_names}") 
    print(f" [🛠] HERO HW MIX     : {h_nec} NEC, {h_hp} HP, {h_zodiac} Zodiac")  
    print(f" [📡] PASSIVE HW MIX  : {p_nec} NEC, {p_hp} HP, {p_zodiac} Zodiac")  
    print(f" [🌍] TOTAL NET POWER  : {total_network_power:.2f} Watts")
    print(f" [⏱] AVG RESP. DELAY  : {w_delay:.2f} ms")
    print(f" [⚖] ALPHA SCORE      : {b_score:.4f}")
    print("="*60 + "\n")

    export_research_data_to_excel(G, valid_sets, loader, dataset_folder, h_dict, cand_table, AVG_PACKET_SIZE,
                                  sla_total_ms=SLA_TOTAL_MS, sla_percentile=SLA_PERCENTILE,
                                  per_flow_ca2_map=per_flow_ca2_map)
