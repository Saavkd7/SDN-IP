class SDNDevice:
    def get_base_power(self): raise NotImplementedError
    def get_port_power(self, degree): raise NotImplementedError
    def get_dynamic_power(self, current_pps): raise NotImplementedError
    def get_capacity(self): raise NotImplementedError


class ZodiacFX(SDNDevice):
    P_BASE = 15.0
    P_PORT = 0.15
    MU = 100000.0
    E_FLOW_MOD = 0.001455
    # La constante ya está en Joules (775.53 uJ = 0.000775 J)
    E_PACKET_IN = 0.000775 

    def __init__(self, node_id=None): self.node_id = node_id
    def get_base_power(self): return self.P_BASE
    def get_port_power(self, degree): return self.P_PORT * degree
    
    def get_dynamic_power(self, current_pps): 
        # (Joules/pkt) * (pkt/s) = Joules/s = Watts
        return self.E_PACKET_IN * current_pps
        
    def get_capacity(self): return self.MU


class HP3800(SDNDevice):
    P_BASE = 55.0
    P_PORT = 0.334
    MU = 65400000.0
    # Interpolado analíticamente entre Zodiac (baja gama) y NEC (alta gama)
    E_FLOW_MOD = 0.000742 
    E_PACKET_IN = 0.000743

    def __init__(self, node_id=None): self.node_id = node_id
    def get_base_power(self): return self.P_BASE
    def get_port_power(self, degree): return self.P_PORT * degree
    
    def get_dynamic_power(self, current_pps): 
        return self.E_PACKET_IN * current_pps
        
    def get_capacity(self): return self.MU   


class NEC_PF5240(SDNDevice):
    P_BASE = 118.33
    P_PORT = 0.5295
    MU = 131000000.0
    E_FLOW_MOD = 0.000029
    E_PACKET_IN = 0.000711

    def __init__(self, node_id=None): self.node_id = node_id
    def get_base_power(self): return self.P_BASE
    def get_port_power(self, degree): return self.P_PORT * degree
    
    def get_dynamic_power(self, current_pps): 
        return self.E_PACKET_IN * current_pps
        
    def get_capacity(self): return self.MU


# ==============================================================================
# CENTRALIZED HARDWARE FACTORY
# ==============================================================================
class HardwareFactory:
    @classmethod
    def get_device(cls, traffic_load, node_id=None):
        load = float(traffic_load) 
        threshold_zodiac = (ZodiacFX.MU * 0.95) - 1e-7
        threshold_midrange = (HP3800.MU * 0.95) - 1e-7
        if load < threshold_zodiac: return ZodiacFX(node_id)
        elif load < threshold_midrange: return HP3800(node_id)
        return NEC_PF5240(node_id)

    @classmethod
    def get_viable_devices(cls, traffic_load, node_id=None):
        load = float(traffic_load)
        devices = [ZodiacFX(node_id), HP3800(node_id), NEC_PF5240(node_id)]
        return [d for d in devices if load < (d.get_capacity() * 0.95)]


class GreenNormalizer:
    @staticmethod
    def get_max_power(max_degree):
        """
        El peor consumo posible para la normalización ahora incluye el impacto del tráfico.
        Es un NEC totalmente saturado, con todos sus puertos físicos conectados.
        """
        max_base = NEC_PF5240.P_BASE
        max_ports = max_degree * NEC_PF5240.P_PORT
        # El máximo estrés dinámico que puede tolerar antes del colapso (95% de MU)
        max_dynamic = (NEC_PF5240.MU * 0.95) * NEC_PF5240.E_PACKET_IN
        
        return max_base + max_ports + max_dynamic 

    @staticmethod
    def get_worst_delay_threshold():
        return 0.1
