import numpy as np
import math

class SoftwareSwitchJitterModel:
    """
    Modelo Empírico de Varianza de Servicio para Switches de Clase Software.
    Implementa interpolación log-lineal basándose EXCLUSIVAMENTE en:
    [1] Emmerich et al. (2018) - Tabla 2 (Escenarios pNIC: P1, P2, P3 y Overload).
    """
    
    def __init__(self):
        # Eje X: Utilización de la CPU (rho = Load [%] / 100)
        # P1: 2.3%, P2: 14.0%, P3: 60.5%, Overload: 99%-100%
        self.rho_points = np.array([0.0, 0.023, 0.140, 0.605, 0.99, 1.0])
        
        # Eje Y: C^2[S] calculado empíricamente (Std.Dev / Average)^2
        self.cs2_points = np.array([
            0.0847, # Base teórica en reposo
            0.0847, # Emmerich P1: Distribución Normal
            0.1565, # Emmerich P2: Distribución Uniforme (ITR)
            0.2675, # Emmerich P3: Superposición con picos (NAPI Poll)
            0.4500, # Overload: Colapso del scheduler (Latencias > 1ms)
            0.4500  # Hard limit
        ])
        
        # Trabajamos en espacio logarítmico para interpolación natural de varianza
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
    
    print(f"{'Carga (rho)':<15} | {'C^2[S] Proyectado':<20} | {'Comportamiento Físico (Emmerich)'}")
    print("-" * 75)
    
    test_rhos = [0.01, 0.10, 0.30, 0.60, 0.85, 0.99]
    for r in test_rhos:
        cs2 = model.get_dynamic_cs2(r)
        
        if r <= 0.05: state = "P1: Distribución Normal (Sin ITR restrictivo)"
        elif r <= 0.30: state = "P2: Distribución Uniforme (ITR moderado)"
        elif r <= 0.80: state = "P3: Superposición NAPI (Poll + ITR límite)"
        else: state = "Overload: Colapso de CPU (Latencias ~1ms)"
            
        print(f"rho = {r:<9} | C^2[S] = {cs2:<13.4f} | {state}")
