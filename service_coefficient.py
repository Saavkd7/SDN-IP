"""
service_coefficient.py
======================

Derivation of the *maximum tolerable* squared coefficient of variation
of the service time, C^2[S]_max, that a switch can exhibit while the
hybrid IP/SDN network still meets an ultra-reliable low-latency (URLLC)
SLA at a high percentile p.

Theoretical foundation
----------------------
For URLLC scenarios the relevant performance metric is NOT the mean
queueing delay E[W_q] but a high percentile W_q^(p), as established by
Perez et al. (2018), Sec. III.A. The exponential-tail upper bound
(Perez et al. 2018, Eq. 7), which is itself a finite-percentile
formulation of Kingman's heavy-traffic asymptotic (Kingman 1962, Eq. 6),
reads:

    W_q^(p) = max{ 0,
                   E[S] * (1 / (1 - rho))
                        * (C^2[T] + C^2[S]) / 2
                        * ln( rho / (1 - p) ) }                  (Eq. 7)

Setting W_q^(p) <= W_target and solving for C^2[S] yields the maximum
service-time variability the hardware can exhibit while still meeting
the SLA:

    C^2[S]_max = ( 2 * W_target * (1 - rho) )
                 / ( E[S] * ln( rho / (1 - p) ) )
                 - C^2[T]                                         (*)

Equation (*) is the inverted form of Perez Eq. (7). Its interpretation:
- C^2[S]_max > 0  ->  there exist physical switches that meet the SLA.
- C^2[S]_max = 0  ->  only perfectly deterministic switches qualify
                      (a corner case).
- C^2[S]_max < 0  ->  the node is *topologically/load-wise infeasible*
                      under this SLA, irrespective of the hardware.

Scientific honesty: why we use C^2[S]_max instead of fixed values
-----------------------------------------------------------------
In an earlier iteration of this project, C^2[S] was set to fixed
constants (e.g., 1.2 for ZodiacFX, 0.2 for NEC PF5240) without
peer-reviewed support; switch vendors rarely publish the variance of
their service-time distribution. Rather than perpetuating unsupported
constants, we adopt the inverse approach: we COMPUTE the largest
C^2[S] the network can tolerate, given C^2[T] (estimated via QNA;
see arrival_coefficient.py), rho, and the target SLA. A hardware
device is then declared "viable" if and only if its (eventually
measured) C^2[S] does not exceed C^2[S]_max.

This converts a previously hand-wavy parameter into a derived,
falsifiable quantity. It is the same modelling philosophy used in
Perez et al. (2018) when dimensioning fronthaul transponders.

Local W_target: SLA budget after propagation
--------------------------------------------
The configured SLA (e.g., 0.5 ms for URLLC) is end-to-end. Each hero
node consumes part of that budget on propagation (tunnel + repair
path). The queue-time budget local to the hero is therefore:

    W_target_local = SLA_total - prop_delay_local

If prop_delay_local >= SLA_total, the hero is topologically infeasible
(propagation alone exceeds the SLA), regardless of switch quality.
In that case, the function returns -inf to signal "no hardware can
help this hero".

References
----------
[1] Perez et al. (2018). Fronthaul Network Modeling and Dimensioning
    Meeting Ultra-Low Latency Requirements for 5G. J. Opt. Commun.
    Netw., Vol. 10, No. 6, pp. 573-581. (Eq. 7.)
[2] Kingman, J. F. C. (1962). On queues in heavy traffic. J. Royal
    Stat. Soc. B, Vol. 24, No. 2, pp. 383-392. (Underlying
    exponential-tail asymptotic.)
[3] Allen, A. O. (1990). Probability, Statistics and Queueing Theory.
    2nd ed., Academic Press. (Allen-Cunneen approximation, the mean
    counterpart of Eq. 7.)
"""

import math


def compute_w_target_local(sla_total_ms: float,
                           prop_delay_ms: float) -> float:
    """
    Compute the local queueing-delay budget at a hero node:

        W_target_local = SLA_total - prop_delay_local

    Parameters
    ----------
    sla_total_ms : float
        End-to-end SLA budget [ms]. Loaded from config.json.
    prop_delay_ms : float
        Propagation delay at this hero (tunnel + repair path) [ms].

    Returns
    -------
    float
        Local W_target [ms]. May be <= 0 if the hero is topologically
        infeasible (propagation alone exceeds the SLA).
    """
    return sla_total_ms - prop_delay_ms


