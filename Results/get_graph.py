# ==========================================
# get_graph.py  —  figure generation entry-point
# ==========================================
import pandas as pd
import vis_utils
from sndlib_loader import SNDLibXMLParser
from MCS import get_config

if __name__ == "__main__":
    config      = get_config()
    filename    = config.get('topology', 'abilene.xml')
    xml_path    = filename if filename.startswith('Top/') else f'Top/{filename}'

    loader          = SNDLibXMLParser(xml_path)
    loader.xml_path = xml_path
    G_topology      = loader.get_graph()

    excel_path = "Network_Optimization_Results.xlsx"

    print(f'[INFO] Topology : {loader.xml_path}')
    print(f'[INFO] Data file: {excel_path}')

    try:
        df = pd.read_excel(excel_path, sheet_name='Master_Data')
        vis_utils.generate_all_figures(df, G_topology, target_burst=10)
    except FileNotFoundError:
        print(f'[ERROR] {excel_path} not found — run the simulation first.')
    except Exception as e:
        import traceback
        print(f'[ERROR] Pipeline failed:')
        traceback.print_exc()
