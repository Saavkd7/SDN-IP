import xml.etree.ElementTree as ET
import networkx as nx
import logging
import math
import os
import glob

# ===========================================================================
# IMIX Traffic Profiles  (RFC 6985 — Internet Mix)
# ===========================================================================
# Backbone traffic is empirically bimodal (CAIDA/MAWI measurements):
#   ~50% packets < 100 B (ACKs, DNS, control plane)
#   ~40% packets > 1400 B (bulk TCP, video streaming)
# A Gaussian model around 800 B misrepresents this distribution.
# IMIX profiles define standardised packet-size mixes used in network
# benchmarking (RFC 6985) and provide deterministic bps → pps conversion
# — no Gaussian sampling, fully reproducible results.
#
# Effective average (packet-weighted):
#   eff_avg = Σ(weight_i × size_i) / Σ(weight_i)
#
# Mathematical invariance: C²[T] = Var[λ]/E[λ]² is invariant under
# linear scaling of λ (λ = demand_bps / (eff_avg × 8)), so the empirical
# per-flow C²[T] does not depend on which IMIX profile is used.
# Only λ magnitude (and thus ρ) changes across profiles.
# ===========================================================================

IMIX_PROFILES = {
    'control_heavy': {
        'sizes':   [64,  570],
        'weights': [10,    2],
        'description': 'Control-plane dominated: 10×64B ACK/DNS + 2×570B mixed',
        'citation': 'RFC 6985 §5, small-packet variant',
    },
    'standard_imix': {
        'sizes':   [64,  570, 1518],
        'weights': [ 7,    4,    1],
        'description': 'Standard Internet Mix: 7×64B + 4×570B + 1×1518B',
        'citation': 'RFC 6985 §6',
    },
    'bulk_heavy': {
        'sizes':   [ 64,  570, 1518],
        'weights': [  1,    2,    7],
        'description': 'Bulk-transfer dominated: 1×64B + 2×570B + 7×1518B (CDN/streaming)',
        'citation': 'RFC 6985 §5, large-packet variant',
    },
}


def imix_effective_avg(profile: dict) -> float:
    """Packet-weighted mean packet size [bytes] for an IMIX profile (RFC 6985).

    eff_avg = Σ(weight_i × size_i) / Σ(weight_i)

    control_heavy → 148.3 B  |  standard_imix → 353.8 B  |  bulk_heavy → 1183.0 B
    """
    total_weight = sum(profile['weights'])
    return sum(s * w for s, w in zip(profile['sizes'], profile['weights'])) / total_weight


