"""
controlador.py
==============

Controlador SDN (Ryu) para el experimento de caracterización C²[S].

Qué hace este controlador
-------------------------
1. Espera que RPi-2 (OVS br0) se conecte por OpenFlow 1.3.
2. Cuando se conecta, instala UNA regla: todo paquete UDP que llegue
   por eth0 → sale por eth0 (loopback). Esto permite que RPi-1 mida
   el RTT completo de ida y vuelta pasando por el OVS.
3. Cada 5 segundos imprime estadísticas del flujo:
   - paquetes procesados
   - bytes procesados
   - duración
   → con esto calculamos throughput real del switch.

Cómo ejecutar
-------------
En la misma máquina que tiene IP 10.0.0.1 (RPi-1 o tu laptop):

    ryu-manager controlador.py

Verificar que RPi-2 se conectó:
    sudo ovs-vsctl show
    # Debe mostrar: is_connected: true

Parar:
    Ctrl+C
"""

from ryu.base import app_manager
from ryu.controller import ofp_event
from ryu.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER, set_ev_cls
from ryu.ofproto import ofproto_v1_3
from ryu.lib.packet import packet, ethernet, ipv4, udp
from ryu.lib import hub


class ControladorLoopback(app_manager.RyuApp):
    """
    Controlador mínimo para experimento C²[S].

    Instala una regla de loopback UDP en OVS y recolecta estadísticas
    de flujo cada STATS_INTERVAL segundos.
    """

    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]
    STATS_INTERVAL = 5   # segundos entre reportes de estadísticas

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.datapaths = {}          # datapath_id → datapath
        self.stats_thread = hub.spawn(self._stats_loop)

    # ------------------------------------------------------------------
    # Evento: switch se conecta al controlador
    # ------------------------------------------------------------------

    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_conectado(self, ev):
        dp      = ev.msg.datapath
        ofp     = dp.ofproto
        parser  = dp.ofproto_parser

        self.datapaths[dp.id] = dp
        self.logger.info("Switch conectado: datapath_id=%016x", dp.id)

        # --- Regla 0: tabla vacía → enviar al controlador (table-miss) ---
        # Prioridad 0: cualquier paquete no coincidente va al controlador.
        # Necesaria para que OVS no descarte paquetes desconocidos.
        match = parser.OFPMatch()
        actions = [parser.OFPActionOutput(ofp.OFPP_CONTROLLER,
                                          ofp.OFPCML_NO_BUFFER)]
        self._instalar_flujo(dp, priority=0, match=match, actions=actions)

        # --- Regla 1: loopback UDP (prioridad alta) ---
        # Coincide: paquetes IPv4 UDP que entran por el puerto donde está eth0.
        # Acción: sacar por el mismo puerto (loopback L2).
        #
        # NOTA: OVS numera los puertos OpenFlow. El puerto 1 es generalmente
        # el primer puerto físico (eth0). Si no, ajustar con:
        #   ovs-ofctl show br0   (ver "port X(eth0)")
        PUERTO_ETH0 = 1

        match_udp = parser.OFPMatch(
            in_port=PUERTO_ETH0,
            eth_type=0x0800,   # IPv4
            ip_proto=17,       # UDP
        )
        actions_loop = [parser.OFPActionOutput(PUERTO_ETH0)]
        self._instalar_flujo(dp, priority=100,
                             match=match_udp, actions=actions_loop)

        self.logger.info("Regla loopback UDP instalada en puerto %d", PUERTO_ETH0)

    # ------------------------------------------------------------------
    # Evento: paquete llega al controlador (table-miss)
    # Sólo pasa si el paquete NO es UDP (p.ej. ARP, ICMP).
    # ------------------------------------------------------------------

    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def packet_in(self, ev):
        msg    = ev.msg
        dp     = msg.datapath
        ofp    = dp.ofproto
        parser = dp.ofproto_parser

        pkt     = packet.Packet(msg.data)
        eth_pkt = pkt.get_protocol(ethernet.ethernet)

        if eth_pkt is None:
            return

        # Para ARP y otros: flood para que la red funcione normalmente
        actions = [parser.OFPActionOutput(ofp.OFPP_FLOOD)]
        out = parser.OFPPacketOut(
            datapath=dp,
            buffer_id=msg.buffer_id,
            in_port=msg.match['in_port'],
            actions=actions,
            data=msg.data if msg.buffer_id == ofp.OFP_NO_BUFFER else None,
        )
        dp.send_msg(out)

    # ------------------------------------------------------------------
    # Loop de estadísticas — consulta OVS cada STATS_INTERVAL segundos
    # ------------------------------------------------------------------

    def _stats_loop(self):
        hub.sleep(3)   # esperar a que los switches se conecten
        while True:
            for dp in list(self.datapaths.values()):
                self._pedir_stats(dp)
            hub.sleep(self.STATS_INTERVAL)

    def _pedir_stats(self, dp):
        parser = dp.ofproto_parser
        req = parser.OFPFlowStatsRequest(dp)
        dp.send_msg(req)

    @set_ev_cls(ofp_event.EventOFPFlowStatsReply, MAIN_DISPATCHER)
    def stats_recibidas(self, ev):
        dp = ev.msg.datapath
        print(f"\n=== Stats OVS (datapath {dp.id:016x}) ===")
        print(f"  {'Prioridad':>10} {'Paquetes':>12} {'Bytes':>14} "
              f"{'Duración(s)':>12} {'Match'}")
        print("  " + "-" * 75)
        for stat in ev.msg.body:
            match_str = str(stat.match).replace("OFPMatch", "")
            print(f"  {stat.priority:>10} {stat.packet_count:>12} "
                  f"{stat.byte_count:>14} {stat.duration_sec:>12} "
                  f"{match_str[:40]}")

        # Throughput estimado para la regla de loopback (prioridad 100)
        for stat in ev.msg.body:
            if stat.priority == 100 and stat.duration_sec > 0:
                tp_pps  = stat.packet_count / stat.duration_sec
                tp_mbps = stat.byte_count * 8 / stat.duration_sec / 1e6
                print(f"\n  → Throughput OVS (loopback UDP):")
                print(f"     {tp_pps:.0f} pkt/s   {tp_mbps:.3f} Mbps")

    # ------------------------------------------------------------------
    # Helper: instalar flujo
    # ------------------------------------------------------------------

    def _instalar_flujo(self, dp, priority, match, actions,
                        idle_timeout=0, hard_timeout=0):
        ofp    = dp.ofproto
        parser = dp.ofproto_parser
        inst   = [parser.OFPInstructionActions(
                      ofp.OFPIT_APPLY_ACTIONS, actions)]
        mod = parser.OFPFlowMod(
            datapath=dp,
            priority=priority,
            match=match,
            instructions=inst,
            idle_timeout=idle_timeout,
            hard_timeout=hard_timeout,
        )
        dp.send_msg(mod)
