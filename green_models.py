"""
green_models.py
================
Hardware energy and service profiles for the three SDN switch classes used
in the Hybrid IP/SDN network optimizer.

Power model (per node)
-----------------------
  P_total = P_base + P_port * degree + P_dynamic(lambda)

  P_base    : chassis idle power [W]  — from manufacturer datasheets
  P_port    : incremental per-port power [W/port] — derived in port_power_justification.py
  degree    : number of active links at the node (from topology graph)
  P_dynamic : traffic-proportional component, modelled as
                  (lambda / mu) * P_base * 0.15
              meaning: at full utilisation the dynamic component adds 15% of the
              idle chassis power. This factor is calibrated from energy efficiency
              measurements of network hardware (see RESDN paper, Papers/).

Service-time variability  C²[S]
---------------------------------
Fixed, theoretically justified values per device (see cs_justification.py):
  ZodiacFX   (software ARM CPU)  : C²[S] = 1.2    [conservative bound, stressed software switch]
  HP3800     (mid-range ASIC)    : C²[S] = 0.05   [conservative ASIC estimate]
  NEC_PF5240 (wire-speed ASIC)   : C²[S] = 0.002  [measured — Dürr & Köhler 2014, Table 5]

These values are used directly in the G/G/1 Perez Eq. (7) delay formula;
no dynamic inversion of Cs2_max is required.

References
----------
[1] Emmerich et al. (2018) – Table 2, pNIC scenarios P1-P3 and Overload.
[2] HP ProCurve 3800-48G-2SFP+ Datasheet, HP Inc., J9576A.
[3] NEC PF5240 Specifications (Papers/NECSpecifications.pdf).
[4] Perez et al. (2018). Fronthaul Network Modeling for 5G URLLC.
    J. Opt. Commun. Netw., Vol. 10, No. 6, pp. 573-581.
[5] Whitt, W. (1983). The Queueing Network Analyzer. Bell Sys. Tech. J., 62(9).
"""


class SDNDevice:
    """Abstract base for all SDN switch hardware profiles."""
    CS2 = 0.0  # Squared CV of service time — override in subclass

    def get_base_power(self) -> float:
        raise NotImplementedError

    def get_port_power(self, degree: int = 1) -> float:
        """Total incremental port power [W] for `degree` active links."""
        raise NotImplementedError

    def get_dynamic_power(self, lam: float) -> float:
        """Traffic-proportional power [W] at arrival rate `lam` [pps]."""
        raise NotImplementedError

    def get_capacity(self) -> float:
        """Maximum service rate mu [pps]."""
        raise NotImplementedError


# =============================================================================
#  ZodiacFX  —  Low-Power / IoT-Grade Software Switch
# =============================================================================
class ZodiacFX(SDNDevice):
    """
    Zodiac FX — ARM Cortex-M7 @ 120 MHz running OpenFlow firmware.

    Capacity (MU)
    -------------
    100 kpps.  The 100 Mbps physical ports run at wire-speed ≈ 148 kpps for
    64-byte frames; we derate to 100 kpps for OpenFlow software overhead.

    Service variability  C²[S] = 1.2
    ------------------------------------
    Conservative upper bound for a CPU-based software switch under stress.

    Why > 1?  A value C²[S] > 1 (hyperexponential regime) means the service
    time is MORE variable than an exponential distribution.  For a hero node
    absorbing rescued traffic (ρ rising to 0.5–0.8), a 120 MHz ARM processor
    experiences:
      (a) Cache-miss bursts when the flow table overflows L1/L2;
      (b) Interrupt storms when the rescue load spikes;
      (c) Occasional long-tail events from OpenFlow PacketIn handling.
    These cause the service-time distribution to have a heavy tail, pushing
    C²[S] above 1.

    Why not the Emmerich/Dürr light-load values (0.12–0.27)?  Those values
    are measured at ρ ≈ 0 (one packet every 500 ms) with modern server CPUs
    (i7-2600, 3.4 GHz).  ZodiacFX at operational load is a qualitatively
    different device.  C²[S] = 1.2 is the established parameter from the
    MCS1.py baseline model.  Full discussion in cs_justification.py.

    Power
    -----
    P_BASE = 15.0 W  (5 V × 3 A USB supply; nominal board consumption).
    P_PORT = 0.15 W  per active port — see port_power_justification.py.
    """
    P_BASE = 15.0        # Chassis idle power [W]
    P_PORT = 0.15        # Per-port incremental power [W/port]
    MU     = 100_000.0   # Service capacity [pps]
    CS2    = 1.2         # C²[S]: conservative bound, software switch under stress

    E_FLOW_MOD  = 0.001455   # Control-plane: energy per FlowMod [W/event]
    E_PACKET_IN = 0.000775   # Control-plane: energy per PacketIn [W/event]

    def __init__(self, node_id=None):
        self.node_id = node_id

    def get_base_power(self) -> float:
        return self.P_BASE

    def get_port_power(self, degree: int = 1) -> float:
        return self.P_PORT * degree

    def get_dynamic_power(self, lam: float) -> float:
        rho = min(lam / self.MU, 0.99)
        return rho * self.P_BASE * 0.15

    def get_capacity(self) -> float:
        return self.MU


