# Sistema de Gestión Hospitalaria con Índice T-Tree y Distribución en PostgreSQL 18.6

Proyecto de Bases de Datos II que integra:
1. **Extensión nativa en C (`t_tree`)** registrada como Access Method de PostgreSQL 18.6 (`USING ttree`) con soporte de igualdad (`=`) y rango (`<, <=, =, >=, >`).
2. **Suite de Benchmark** (`D1`, `D2`, `D3` sobre `100k`, `500k`, `1M`) comparando `Sin Índice` vs `B-tree` vs `T-Tree` en `BUILD`, `W1`, `W2`, `W3`, `W4`.
3. **Entorno Distribuido de 3 Nodos Docker (`A`, `B`, `C`)** con latencias `A-B=20ms`, `A-C=40ms`, `B-C=25ms`, `postgres_fdw`, comparación de fragmentación **Horizontal + Replicación de Catálogos (E1)** vs **Vertical + Centralizada (E2)**, carga 70% lecturas / 30% escrituras, cambio de concentración de accesos y fallo de nodo.
4. **Aplicación Hospitalaria Full-Stack** (Node.js + Express + Prisma ORM + React/Vite).

---

## 1. Sistema Hospitalario (App + PostgreSQL con T-Tree)

```bash
docker compose up --build
```

| Servicio | URL / Puerto | Descripción |
| :--- | :--- | :--- |
| **Frontend Web** | `http://localhost:5173` | Interfaz React + Vite |
| **Backend API** | `http://localhost:3000` | API REST Express + Prisma |
| **PostgreSQL 18.6** | `localhost:5432` | DB `postgres` (`postgres` / `admin`) con `t_tree` |

### Verificación rápida de la extensión `t_tree` (Igualdad y Rango)

```bash
docker exec -i bd-parcial psql -U postgres -d postgres -f /tmp/extension/test_extension.sql
```

---

## 2. Suite Experimental de Indexación (`D1`, `D2`, `D3` + `W1..W4`)

### Generación reproducible de datasets y workloads (`SEED=42`, `ZIPF_ALPHA=1.2`)
- **D1:** `INTEGER` secuencial `1..N`.
- **D2:** `N` enteros aleatorios únicos en `[1, 10·N]` en orden aleatorio.
- **D3:** Datos base D2 con consultas `W1` y `W4` sesgadas mediante distribución **Zipf (`alpha=1.2`)**.
- **W1 / W2:** 10,000 búsquedas puntuales exitosas / no exitosas (`200` en `Sin Índice`).
- **W3:** Inserciones del `10%` adicional de `N`.
- **W4:** 1,000 búsquedas por rango (`50` en `Sin Índice`), ancho `100` en D1 y `1000` en D2/D3 (~100 filas por consulta).

Con el contenedor `bd-parcial` activo:

```bash
python experiments/scripts/generate_data.py
python experiments/scripts/run_benchmark.py
```

Resultados generados en:
- `experiments/results/raw.csv`
- `experiments/results/BENCHMARK_RESULTADOS.md`

---

## 3. Entorno Distribuido (3 Nodos Docker + Latencias)

### Levantar los 3 nodos (`pg-node-a`, `pg-node-b`, `pg-node-c`)
```bash
docker compose -f docker-compose.distributed.yml up -d --build
```

| Nodo | Contenedor | IP Red Docker | Puerto Host | Fragmento E1 (Horizontal) |
| :--- | :--- | :--- | :--- | :--- |
| **A** | `pg-node-a` | `172.28.0.11` | `5433` | Sede Norte (`id_departamento` 1..10, 333,333 citas) + Catálogos replicados |
| **B** | `pg-node-b` | `172.28.0.12` | `5434` | Sede Centro (`id_departamento` 11..20, 333,333 citas) + Catálogos replicados |
| **C** | `pg-node-c` | `172.28.0.13` | `5435` | Sede Sur (`id_departamento` 21..30, 333,334 citas) + Catálogos replicados |

### Ejecutar experimentos distribuidos (Latencias `20/40/25ms`, E1 vs E2, 70R/30W, Hotspot, B-tree vs T-Tree y Fallo de Nodo)

```bash
python distributed/run_distributed.py
```

Resultados generados en:
- `experiments/results/distributed_raw.csv`
- `experiments/results/DISTRIBUCION_RESULTADOS.md`

Para detener el clúster distribuido:
```bash
docker compose -f docker-compose.distributed.yml down -v
```
