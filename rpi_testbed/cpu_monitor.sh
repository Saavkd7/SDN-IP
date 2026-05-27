#!/bin/bash
# =============================================================================
# cpu_monitor.sh  —  Monitor de CPU durante el experimento (ejecutar en RPi-2)
#
# Registra: %CPU del proceso ovs-vswitchd, carga total del sistema, temperatura.
# Sincronizar con run_experiment.sh en RPi-1.
#
# Uso:
#   bash cpu_monitor.sh 120    ← monitorear 120 segundos
# =============================================================================

DURATION="${1:-120}"
OUTPUT="cpu_rpi2_$(date +%Y%m%d_%H%M%S).csv"

echo "ts_s,cpu_total_pct,cpu_ovs_pct,temp_c,rx_pkts,tx_pkts" > "$OUTPUT"

IFACE="eth0"
PREV_RX=0
PREV_TX=0
START=$(date +%s)

echo "Monitoreando CPU por ${DURATION}s → $OUTPUT"

while true; do
    NOW=$(date +%s)
    ELAPSED=$((NOW - START))
    [[ $ELAPSED -ge $DURATION ]] && break

    # CPU total (idle desde /proc/stat)
    read -r _ user nice sys idle _ < /proc/stat
    CPU_TOTAL=$(echo "scale=2; (100 - $idle * 100 / ($user + $nice + $sys + $idle))" | bc 2>/dev/null || echo "0")

    # CPU proceso OVS
    OVS_PID=$(pgrep ovs-vswitchd | head -1)
    if [[ -n "$OVS_PID" ]]; then
        CPU_OVS=$(ps -p "$OVS_PID" -o %cpu= 2>/dev/null | tr -d ' ')
    else
        CPU_OVS=0
    fi

    # Temperatura (RPi)
    TEMP="N/A"
    if [[ -f /sys/class/thermal/thermal_zone0/temp ]]; then
        TEMP_RAW=$(cat /sys/class/thermal/thermal_zone0/temp)
        TEMP=$(echo "scale=1; $TEMP_RAW / 1000" | bc)
    fi

    # Paquetes RX/TX
    RX=$(cat /sys/class/net/${IFACE}/statistics/rx_packets 2>/dev/null || echo 0)
    TX=$(cat /sys/class/net/${IFACE}/statistics/tx_packets 2>/dev/null || echo 0)
    RX_RATE=$((RX - PREV_RX))
    TX_RATE=$((TX - PREV_TX))
    PREV_RX=$RX
    PREV_TX=$TX

    echo "$ELAPSED,$CPU_TOTAL,$CPU_OVS,$TEMP,$RX_RATE,$TX_RATE" >> "$OUTPUT"
    echo "t=${ELAPSED}s | CPU=${CPU_TOTAL}% OVS=${CPU_OVS}% Temp=${TEMP}°C RX=${RX_RATE}pkt/s"

    sleep 1
done

echo "Monitor finalizado. CSV: $OUTPUT"
