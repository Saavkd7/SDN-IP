#!/usr/bin/env python3
"""
ovs_loopback_server.py  —  Servidor UDP en RPi-2 (alternativa al loopback OVS puro).

Si no funciona el loopback en capa 2 de OVS, usar este servidor en RPi-2.
Simplemente hace eco de cada paquete UDP recibido.

Ejecutar en RPi-2:
    python3 ovs_loopback_server.py --port 5005
"""

import socket
import argparse


def run(port: int):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", port))
    print(f"Servidor eco UDP escuchando en puerto {port}  (Ctrl+C para salir)")
    try:
        while True:
            data, addr = sock.recvfrom(65535)
            sock.sendto(data, addr)
    except KeyboardInterrupt:
        pass
    finally:
        sock.close()
        print("Servidor detenido.")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=5005)
    args = p.parse_args()
    run(args.port)
