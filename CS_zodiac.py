import numpy as np
import math

class SoftwareSwitchJitterModel:
    """
    Modelo Empírico de Varianza de Servicio para Switches de Clase Software (Zodiac FX / OvS).
    Implementa interpolación log-lineal sobre puntos de anclaje de literatura Q1.
    [1] Dürr & Kohler (2014) - Tabla 2 y Tabla 6.
    [2] Emmerich et al. (2018) - Tabla 2 (P1, P2, P3 y Overload).
    """
    
    def __init__(self):
        # Eje X: Utilización de la CPU (rho = lambda / mu)
        self.rho_points = np.array([0.0, 0.15, 0.60, 0.85, 0.99, 1.0])
        
        # Eje Y: C^2[S] Empírico de Literatura
        self.cs2_points = np.array([
            0.12,   # Base: Dürr Tabla 2 (Frames pequeños, sin carga)
            0.16,   # Emmerich P2 (ITR moderado)
            0.27,   # Emmerich P3 (ITR agresivo, CPU empezando a saturar)
            5.79,   # Inflexión: Threshold de thrashing de kernel
            24.01,  # Overload: Dürr Tabla 6 (Colapso estocástico)
            24.01   # Hard limit
        ])
        
        # Trabajamos en espacio logarítmico para capturar la explosión exponencial
        # Se suma un epsilon (1e-6) por seguridad matemática
        self.log_cs2_points = np.log(self.cs2_points + 1e-6)

    def get_dynamic_cs2(self, rho: float) -> float:
        """
        Retorna el C^2[S] esperado para una utilización dada usando interpolación log-lineal.
        """
        # Guardas de seguridad para la utilización
        rho_clipped = max(0.0, min(rho, 1.0))
        
        # Interpolación lineal en el espacio logarítmico
        interp_log_cs2 = np.interp(rho_clipped, self.rho_points, self.log_cs2_points)
        
        # Retorno al espacio lineal
        return math.exp(interp_log_cs2) - 1e-6

# ==========================================
# EJEMPLO DE PRUEBA (STANDALONE)
# ==========================================
if __name__ == "__main__":
    model = SoftwareSwitchJitterModel()
    
    print(f"{'Carga (rho)':<15} | {'C^2[S] Proyectado':<20} | {'Comportamiento Físico'}")
    print("-" * 65)
    
    test_rhos = [0.05, 0.30, 0.60, 0.80, 0.95, 0.99]
    for r in test_rhos:
        cs2 = model.get_dynamic_cs2(r)
        
        if r < 0.20: state = "Estable (1 interrupción/paquete)"
        elif r < 0.70: state = "Batching (NAPI / ITR activo)"
        elif r < 0.90: state = "Saturación de CPU inminente"
        else: state = "Colapso estocástico (Overload)"
            
        print(f"rho = {r:<9} | C^2[S] = {cs2:<13.4f} | {state}")
