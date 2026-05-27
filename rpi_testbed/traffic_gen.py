#!/usr/bin/env python3
"""
traffic_gen.py
==============

Generador de tráfico UDP con control explícito de C²[A].

En QNA (Whitt 1983, Ec. 5), la variabilidad del proceso de llegada C²[A]
entra directamente en el tiempo de espera:

    E[W_q] ≈ (C²[A] + C²[S]) / 2  ·  E[S] · ρ/(1-ρ)

Por tanto, para poder DESPEJAR C²[S] necesitamos CONOCER C²[A].

Modos de envío:
    --mode det   →  inter-llegadas constantes (D/G/1): C²[A] = 0
                    Más fácil de analizar: cualquier variación en W_q
                    se atribuye solo a C²[S].

    --mode poi   →  inter-llegadas exponenciales (M/G/1): C²[A] = 1
                    Caso clásico de Poisson; conservador.

Ejecutar en RPi-1:
    python3 traffic_gen.py --dst 10.0.0.2 --rate 500 --count 3000 --mode det --tag low
    python3 traffic_gen.py --dst 10.0.0.2 --rate 500 --count 3000 --mode poi --tag low_poi
"""

import socket
import struct
import time
import math
import random
import argparse
import csv
import os
import sys

RESULTS_DIR = "results"


def parse_args():
    p = argparse.ArgumentParser(description="Generador UDP — QNA Whitt (1983)")
    p.add_argument("--dst",   default="10.0.0.2")
    p.add_argument("--port",  type=int,   default=5005)
    p.add_argument("--rate",  type=float, default=200.0,
                   help="Tasa media λ [pkt/s]")
    p.add_argument("--count", type=int,   default=3000,
                   help="Número de paquetes a enviar")
    p.add_argument("--size",  type=int,   default=256,
                   help="Tamaño payload [bytes]")
    p.add_argument("--mode",  choices=["det", "poi"], default="det",
                   help="det=determinístico C²[A]=0 | poi=Poisson C²[A]=1")
    p.add_argument("--tag",   default="exp")
    return p.parse_args()


def next_interval(rate: float, mode: str) -> float:
    """
    Genera el próximo intervalo entre paquetes [s].

    det → 1/rate  (constante, D process: C²[A]=0)
    poi → Exp(rate)  (exponencial, M process: C²[A]=1)
    """
    mean_interval = 1.0 / rate
    if mode == "det":
        return mean_interval
    else:
        # Distribución exponencial → proceso de Poisson (C²[A]=1)
        return random.expovariate(rate)


def run(args):
    os.makedirs(RESULTS_DIR, exist_ok=True)

    ca2 = 0.0 if args.mode == "det" else 1.0
    csv_path = os.path.join(
        RESULTS_DIR,
        f"rtt_{args.tag}_rate{int(args.rate)}_{args.mode}.csv"
    )
    pad = max(0, args.size - 8)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(0.3)

    print(f"=== Generador QNA Whitt (1983) ===")
    print(f"  Destino:  {args.dst}:{args.port}")
    print(f"  λ:        {args.rate} pkt/s")
    print(f"  Modo:     {args.mode}  →  C²[A] = {ca2}")
    print(f"  Paquetes: {args.count}   Tamaño: {args.size} B")
    print(f"  CSV:      {csv_path}")

    sent = received = lost = 0
    results = []
    next_t = time.perf_counter()

    for seq in range(args.count):
        interval = next_interval(args.rate, args.mode)

        payload  = struct.pack("!Q", seq) + b'\x00' * pad
        t_send   = time.perf_counter_ns()

        try:
            sock.sendto(payload, (args.dst, args.port))
            sent += 1
            data, _ = sock.recvfrom(args.size + 64)
            t_recv   = time.perf_counter_ns()
            rtt_us   = (t_recv - t_send) / 1e3
            received += 1
            results.append({"seq": seq, "t_send_ns": t_send,
                             "t_recv_ns": t_recv, "rtt_us": rtt_us})
        except socket.timeout:
            lost += 1
            results.append({"seq": seq, "t_send_ns": t_send,
                             "t_recv_ns": -1, "rtt_us": float('nan')})

        # Control de tasa: dormir hasta el próximo tiempo de envío
        if args.mode == "det":
            next_t += interval
            sleep_s = next_t - time.perf_counter()
        else:
            # Para Poisson: el intervalo ya es aleatorio, usarlo directamente
            sleep_s = interval - (time.perf_counter_ns() - t_send) / 1e9

        if sleep_s > 0:
            time.sleep(sleep_s)

        if (seq + 1) % 500 == 0:
            print(f"  [{seq+1}/{args.count}]  recibidos={received}  perdidos={lost}")

    sock.close()

    with open(csv_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["seq","t_send_ns","t_recv_ns","rtt_us"])
        w.writeheader()
        w.writerows(results)

    valid = [r["rtt_us"] for r in results if math.isfinite(r["rtt_us"])]
    if valid:
        import statistics
        mean = statistics.mean(valid)
        std  = statistics.stdev(valid) if len(valid) > 1 else 0.0
        diffs = [abs(valid[i]-valid[i-1]) for i in range(1, len(valid))]
        jitter = statistics.stdev(diffs) if len(diffs) > 1 else 0.0
        loss_pct = 100.0 * lost / sent if sent else 0.0
        print(f"\n  Enviados:     {sent}")
        print(f"  Recibidos:    {received}  ({100-loss_pct:.1f}%)")
        print(f"  RTT mean:     {mean:.2f} µs")
        print(f"  RTT std:      {std:.2f} µs")
        print(f"  Jitter:       {jitter:.2f} µs  (std de diferencias consecutivas)")
        print(f"  C²[A] usado:  {ca2}  ({args.mode})")
    else:
        print("ERROR: ningún paquete recibido. Verificar OVS en RPi-2.")
        sys.exit(1)


if __name__ == "__main__":
    run(parse_args())
