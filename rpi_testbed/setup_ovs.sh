#!/bin/bash
# =============================================================================
# setup_ovs.sh  —  Configuración de OpenVSwitch en Raspberry Pi
#
# Uso:
#   En RPi-1 (generador):  sudo bash setup_ovs.sh generator
#   En RPi-2 (switch OVS): sudo bash setup_ovs.sh switch
#
# Topología:
#
#   RPi-1 (generador)              RPi-2 (switch OVS)
#   ─────────────────              ──────────────────
#   eth0: 10.0.0.1/24  ←────────→  eth0: 10.0.0.2/24
#                                   OVS bridge br0
#                                   Regla: in_port=eth0 → output:eth0 (loopback)
#
# El loopback en RPi-2 permite que RPi-1 mida RTT por paquete.
# Mitad del RTT ≈ tiempo de servicio del switch OVS.
# =============================================================================

set -e

ROLE="${1:-}"
RPI1_IP="10.0.0.1"
RPI2_IP="10.0.0.2"
IFACE="eth0"
BRIDGE="br0"

if [[ -z "$ROLE" ]]; then
    echo "Uso: sudo bash setup_ovs.sh [generator|switch]"
    exit 1
fi

echo "=== Instalando dependencias ==="
apt-get update -qq
apt-get install -y openvswitch-switch hping3 iperf3 python3-pip tcpdump
pip3 install scapy numpy pandas matplotlib --quiet

echo "=== Habilitando OVS ==="
systemctl enable openvswitch-switch
systemctl start openvswitch-switch
sleep 2

if [[ "$ROLE" == "generator" ]]; then
    echo "=== Configurando RPi-1 como GENERADOR ==="
    ip addr flush dev "$IFACE" 2>/dev/null || true
    ip addr add "${RPI1_IP}/24" dev "$IFACE"
    ip link set "$IFACE" up
    echo "RPi-1 listo: IP=$RPI1_IP"
    echo "Ejecutar ping de prueba: ping -c 3 $RPI2_IP"

elif [[ "$ROLE" == "switch" ]]; then
    echo "=== Configurando RPi-2 como SWITCH OVS ==="

    # Crear bridge OVS
    ovs-vsctl del-br "$BRIDGE" 2>/dev/null || true
    ovs-vsctl add-br "$BRIDGE"

    # Asignar IP al bridge (para management SSH)
    ip addr flush dev "$IFACE" 2>/dev/null || true
    ovs-vsctl add-port "$BRIDGE" "$IFACE"
    ip addr add "${RPI2_IP}/24" dev "$BRIDGE"
    ip link set "$BRIDGE" up
    ip link set "$IFACE" up

    # Regla de loopback: todo lo que entra por eth0 sale por eth0
    # Esto permite a RPi-1 medir RTT del OVS directamente
    ovs-ofctl del-flows "$BRIDGE"
    ovs-ofctl add-flow "$BRIDGE" "priority=100,in_port=${IFACE},actions=output:${IFACE}"

    # Verificar
    echo "=== Flujos OVS instalados ==="
    ovs-ofctl dump-flows "$BRIDGE"

    echo "RPi-2 listo: OVS bridge=$BRIDGE, IP=$RPI2_IP"
else
    echo "Rol desconocido: $ROLE  (usa 'generator' o 'switch')"
    exit 1
fi

echo "=== Setup completo ==="
