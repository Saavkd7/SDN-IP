#!/usr/bin/env python3
"""
find_max_pps.py
===============

Paso 0 del experimento: encontrar el throughput máximo REAL del OVS/RPi.

Método: rampa binaria
  1. Sube la tasa duplicando hasta que pérdida > LOSS_THRESHOLD
  2. Búsqueda binaria entre el último nivel bueno y el primero malo
  3. Reporta max_pps con precisión de ±BINARY_STEPS pasos

Ejecutar en RPi-1 ANTES de run_experiment.sh:
    python3 find_max_pps.py --dst 10.0.0.2

El valor max_pps se guarda en results/max_pps.txt y se usa
automáticamente por run_experiment.sh para fijar las tasas.
"""

import socket
import struct
import time
import argparse
import os
import math

LOSS_THRESHOLD = 0.02   # 2% pérdida = límite de throughput útil
PROBE_COUNT    = 500    # paquetes por prueba (rápido pero estadísticamente válido)
BINARY_STEPS   = 8      # iteraciones de búsqueda binaria
START_RATE     = 1000   # pps inicial
MAX_RATE       = 200000 # pps techo (más que suficiente para RPi 4)
PKT_SIZE       = 256    # bytes (mismo que el experimento principal)
RESULTS_DIR    = "results"


def parse_args():
    p = argparse.ArgumentParser(description="Encuentra max PPS del OVS/RPi")
    p.add_argument("--dst",  default="10.0.0.2")
    p.add_argument("--port", type=int, default=5005)
    p.add_argument("--size", type=int, default=PKT_SIZE)
    return p.parse_args()


def probe(dst, port, rate_pps, count, pkt_size):
    """
    Envía `count` paquetes a `rate_pps` y retorna fracción de pérdida.
    """
    interval = 1.0 / rate_pps
    pad      = max(0, pkt_size - 8)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(max(0.1, 3.0 / rate_pps))  # timeout adaptativo

    sent = received = 0
    next_t = time.perf_counter()

    for seq in range(count):
        payload = struct.pack("!Q", seq) + b'\x00' * pad
        try:
            sock.sendto(payload, (dst, port))
            sent += 1
            sock.recvfrom(pkt_size + 64)
            received += 1
        except socket.timeout:
            pass

        next_t += interval
        sleep = next_t - time.perf_counter()
        if sleep > 0:
            time.sleep(sleep)

    sock.close()
    loss = 1.0 - received / sent if sent > 0 else 1.0
    return loss


def run(args):
    os.makedirs(RESULTS_DIR, exist_ok=True)

    print("=" * 55)
    print("  Búsqueda de PPS máximo — OVS / Raspberry Pi")
    print(f"  Destino: {args.dst}:{args.port}  Tamaño: {args.size} B")
    print(f"  Umbral pérdida: {LOSS_THRESHOLD*100:.0f}%")
    print("=" * 55)

    # --- FASE 1: rampa exponencial (duplicar tasa) ---
    print("\nFase 1: rampa exponencial")
    rate  = START_RATE
    last_good = START_RATE
    first_bad = MAX_RATE

    while rate <= MAX_RATE:
        loss = probe(args.dst, args.port, rate, PROBE_COUNT, args.size)
        mbps = rate * args.size * 8 / 1e6
        status = "OK" if loss < LOSS_THRESHOLD else "LOSS"
        print(f"  {rate:>8} pps  {mbps:>7.2f} Mbps  pérdida={loss*100:>5.1f}%  {status}")

        if loss < LOSS_THRESHOLD:
            last_good = rate
        else:
            first_bad = rate
            break

        rate = min(rate * 2, MAX_RATE)
        time.sleep(1)

    if last_good == START_RATE and first_bad == MAX_RATE:
        print(f"\n  El dispositivo maneja hasta {MAX_RATE} pps sin pérdida.")
        print("  Considera aumentar MAX_RATE en el script.")
        max_pps = MAX_RATE
    else:
        # --- FASE 2: búsqueda binaria ---
        print(f"\nFase 2: búsqueda binaria entre {last_good} y {first_bad} pps")
        lo, hi = last_good, first_bad

        for step in range(BINARY_STEPS):
            mid  = int((lo + hi) / 2)
            loss = probe(args.dst, args.port, mid, PROBE_COUNT, args.size)
            mbps = mid * args.size * 8 / 1e6
            status = "OK" if loss < LOSS_THRESHOLD else "LOSS"
            print(f"  [{step+1}/{BINARY_STEPS}] {mid:>8} pps  "
                  f"{mbps:>7.2f} Mbps  pérdida={loss*100:>5.1f}%  {status}")

            if loss < LOSS_THRESHOLD:
                lo = mid
            else:
                hi = mid

            time.sleep(0.5)

        max_pps = lo

    mbps_max = max_pps * args.size * 8 / 1e6
    print(f"\n{'='*55}")
    print(f"  MAX PPS del dispositivo: {max_pps} pkt/s")
    print(f"  MAX Throughput:          {mbps_max:.2f} Mbps")
    print(f"{'='*55}")

    # Guardar para que run_experiment.sh lo lea
    out = os.path.join(RESULTS_DIR, "max_pps.txt")
    with open(out, "w") as f:
        f.write(f"{max_pps}\n")
    print(f"\n  Guardado en: {out}")
    print("  Ahora corre: bash run_experiment.sh 10.0.0.2")

    # Mostrar las tasas que usará el experimento
    print("\n  Tasas del experimento (ρ × max_pps):")
    rhos = [0.05, 0.10, 0.25, 0.40, 0.55, 0.70, 0.85, 0.95]
    for rho in rhos:
        r = int(max_pps * rho)
        print(f"    ρ={rho:.2f}  →  {r} pkt/s  ({r*args.size*8/1e6:.2f} Mbps)")


if __name__ == "__main__":
    run(parse_args())