class SNDLibXMLParser:
    def __init__(self, xml_file):
        self.xml_file = xml_file
        self.PROPAGATION_SPEED_KM_MS = 200.0
        self.str_to_int = {}
        self.ns = {'snd': 'http://sndlib.zib.de/network'}

    def _calculate_distance_km(self, coord1, coord2):
        lon1, lat1 = map(math.radians, coord1)
        lon2, lat2 = map(math.radians, coord2)

        dlon = lon2 - lon1
        dlat = lat2 - lat1

        a = math.sin(dlat/2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon/2)**2
        c = 2 * math.asin(math.sqrt(a))
        r = 6371  
        return c * r

    def get_graph(self):
        try:
            tree = ET.parse(self.xml_file)
            root = tree.getroot()
        except (ET.ParseError, FileNotFoundError) as e:
            logging.error(f"Error crítico al cargar la topología XML: {e}")
            raise

        G = nx.Graph()
        node_coords = {}
        
        nodes_xml = root.findall('.//snd:node', self.ns)
        if not nodes_xml:
            logging.warning("Nodes NOT FOUND. Verify the namespace or XML structure.")

        for i, node in enumerate(nodes_xml, start=1):
            node_id_str = node.get('id')
            if not node_id_str:
                logging.warning("Removing a node because it doesn't contain an 'ID'")
                continue
            
            name_elem = node.find('snd:name', self.ns)
            real_name = name_elem.text if name_elem is not None else node_id_str
            
            x, y = 0.0, 0.0
            coords = node.find('snd:coordinates', self.ns)
            
            if coords is not None:
                try:
                    x_str = next(child.text for child in coords if 'x' in child.tag)
                    y_str = next(child.text for child in coords if 'y' in child.tag)
                    x, y = float(x_str), float(y_str)
                except StopIteration:
                    logging.warning(f"Cooordinates (x/y) NO FOUND for the node '{node_id_str}'. Forcing pos a (0.0, 0.0).")
                except ValueError:
                    logging.warning(f"Numeric format corrupted in the coordinates node '{node_id_str}'. Forcing pos a (0.0, 0.0).")
            else:
                logging.warning(f"Label <coordinates> not present for the node '{node_id_str}'. Forcing pos a (0.0, 0.0).")
            
            self.str_to_int[node_id_str] = i 
            node_coords[node_id_str] = (x, y)
            G.add_node(i, name=real_name, label=node_id_str, pos=(x, y))

        links_xml = root.findall('.//snd:link', self.ns)
        for link in links_xml:
            s_elem = link.find('snd:source', self.ns)
            t_elem = link.find('snd:target', self.ns)
            
            if s_elem is None or t_elem is None:
                continue
                
            s_str, t_str = s_elem.text, t_elem.text
            
            if s_str in self.str_to_int and t_str in self.str_to_int:
                u = self.str_to_int[s_str]
                v = self.str_to_int[t_str]
                
                dist_km = self._calculate_distance_km(node_coords[s_str], node_coords[t_str])
                delay_ms = max(0.1, dist_km / max(self.PROPAGATION_SPEED_KM_MS, 0.0001))
                G.add_edge(u, v, delay=delay_ms, distance_km=dist_km)

        original_nodes = set(G.nodes())
        original_edges = set(G.edges())

        G = nx.k_core(G, k=2).copy()

        pruned_nodes = original_nodes - set(G.nodes())
        pruned_edges = original_edges - set(G.edges())

        if pruned_nodes or pruned_edges:
            logging.info(f"Toplogy cleaning (k-core=2) RUN:")
            logging.info(f" -> Removed Nodes ({len(pruned_nodes)}): {list(pruned_nodes)}")
            logging.info(f" -> Removed Links ({len(pruned_edges)}): {list(pruned_edges)}")

        return G
    
    def calculate_full_network_load(self, G, traffic_file_path=None, imix_profile=None, avg_packet_size_bytes=800):
        """Convert OD demands (Mbps) to pps using a deterministic IMIX effective average.

        Parameters
        ----------
        imix_profile : dict or None
            One of the IMIX_PROFILES entries.  When provided, uses
            imix_effective_avg(profile) as the packet size — deterministic,
            no random sampling.  Falls back to avg_packet_size_bytes if None.
        """
        target_file = traffic_file_path if traffic_file_path else self.xml_file
        if not os.path.exists(target_file):
            logging.error(f"[LOADER] Archivo de tráfico ausente: {target_file}")
            return {}, {}

        pkt_size = (imix_effective_avg(imix_profile)
                    if imix_profile is not None
                    else float(avg_packet_size_bytes))
        logging.info(f"[LOADER] simulating SPF upon: {os.path.basename(target_file)} | "
                     f"pkt_size={pkt_size:.1f} B "
                     f"({'IMIX:' + imix_profile.get('citation','') if imix_profile else 'fixed'})")

        try:
            tree = ET.parse(target_file)
            root = tree.getroot()
        except (ET.ParseError, FileNotFoundError) as e:
            logging.error(f"[LOADER] Fail by parsing XML demands: {e}")
            return {}, {}
            
        # EXTRACCIÓN DETERMINISTA DE UNIDADES (SNDLib Protocol)
        unit_elem = root.find('.//snd:meta/snd:unit', self.ns)
        unit_str = unit_elem.text.strip().upper() if unit_elem is not None else "MBITPERSEC"
        
        # Mapeo universal a bits por segundo (bps)
        unit_multipliers = {
            "BITPERSEC": 1.0,
            "KBITPERSEC": 1_000.0,
            "MBITPERSEC": 1_000_000.0,
            "GBITPERSEC": 1_000_000_000.0
        }
        bps_multiplier = unit_multipliers.get(unit_str, 1_000_000.0)

        node_lambda = {n: 0.0 for n in G.nodes()}
        edge_lambda = {tuple(sorted((u, v))): 0.0 for u, v in G.edges()}
        
        demands = root.findall('.//snd:demand', self.ns)
        flows_routed = 0
        
        for demand in demands:
            src_elem = demand.find('snd:source', self.ns)
            dst_elem = demand.find('snd:target', self.ns)
            val_elem = demand.find('snd:demandValue', self.ns)
            
            if src_elem is None or dst_elem is None or val_elem is None:
                continue

            src_str, dst_str = src_elem.text, dst_elem.text
            raw_demand_val = float(val_elem.text)

            if raw_demand_val <= 0.0:
                continue

            if src_str not in self.str_to_int or dst_str not in self.str_to_int:
                continue
                
            u = self.str_to_int[src_str]
            v = self.str_to_int[dst_str]
            
            if u not in G or v not in G:
                continue

            # Deterministic bps → pps via IMIX effective average (RFC 6985).
            pps = (raw_demand_val * bps_multiplier) / (pkt_size * 8.0)
            
            try:
                path = nx.shortest_path(G, source=u, target=v, weight='delay')
                
                for node_in_path in path:
                    node_lambda[node_in_path] += pps
                    
                for i in range(len(path) - 1):
                    link = tuple(sorted((path[i], path[i+1])))
                    if link in edge_lambda:
                        edge_lambda[link] += pps
                        
                flows_routed += 1
                
            except nx.NetworkXNoPath:
                logging.debug(f"NO ROUTE between {src_str} and {dst_str}. Discarding flow")
                
        if flows_routed == 0:
            logging.error("[LOADER] Zero routed flows. Verify the nodes in the XML FILE")
            return node_lambda, edge_lambda
            
        max_load = max(node_lambda.values()) if node_lambda else 0
        avg_load = sum(node_lambda.values()) / len(node_lambda) if node_lambda else 0
        logging.info(f" [LOADER] ROUTED {flows_routed} flows. Max Node load: {max_load:.0f} PPS. AVG: {avg_load:.0f} PPS")
        
        return node_lambda, edge_lambda 
       
    def get_peak_traffic_from_folder(self, G, folder_path, imix_profile=None, avg_packet_size_bytes=800):
        """
        Traffic load from the single most-loaded snapshot in `folder_path`.

        The previous implementation took componentwise maxima across all
        snapshots, producing a chimera traffic state (peak of node A from
        snapshot T1, peak of node B from T2, etc.) that never occurred
        simultaneously and violates flow conservation.

        This version selects the snapshot that maximises total edge load
        (sum of all edge pps) — a physically coherent traffic state that
        represents the network's worst observed operating point.  All node
        and edge values are drawn from the same snapshot, preserving the
        flow-conservation relationships of that instant.
        """
        search_pattern = os.path.join(folder_path, "*.xml")
        files = glob.glob(search_pattern)

        if not files:
            logging.error(f"EMPTY DIRECTORY TRAFFIC: {folder_path}")
            logging.warning("Running FallBack: Calculating From the Topology file.")
            return self.calculate_full_network_load(G, self.xml_file, imix_profile, avg_packet_size_bytes)

        logging.info(f"Processing {len(files)} snapshots — selecting peak-load snapshot ...")

        best_node_lambda = None
        best_edge_lambda = None
        best_total_load  = -1.0
        best_file        = None

        for i, file_path in enumerate(files):
            curr_nodes, curr_edges = self.calculate_full_network_load(
                G, file_path, imix_profile, avg_packet_size_bytes
            )
            total_load = sum(curr_edges.values())

            if total_load > best_total_load:
                best_total_load  = total_load
                best_node_lambda = curr_nodes
                best_edge_lambda = curr_edges
                best_file        = file_path

            if i % 5 == 0 and i > 0:
                logging.info(f"   > Processed {i}/{len(files)} snapshots ...")

        logging.info(f"--- PEAK SNAPSHOT: {os.path.basename(best_file)} ---")
        logging.info(f"    Total edge load: {best_total_load:.0f} PPS (coherent traffic state)")

        top_nodes = sorted(best_node_lambda.items(), key=lambda x: x[1], reverse=True)[:3]
        top_edges = sorted(best_edge_lambda.items(), key=lambda x: x[1], reverse=True)[:3]

        logging.info("Nodes with highest load in peak snapshot:")
        for node, pps in top_nodes:
            logging.info(f"   -> Node {node}: {pps:.0f} PPS")
        logging.info("Links with highest load in peak snapshot:")
        for edge, pps in top_edges:
            logging.info(f"   -> Link {edge}: {pps:.0f} PPS")

        return best_node_lambda, best_edge_lambda

    # =========================================================================
    # PER-FLOW BURSTINESS ESTIMATION (Whitt 1983 + Tune & Roughan 2013)
    # -------------------------------------------------------------------------
    # Computes the empirical squared coefficient of variation
    #     C^2[T]_i = Var(lambda_i) / Mean(lambda_i)^2
    # for each origin-destination pair, using the temporal dispersion of
    # demand snapshots in the dataset folder. This replaces the previous
    # Poisson assumption (C^2[T]_i = 1.0) with a data-driven estimate.
    #
    # Caveats (documented for Q1 honesty):
    # - Each XML snapshot represents a *window-averaged* demand (typically
    #   5-15 min for Abilene, cf. Tune & Roughan 2013). The variance
    #   computed here therefore reflects INTER-SNAPSHOT burstiness, not
    #   sub-window inter-arrival variability. This is the standard
    #   operational proxy when only aggregated TMs are available.
    # - Pairs with fewer than `min_samples` observations or with mean
    #   demand below `eps_pps` are excluded from the per-flow map and
    #   fall back to the global default during aggregation.
    # =========================================================================
    def compute_per_flow_ca2_from_dataset(self, G, folder_path,
                                          avg_packet_size_bytes=800,
                                          min_samples=5,
                                          eps_pps=1.0,
                                          ca2_fallback=1.0):
        """
        Estimate the per-flow squared coefficient of variation C^2[T]_i
        from the temporal series of demand snapshots in `folder_path`.

        Parameters
        ----------
        G : networkx.Graph
            Pruned topology graph (after k-core cleaning).
        folder_path : str
            Directory containing SNDLib XML snapshots (the traffic dataset).
        avg_packet_size_bytes : float
            Mean packet size used for the bps->pps conversion.
        min_samples : int
            Minimum number of snapshots required to trust the empirical
            variance of a flow. Pairs with fewer observations fall back
            to `ca2_fallback`.
        eps_pps : float
            Floor on the mean demand; pairs whose mean is below this
            value are excluded (avoids numerical blow-up of Var/Mean^2).
        ca2_fallback : float
            Default C^2[T]_i to use when a pair has insufficient data
            (Poisson baseline = 1.0).

        Returns
        -------
        dict
            Mapping (u, v) -> C^2[T]_i, where (u, v) is the directed
            origin-destination pair in integer node IDs (consistent with
            self.str_to_int). Both directions are stored independently.

        Notes
        -----
        - The aggregated C^2[T] at a hero is computed downstream via
          arrival_coefficient.compute_node_ca2 (Whitt 1983, Eq. 33).
        - If `folder_path` is empty, returns an empty dict; the caller
          should then use the default Poisson assumption.
        """
        search_pattern = os.path.join(folder_path, "*.xml")
        files = sorted(glob.glob(search_pattern))

        if not files:
            logging.warning(f"[CA2] No snapshots in {folder_path}; "
                            f"per-flow C^2[T] cannot be estimated.")
            return {}

        logging.info(f"[CA2] Estimating per-flow C^2[T] from "
                     f"{len(files)} snapshots in {os.path.basename(folder_path)}.")

        # Accumulate the temporal series of demand pps for each O-D pair.
        # Key: (u_int, v_int) directed pair. Value: list of pps observations.
        flow_series = {}

        for file_path in files:
            try:
                tree = ET.parse(file_path)
                root = tree.getroot()
            except (ET.ParseError, FileNotFoundError) as e:
                logging.warning(f"[CA2] Skipping snapshot {file_path}: {e}")
                continue

            unit_elem = root.find('.//snd:meta/snd:unit', self.ns)
            unit_str = (unit_elem.text.strip().upper()
                        if unit_elem is not None else "MBITPERSEC")
            unit_multipliers = {
                "BITPERSEC": 1.0,
                "KBITPERSEC": 1_000.0,
                "MBITPERSEC": 1_000_000.0,
                "GBITPERSEC": 1_000_000_000.0,
            }
            bps_multiplier = unit_multipliers.get(unit_str, 1_000_000.0)

            for demand in root.findall('.//snd:demand', self.ns):
                src_elem = demand.find('snd:source', self.ns)
                dst_elem = demand.find('snd:target', self.ns)
                val_elem = demand.find('snd:demandValue', self.ns)
                if src_elem is None or dst_elem is None or val_elem is None:
                    continue
                src_str, dst_str = src_elem.text, dst_elem.text
                if (src_str not in self.str_to_int
                        or dst_str not in self.str_to_int):
                    continue
                u = self.str_to_int[src_str]
                v = self.str_to_int[dst_str]
                if u not in G or v not in G:
                    continue
                try:
                    raw = float(val_elem.text)
                except (TypeError, ValueError):
                    continue
                if raw <= 0.0:
                    continue
                # C²[T] = Var[λ]/E[λ]² is invariant under linear scaling of λ,
                # so the choice of packet size cancels in the ratio.
                # We use a fixed canonical value (800 B) for log clarity;
                # switching to any IMIX eff_avg gives identical C²[T] results.
                pps = (raw * bps_multiplier) / (avg_packet_size_bytes * 8.0)
                key = (u, v)
                flow_series.setdefault(key, []).append(pps)

        if not flow_series:
            logging.warning("[CA2] No usable demands in dataset; "
                            "per-flow C^2[T] map is empty.")
            return {}

        # Compute empirical Var/Mean^2 per pair with the documented guards.
        per_flow_ca2 = {}
        n_used, n_skipped_few, n_skipped_zero = 0, 0, 0
        for key, series in flow_series.items():
            if len(series) < min_samples:
                n_skipped_few += 1
                continue
            mean = sum(series) / len(series)
            if mean < eps_pps:
                n_skipped_zero += 1
                continue
            # Sample variance (N-1 denominator) is the unbiased estimator.
            var = sum((x - mean) ** 2 for x in series) / (len(series) - 1)
            ca2 = var / (mean * mean)
            # Numerical guard: clip to a sane range. Pure deterministic
            # streams have C^2 = 0; heavy-tailed exponential mixtures
            # routinely reach C^2 ~ 10-50 in Internet backbones
            # (Tune & Roughan 2013, Fig. 8).
            ca2 = max(0.0, min(ca2, 50.0))
            per_flow_ca2[key] = ca2
            n_used += 1

        if per_flow_ca2:
            vals = list(per_flow_ca2.values())
            mean_ca2 = sum(vals) / len(vals)
            logging.info(f"[CA2] {n_used} flows characterised; "
                         f"{n_skipped_few} skipped (N<{min_samples}); "
                         f"{n_skipped_zero} skipped (mean<{eps_pps} pps). "
                         f"Mean C^2[T]_i = {mean_ca2:.3f}, "
                         f"min = {min(vals):.3f}, max = {max(vals):.3f}.")
        else:
            logging.warning("[CA2] No flows passed the variance filters; "
                            f"all callers will use ca2_fallback={ca2_fallback}.")

        return per_flow_ca2
