import math

# --- PARÁMETROS DE DIMENSIONAMIENTO FRONTHAUL 5G ---
W_TARGET_SEC = 285*(10**-6)  # 500 microsegundos /milisengunods
P_PERCENTILE = 0.99    # Percentil 99%
C2T_VARIABILITY = 1.0  # Fijo por agregación de Poisson (Whitt, 1983)
TARGET_RHO = 0.80      # Fijamos la carga al 80%

# --- CAPACIDADES DE HARDWARE (mu) ---
ZODIAC_MU = 100000     
NEC_MU = 131000000     

print(f"{'Hardware':<10} | {'Mu (Capacidad)':<15} | {'Lambda Asignada':<18} | {'Rho (%)':<8} | {'Cs_max (Límite)':<15}")
print("-" * 75)

for hw_name, mu in [("Zodiac", ZODIAC_MU), ("NEC", NEC_MU)]:
    # Para asegurar exactamente un 80% de carga, calculamos la lambda correspondiente a cada switch
    lambda_p = mu * TARGET_RHO 
    
    rho = lambda_p / mu 
    
    if rho >= 1: 
        cs_max_str = "FALLA (Overload)"
    else:
        es = 1 / mu 
        factor_interno = rho / (1 - P_PERCENTILE)
        
        if factor_interno <= 0:
            cs_max_str = "Error Matemático"
        else:
            log_factor = math.log(factor_interno)
            
            if log_factor <= 0:
                cs_max_str = "Inmune (Cola = 0)"
            else:
                c2s_max = ( (2 * W_TARGET_SEC * (1 - rho)) / (es * log_factor) ) - C2T_VARIABILITY
                
                if c2s_max < 0:
                    cs_max_str = "SLA Imposible"
                else:
                    cs_max_str = f"{c2s_max:,.2f}"
        
    print(f"{hw_name:<10} | {mu:<15} | {lambda_p:<18.0f} | {rho*100:>6.1f}% | {cs_max_str:<15}")
