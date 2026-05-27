#!/bin/bash
# =============================================================================
# run_experiment.sh  —  Experimento de caracterización G/G/1 (Whitt 1983 QNA)
#
# Objetivo: medir C²[S] del dispositivo OVS/RPi en aislamiento.
#
# Se corre en dos modos de generador:
#   det  →  C²[A] = 0  (D/G/1): variación observada viene SOLO de C²[S]
#   poi  →  C²[A] = 1  (M/G/1): caso Poisson conservador
#
# Uso:
#   bash run_experiment.sh [IP_RPi2]
# =============================================================================

DST_IP="${1:-10.0.0.2}"
PORT=5005
PKT_SIZE=256
PKT_COUNT=3000
RESULTS_DIR="results"

mkdir -p "$RESULTS_DIR"

# --- Leer max_pps medido por find_max_pps.py ---
MAX_PPS_FILE="$RESULTS_DIR/max_pps.txt"
if [[ ! -f "$MAX_PPS_FILE" ]]; then
    echo "ERROR: no se encontró $MAX_PPS_FILE"
    echo "Corre primero: python3 find_max_pps.py --dst $DST_IP"
    exit 1
fi
MAX_PPS=$(cat "$MAX_PPS_FILE" | tr -d '[:space:]')
echo "Max PPS del dispositivo: $MAX_PPS pkt/s"

# Tasas = porcentajes de max_pps → cubre ρ ∈ {0.05 … 0.95}
RATES=(
    $(echo "$MAX_PPS * 0.05 / 1" | bc)
    $(echo "$MAX_PPS * 0.10 / 1" | bc)
    $(echo "$MAX_PPS * 0.25 / 1" | bc)
    $(echo "$MAX_PPS * 0.40 / 1" | bc)
    $(echo "$MAX_PPS * 0.55 / 1" | bc)
    $(echo "$MAX_PPS * 0.70 / 1" | bc)
    $(echo "$MAX_PPS * 0.85 / 1" | bc)
    $(echo "$MAX_PPS * 0.95 / 1" | bc)
)

mkdir -p "$RESULTS_DIR"

echo "============================================================"
echo "  Caracterización G/G/1 OVS  —  Whitt (1983) QNA"
echo "  Ecuación central: E[W_q] = (C²[A]+C²[S])/2 · E[S]·ρ/(1-ρ)"
echo "  Destino: $DST_IP    PKT_SIZE: $PKT_SIZE B"
echo "============================================================"

# --- Conectividad ---
if ! ping -c 2 -W 2 "$DST_IP" > /dev/null 2>&1; then
    echo "ERROR: $DST_IP no alcanzable. Verificar setup_ovs.sh."
    exit 1
fi
echo "Conectividad OK."

# --- Baseline: RTT mínimo sin carga → 2·d (propagation delay) ---
echo ""
echo "--- Midiendo baseline RTT (sin carga — ρ → 0) ---"
echo "Este valor = 2·d, necesario para estimar E[S] del dispositivo."
> "$RESULTS_DIR/baseline_rtt_ms.txt"
for i in $(seq 1 50); do
    rtt=$(ping -c 1 -W 1 "$DST_IP" 2>/dev/null | grep "time=" | sed 's/.*time=//;s/ ms//')
    [[ -n "$rtt" ]] && echo "$rtt" >> "$RESULTS_DIR/baseline_rtt_ms.txt"
done
echo "Baseline guardado: $(wc -l < $RESULTS_DIR/baseline_rtt_ms.txt) muestras"

# --- Throughput máximo ---
echo ""
echo "--- Throughput máximo (iperf3 UDP) ---"
echo "Iniciar en RPi-2:  iperf3 -s"
read -p "¿iperf3 corriendo en RPi-2? [Enter para continuar, Ctrl+C para saltar]" _
iperf3 -c "$DST_IP" -u -b 500M -t 10 -J > "$RESULTS_DIR/iperf3_max.json" 2>&1 && \
    echo "iperf3 completado." || echo "iperf3 falló (omitido)."

# --- Barrido modo determinístico (C²[A] = 0, D/G/1) ---
echo ""
echo "=== Modo DET (C²[A]=0): D/G/1 ==="
echo "Toda la variabilidad observada proviene de C²[S] del dispositivo."
for RATE in "${RATES[@]}"; do
    echo ""
    echo "  λ = $RATE pkt/s  (det)"
    python3 traffic_gen.py \
        --dst "$DST_IP" --port "$PORT" \
        --rate "$RATE" --count "$PKT_COUNT" \
        --size "$PKT_SIZE" --mode det \
        --tag "rate_${RATE}"
    sleep 2
done

# --- Barrido modo Poisson (C²[A] = 1, M/G/1) ---
echo ""
echo "=== Modo POI (C²[A]=1): M/G/1 ==="
echo "Caso conservador estándar QNA (Poisson)."
for RATE in "${RATES[@]}"; do
    echo ""
    echo "  λ = $RATE pkt/s  (poi)"
    python3 traffic_gen.py \
        --dst "$DST_IP" --port "$PORT" \
        --rate "$RATE" --count "$PKT_COUNT" \
        --size "$PKT_SIZE" --mode poi \
        --tag "rate_${RATE}_poi"
    sleep 2
done

# --- Análisis ---
echo ""
echo "============================================================"
echo "  Calculando C²[S] con Whitt (1983) Ec. 5 + Ec. 4..."
echo "============================================================"

echo ""
echo "--- Modo DET (C²[A]=0) ---"
python3 compute_cs2.py \
    --results-dir "$RESULTS_DIR" \
    --pkt-size "$PKT_SIZE" \
    --ca2 0.0

echo ""
echo "--- Modo POI (C²[A]=1) ---"
python3 compute_cs2.py \
    --results-dir "$RESULTS_DIR" \
    --pkt-size "$PKT_SIZE" \
    --ca2 1.0

echo ""
echo "Experimento completo. Resultados en: $RESULTS_DIR/"