# =============================================================================
#  HP3800  —  Mid-Range Enterprise ASIC Switch
# =============================================================================
class HP3800(SDNDevice):
    """
    HP ProCurve 3800-48G-2SFP+  (HP J9576A)

    Capacity (MU)
    -------------
    65.2 Mpps — per HP J9576A datasheet.  This is the device targeted by
    the interpolation in 'Calcolo della potenza porta dispositivo con
    throughput 65.2 Mpps.docx'.

    Service variability  C²[S] = 0.05
    ------------------------------------
    Mid-range enterprise ASIC.  No direct measurement is available; we adopt
    a conservative estimate between the near-deterministic NEC (0.002 from
    Dürr 2014) and a lightly-loaded software switch (0.12 from the same
    source).  For a dedicated ASIC with fixed pipeline latency we expect
    C²[S] well below 0.1; we use 0.05 as a safe round value.
    Full discussion in cs_justification.py.

    Power
    -----
    P_BASE = 26.0 W  derived from the HP J9576A total spec (42 W maximum) minus
             the 48-port contribution (48 × 0.3387 ≈ 16.3 W): 42 − 16.3 ≈ 25.7 W,
             rounded to 26.0 W.
    P_PORT = 0.3387 W  linearly interpolated from ZodiacFX (100 kpps → 0.15 W)
             and NEC_PF5240 (131 Mpps → 0.5295 W) — see port_power_justification.py.
    """
    P_BASE = 26.0              # Chassis idle power [W]  (from HP J9576A spec)
    P_PORT = 0.3387            # Per-port incremental power [W/port]  (interpolated)
    MU     = 65_200_000.0      # Service capacity [pps]  — 65.2 Mpps
    CS2    = 0.05              # Squared CV of service time (conservative ASIC estimate)

    def __init__(self, node_id=None):
        self.node_id = node_id

    def get_base_power(self) -> float:
        return self.P_BASE

    def get_port_power(self, degree: int = 1) -> float:
        return self.P_PORT * degree

    def get_dynamic_power(self, lam: float) -> float:
        rho = min(lam / self.MU, 0.99)
        return rho * self.P_BASE * 0.15

    def get_capacity(self) -> float:
        return self.MU


# =============================================================================
#  NEC_PF5240  —  High-Performance Wire-Speed ASIC Switch
# =============================================================================
class NEC_PF5240(SDNDevice):
    """
    NEC PF 5240 — Carrier-grade ASIC switch (131 Mpps wire-speed).

    Service variability  C²[S] = 0.002
    ------------------------------------
    Directly measured.  From Dürr & Köhler (2014), Table 5 (NEC PF5240,
    200–45,000 flow entries, 72-byte frames):
        mean  ∆t_proc  ≈  3,785 ns
        σ     ∆t_proc  ≈    161 ns
        C²[S] = (161/3785)²  =  0.0018  ≈  0.002

    The standard deviation is CONSTANT across all flow-table sizes (161 ±2 ns)
    because the ASIC pipeline processes every frame through the same fixed
    hardware stages.  This makes the NEC essentially a deterministic (D) server.
    Full discussion in cs_justification.py.

    Power
    -----
    P_BASE = 118.33 W  exact chassis measurement (Papers/NECSpecifications.pdf).
    P_PORT = 0.5295 W  exact per-port measurement from the same source.
    """
    P_BASE = 118.33          # Measured chassis power [W]
    P_PORT = 0.5295          # Measured per-port power [W/port]
    MU     = 131_000_000.0   # Wire-speed ASIC capacity [pps]
    CS2    = 0.002           # Measured: (161ns / 3785ns)² — Dürr & Köhler 2014, Table 5

    E_FLOW_MOD  = 0.000029   # Very efficient hardware FlowMod [W/event]
    E_PACKET_IN = 0.000711   # Control-plane PacketIn processing [W/event]

    def __init__(self, node_id=None):
        self.node_id = node_id

    def get_base_power(self) -> float:
        return self.P_BASE

    def get_port_power(self, degree: int = 1) -> float:
        return self.P_PORT * degree

    def get_dynamic_power(self, lam: float) -> float:
        rho = min(lam / self.MU, 0.99)
        return rho * self.P_BASE * 0.15

    def get_capacity(self) -> float:
        return self.MU


# =============================================================================
#  Hardware Selection Factory
# =============================================================================
class HardwareFactory:
    """
    Selects the appropriate switch class based on traffic demand.

    Tier assignment (by MU):
      lam  <=  ZodiacFX.MU   (100 kpps)  →  ZodiacFX    (IoT-grade, ultra-low-power)
      lam  <=  HP3800.MU     (65.2 Mpps) →  HP3800      (mid-range enterprise ASIC)
      lam  >   HP3800.MU                 →  NEC_PF5240  (wire-speed carrier ASIC)

    For hero-node selection, get_viable_devices() returns ALL classes whose
    capacity exceeds lam so the optimiser can evaluate the Pareto trade-off
    among feasible options.
    """

    @staticmethod
    def get_device(lam: float, node_id=None) -> SDNDevice:
        """Return the *cheapest* (lowest tier) device that can carry lam."""
        if lam <= ZodiacFX.MU:
            return ZodiacFX(node_id)
        elif lam <= HP3800.MU:
            return HP3800(node_id)
        else:
            return NEC_PF5240(node_id)

    @staticmethod
    def get_viable_devices(lam: float, node_id=None):
        """Return all device instances whose capacity mu > lam (stable queue)."""
        viable = []
        for cls in (ZodiacFX, HP3800, NEC_PF5240):
            if cls.MU > lam:
                viable.append(cls(node_id))
        return viable


# =============================================================================
#  Normalisation Reference
# =============================================================================
class GreenNormalizer:
    @staticmethod
    def get_max_power(max_degree: int) -> float:
        """Worst-case network power: NEC at all ports active + full dynamic load."""
        return (NEC_PF5240.P_BASE
                + max_degree * NEC_PF5240.P_PORT
                + NEC_PF5240.P_BASE * 0.15)

    @staticmethod
    def get_worst_delay_threshold() -> float:
        """Upper bound for delay normalisation: 100 ms."""
        return 0.1
