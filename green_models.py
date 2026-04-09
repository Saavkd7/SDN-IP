class SDNDevice:
    def get_base_power(self): raise NotImplementedError
    def get_port_power(self): raise NotImplementedError
    def get_capacity(self): raise NotImplementedError
    def get_control_energy(self): raise NotImplementedError

class ZodiacFX(SDNDevice):
    P_BASE = 15.0
    P_PORT = 0.15
    MU = 100000.0
    E_FLOW_MOD = 0.001455
    E_PACKET_IN = 0.000775

    def __init__(self, node_id=None): self.node_id = node_id
    def get_base_power(self): return self.P_BASE
    def get_port_power(self): return self.P_PORT
    def get_capacity(self): return self.MU
    def get_control_energy(self): return (self.E_FLOW_MOD, self.E_PACKET_IN)

class HP3800(SDNDevice):
    P_BASE=0.5
    P_PORT=0.334
    MU= 65400000.0
    #Valores de control estimados 
    def __init__(self, node_id=None):self.node_id =node_id
    def get_base_power(self):
        return super().get_base_power()    

class NEC_PF5240(SDNDevice):
    P_BASE = 118.33
    P_PORT = 0.5295
    MU = 131000000.0
    E_FLOW_MOD = 0.000029
    E_PACKET_IN = 0.000711

    def __init__(self, node_id=None): self.node_id = node_id
    def get_base_power(self): return self.P_BASE
    def get_port_power(self): return self.P_PORT
    def get_capacity(self): return self.MU
    def get_control_energy(self): return (self.E_FLOW_MOD, self.E_PACKET_IN)

# ==============================================================================
# CENTRALIZED HARDWARE FACTORY (The "One Place" to change everything)
# ==============================================================================
class HardwareFactory:
    """
    Fábrica inteligente: Decide dinámicamente el perfil de hardware 
    en función de la carga de tráfico ingresada (Escalonado).
    """
    @classmethod
    def get_device(cls, traffic_load, node_id=None):
        load = float(traffic_load) 
        threshold_zodiac = (ZodiacFX.MU * 0.95) - 1e-7
        threshold_midrange = (HP3800.MU * 0.95) - 1e-7
        
        if load < threshold_zodiac:
            return ZodiacFX(node_id)
        elif load < threshold_midrange:
            return HP3800(node_id)
        return NEC_PF5240(node_id)

class GreenNormalizer:
    @staticmethod
    def get_max_power(max_degree):
        """El peor consumo posible para la normalización siempre será el NEC."""
        return NEC_PF5240.P_BASE + (max_degree * NEC_PF5240.P_PORT) 

    @staticmethod
    def get_worst_delay_threshold():
        return 0.1