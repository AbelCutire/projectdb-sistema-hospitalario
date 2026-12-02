# Resultados del Escenario Distribuido (3 Nodos PostgreSQL 18.6)

**Fecha:** 2026-12-02 07:00:38
**Red `tc netem` activa:** Si
**Latencias medidas (`ping`):** A-B = `rtt min/avg/max/mdev = 20.947/41.011/56.051/14.765 ms` | A-C = `rtt min/avg/max/mdev = 40.713/52.567/76.130/16.661 ms` | B-C = `rtt min/avg/max/mdev = 25.244/34.304/52.163/12.628 ms`

## 1. Diseno Distribuido
- **Esquema (5 relaciones vinculadas):** `departamento` (30), `especialidad` (20), `doctor` (1,000), `paciente` (100,000), `cita` (**1,000,000 filas**).
- **Estrategia E1 (Recomendada):** Fragmentacion **Horizontal** por sede (`id_departamento` 1..10 en A, 11..20 en B, 21..30 en C) + **Replicacion** de catalogos (`departamento`, `especialidad`, `doctor`) en los 3 nodos.
- **Estrategia E2 (Comparacion):** Fragmentacion **Vertical** de `cita` (`cita_core` en A, `cita_finanzas` en B, `cita_notas` en C) con catalogos **sin replicar** centralizados en A.

## 2. Comparacion E1 vs E2 (Carga 70% Lecturas / 30% Escrituras)

| Estrategia | Experimento | Mediana (ms) | Media (ms) | Std (ms) |
|------------|-------------|--------------|------------|----------|
| E1_Horizontal_Replicado | Local_A_70R30W | 361.92 | 358.67 | 27.49 |
| E1_Horizontal_Replicado | Balanceado_33_33_33_70R30W | 13122.80 | 13101.72 | 178.26 |
| E1_Horizontal_Replicado | Hotspot_80pct_C_70R30W | 22909.48 | 22970.24 | 271.10 |
| E1_Horizontal_Replicado | Join_MultiNodo_Global | 1445.04 | 1466.55 | 45.63 |
| E2_Vertical_Centralizado | Global_70R30W | 40265.20 | 40178.88 | 521.62 |

## 3. B-tree vs T-Tree en Fragmento Local (Nodo A, 333,333 filas)

| Indice | Operacion | Mediana (ms) | Media (ms) |
|--------|-----------|--------------|------------|
| B-tree | 1,000 busquedas puntuales | 13.89 | 13.88 |
| T-Tree | 1,000 busquedas puntuales | 8.04 | 8.06 |
| B-tree | 200 busquedas por rango | 13.00 | 12.22 |
| T-Tree | 200 busquedas por rango | 9.09 | 9.68 |

## 4. Indisponibilidad de Nodo (`pg-node-c` detenido)
- **E1 Nodo A (local + catalogos replicados):** OK
- **E1 Nodo B (remoto + catalogos replicados):** OK
- **E1 Nodo C (fragmento Sur):** OK
- **E2 Reconstruccion completa de `cita`:** OK