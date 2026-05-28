#!/bin/bash
# run_figures_kevin.sh — Generate figures for all 3 topologies → kevin/<topo>/Figures/
set -e
PROJ="/mnt/mainvolume/Backup/PROJECTS/SDN-IP/Hybrid+Network"
VENV="$HOME/.pyenv/versions/SDNLab/bin/python3"
cd "$PROJ"

gen_figures() {
    local name="$1"
    local config="$2"
    local xlsdir="$PROJ/kevin/$name"

    echo ""
    echo "============================================================"
    echo "  FIGURES: $name  [$(date '+%H:%M:%S')]"
    echo "============================================================"

    cp "$config" config.json
    cp "$xlsdir/Network_Optimization_Results.xlsx" Network_Optimization_Results.xlsx

    $VENV -u get_graph.py 2>&1 | tee "$xlsdir/figures.log"

    mkdir -p "$xlsdir/Figures"
    mv Q1_Figures/*.pdf "$xlsdir/Figures/" 2>/dev/null || true
    mv Q1_Figures/*.png "$xlsdir/Figures/" 2>/dev/null || true
    rmdir Q1_Figures 2>/dev/null || true

    echo "[OK] Figures → kevin/$name/Figures/"
    ls "$xlsdir/Figures/"
}

gen_figures "Abilene"       "$PROJ/config_abilene.json"
gen_figures "Geant"         "$PROJ/config_geant.json"
gen_figures "Nobel-Germany" "$PROJ/config_nobel.json"

echo ""
echo "=========================================================="
echo "  ALL FIGURES DONE: $(date '+%H:%M:%S')"
echo "=========================================================="