def compute_cs2_max(w_target_ms: float,
                    rho: float,
                    mu_pps: float,
                    ca2: float,
                    percentile: float) -> float:
    """
    Maximum tolerable C^2[S] for a switch given the operating point
    and the SLA percentile. Implements the inverse of Perez Eq. (7):

        C^2[S]_max = ( 2 * W_target * (1 - rho) )
                     / ( E[S] * ln( rho / (1 - p) ) )
                     - C^2[T]

    Parameters
    ----------
    w_target_ms : float
        Local queueing-delay budget [ms] (see compute_w_target_local).
    rho : float
        Utilisation at the hero node, 0 < rho < 1.
    mu_pps : float
        Switch service rate [packets/s]. Note: E[S] = 1/mu, in seconds.
    ca2 : float
        Squared coefficient of variation of the arrival process at the
        node. Should come from arrival_coefficient.compute_node_ca2.
    percentile : float
        SLA percentile p, e.g. 0.99 for URLLC. Must satisfy 0 < p < 1.

    Returns
    -------
    float
        C^2[S]_max. Conventions:
        - +inf : the SLA is satisfied trivially (e.g., very low load).
        - >= 0 : the switch is feasible if its real C^2[S] is <= this.
        -  < 0 : no real switch can meet the SLA at this node/load.
        - -inf : the hero is topologically infeasible (w_target <= 0).
    """
    # Hero topologically infeasible: propagation alone violates SLA.
    if w_target_ms <= 0:
        return float('-inf')

    # Stability guard. Kingman (1962) requires rho < 1.
    if not (0.0 < rho < 1.0):
        # rho == 0  ->  no queueing  ->  any switch trivially satisfies SLA.
        # rho >= 1  ->  unstable; no finite C^2[S] saves us.
        return float('inf') if rho <= 0.0 else float('-inf')

    # Percentile guard. p must lie in (0, 1) for ln(rho/(1-p)) to be defined.
    if not (0.0 < percentile < 1.0):
        raise ValueError(f"percentile must be in (0,1), got {percentile}")

    # Mean service time E[S] in SECONDS (mu is in pps).
    if mu_pps <= 0:
        return float('-inf')
    es_seconds = 1.0 / mu_pps

    # Convert W_target to seconds for unit consistency with E[S].
    w_target_s = w_target_ms / 1000.0

    # Logarithmic factor from Perez Eq. (7).
    # rho/(1-p) must be > 0; at p < 1 and rho > 0 this always holds.
    log_factor = math.log(rho / (1.0 - percentile))
    # log_factor could be <= 0 if rho < (1 - p) (i.e., very low load
    # relative to the targeted tail). In that regime the SLA is met
    # automatically and any C^2[S] is fine.
    if log_factor <= 0:
        return float('inf')

    # Inverted Perez Eq. (7).
    numerator = 2.0 * w_target_s * (1.0 - rho)
    denominator = es_seconds * log_factor

    cs2_max = (numerator / denominator) - ca2
    return cs2_max


def is_hardware_viable(cs2_real: float, cs2_max: float) -> bool:
    """
    Test whether a switch with measured C^2[S] = cs2_real meets the
    derived tolerance cs2_max.

    Conventions follow compute_cs2_max:
    - cs2_max == +inf  ->  always viable.
    - cs2_max == -inf  ->  never viable (topological infeasibility).
    - otherwise        ->  viable iff cs2_real <= cs2_max.

    Note: cs2_real itself should come from a measured/datasheet source.
    Until such measurements are available, the present project uses
    cs2_max as a *standalone* feasibility criterion (i.e., a switch is
    treated as "viable" iff cs2_max >= 0), which is conservative and
    publication-defensible.
    """
    if math.isinf(cs2_max) and cs2_max > 0:
        return True
    if math.isinf(cs2_max) and cs2_max < 0:
        return False
    return cs2_real <= cs2_max
