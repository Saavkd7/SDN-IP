# Caracterización empírica C²[S] — OVS / Raspberry Pi
## Marco teórico: Whitt (1983) QNA — nivel de dispositivo

---

## Distinción fundamental

```
PEREZ (2018)  →  nivel de RED
  Toma C²[S] del dispositivo y lo usa para calcular el presupuesto
  SLA de extremo a extremo en nodos héroe con flujos de rescate.
  Usa la cota exponencial (Perez Ec. 7) para el percentil W_q^(p).

ESTE EXPERIMENTO  →  nivel de DISPOSITIVO
  Mide C²[S] del switch OVS/RPi en aislamiento.
  Usa la Ec. 5 de Whitt directamente (Allen-Cunneen G/G/1).
  El resultado es el cs2_real que entra en is_hardware_viable().
```

---

## Ecuaciones de Whitt (1983) usadas

### Ec. 5 — Tiempo medio de espera G/G/1 (Allen-Cunneen)
```
E[W_q] ≈ (C²[A] + C²[S]) / 2  ·  E[S] · ρ/(1-ρ)
```

**Invertida para obtener C²[S]:**
```
C²[S] = 2·E[W_q]·(1-ρ) / (E[S]·ρ)  −  C²[A]
```

### Definición directa (válida a toda carga)
```
C²[S] = Var(S) / (E[S])²
```
A baja carga (ρ→0) el sojourn ≈ S, entonces:
```
C²[S] ≈ Var(RTT/2) / (E[RTT/2])²
```

### Ec. 4 — Proceso de salida del dispositivo
```
C²[D] ≈ (1 − ρ²)·C²[A]  +  ρ²·C²[S]
```

---

## Por qué dos modos de generador

| Modo | C²[A] | Modelo G/G/1 | Para qué sirve |
|------|-------|--------------|----------------|
| `det` | 0 | D/G/1 | Toda variación observada viene de C²[S] del OVS |
| `poi` | 1 | M/G/1 | Caso conservador estándar QNA |

Comparar los dos resultados confirma que el modelo es consistente.

---

## Topología

```
RPi-1 (10.0.0.1)          RPi-2 (10.0.0.2)
┌─────────────────┐        ┌──────────────────────┐
│ traffic_gen.py  │──eth0──│ OVS bridge br0        │
│ λ pkt/s        │        │ flujo: in_port → out  │
│ mide RTT_i     │◄───────│ (loopback L2)         │
└─────────────────┘        └──────────────────────┘

RTT_i = 2·d + T_i   donde T_i = W_q_i + S_i (sojourn en OVS)
E[S]  = E[T] a ρ→0  (sin cola, T≈S)
```

---

## Pasos de ejecución

### 1. Setup (una sola vez)
```bash
# En RPi-1:
sudo bash setup_ovs.sh generator

# En RPi-2:
sudo bash setup_ovs.sh switch
```

### 2. Verificar OVS (en RPi-2)
```bash
ovs-vsctl show
ovs-ofctl dump-flows br0
# Debe mostrar: in_port=eth0, actions=output:eth0
```

### 3. Iniciar monitor CPU (en RPi-2, terminal separada)
```bash
bash cpu_monitor.sh 600
```

### 4. Correr experimento completo (en RPi-1)
```bash
bash run_experiment.sh 10.0.0.2
```

### 5. Ver resultados
```bash
# CSV con todas las métricas:
cat results/cs2_whitt_summary.csv

# Gráficas:
results/cs2_whitt_analysis.png
```

---

## Archivos

| Archivo | Propósito |
|---------|-----------|
| `setup_ovs.sh` | Instala OVS, configura bridge + regla loopback |
| `traffic_gen.py` | Genera UDP a tasa λ, modo det/poi (C²[A] conocido) |
| `ovs_loopback_server.py` | Alternativa eco UDP en capa 7 |
| `run_experiment.sh` | Barrido de tasas en ambos modos |
| `cpu_monitor.sh` | Registra CPU/temp en RPi-2 |
| `compute_cs2.py` | Aplica Whitt Ec. 5 y Ec. 4, genera tabla + gráficas |
