#!/bin/bash
# run_kevin.sh — Sequential 3-topology sweep → results in kevin/
# Runs Abilene → GÉANT → Nobel-Germany sequentially to avoid config.json race condition.

set -e
PROJ="/mnt/mainvolume/Backup/PROJECTS/SDN-IP/Hybrid+Network"
VENV="$HOME/.pyenv/versions/SDNLab/bin/python3"
cd "$PROJ"

run_topology() {
    local name="$1"
    local config="$2"
    local outdir="$PROJ/kevin/$name"
    local logfile="$outdir/run.log"

    echo ""
    echo "============================================================"
    echo "  START: $name  [$(date '+%Y-%m-%d %H:%M:%S')]"
    echo "============================================================"

    cp "$config" config.json
    $VENV -u MCS.py 2>&1 | tee "$logfile"

    if [ -f "Network_Optimization_Results.xlsx" ]; then
        mv "Network_Optimization_Results.xlsx" "$outdir/Network_Optimization_Results.xlsx"
        echo "[OK] $name results saved to kevin/$name/"
    else
        echo "[ERROR] No Excel file found for $name — check $logfile"
    fi

    echo "  END: $name  [$(date '+%Y-%m-%d %H:%M:%S')]"
}

echo "=========================================================="
echo "  KEVIN SWEEP — 3 topologies with updated MCS.py"
echo "  Start: $(date '+%Y-%m-%d %H:%M:%S')"
echo "=========================================================="

run_topology "Abilene"      "$PROJ/config_abilene.json"
run_topology "Geant"        "$PROJ/config_geant.json"
run_topology "Nobel-Germany" "$PROJ/config_nobel.json"

echo ""
echo "=========================================================="
echo "  ALL DONE: $(date '+%Y-%m-%d %H:%M:%S')"
echo "  Results in: kevin/Abilene/ | kevin/Geant/ | kevin/Nobel-Germany/"
echo "=========================================================="
