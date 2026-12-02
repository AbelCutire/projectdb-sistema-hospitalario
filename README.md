# Sistema de Gestión Hospitalaria con Índice T-Tree y Distribución en PostgreSQL

Sistema integral para la administración clínica, farmacéutica y operativa de centros de salud, que incorpora un motor de indexación nativo en C (**T-Tree**) integrado como extensión personalizada (`Access Method`) en **PostgreSQL 18.6**, una suite formal de experimentación comparativa (**Sin Índice vs B-Tree vs T-Tree**) y un entorno distribuido de **3 nodos Docker** con latencias controladas, todo completamente contenedorizado con **Docker**.

---

## Arquitectura General: Cómo Funciona Todo

El proyecto se divide en cuatro bloques coordinados:

1. **Extensión Nativa `t_tree` en C ([`backend/extension/`](backend/extension/)):**
   * Implementa un **T-Tree** (Lehman & Carey, 1986) directamente dentro del motor de PostgreSQL 18 mediante la API nativa `IndexAmRoutine` (`t_tree.h`, `t_tree.c`, `t_tree--1.0.sql`).
   * Cada nodo almacena hasta `MAX_KEYS = 4` claves ordenadas (`TEntry`: clave `int32` + puntero físico a tupla `ItemPointerData tid`) y mantiene balanceo **AVL** mediante rotaciones simples y dobles (`rotate_left`, `rotate_right`, `rebalance`).
   * Toda la memoria del árbol se asigna en un contexto aislado de PostgreSQL en RAM (`TTreeContext` bajo `TopMemoryContext`).
   * Soporta las **5 estrategias de comparación** (`<`, `<=`, `=`, `>=`, `>`) mediante un iterador in-order con pila (`TTreeScanState`, `push_left`, `node_lower_bound`), habilitando tanto búsquedas puntuales como búsquedas por rango (`BETWEEN`).
2. **Aplicación Hospitalaria Full-Stack ([`backend/`](backend/) y [`frontend/`](frontend/)):**
   * **Backend:** API REST en Node.js + Express + TypeScript con Prisma ORM (`schema.prisma`), migraciones automáticas y seeder inicial de datos clínicos y farmacéuticos.
   * **Frontend:** SPA en React 18 + Vite conectada al backend en el puerto `5173`.
3. **Suite Formal de Experimentación ([`experiments/`](experiments/)):**
   * Generador determinista (`generate_data.py`) y orquestador de benchmark (`run_benchmark.py`) que comparan **Sin Índice**, **B-tree** y **T-Tree** sobre `100,000`, `500,000` y `1,000,000` registros en los datasets **D1**, **D2** y **D3** y cargas **W1..W4**.
4. **Clúster Distribuido de 3 Nodos ([`distributed/`](distributed/) y [`docker-compose.distributed.yml`](docker-compose.distributed.yml)):**
   * Tres instancias independientes de PostgreSQL 18.6 (`pg-node-a`, `pg-node-b`, `pg-node-c`) interconectadas vía `postgres_fdw` con latencias de red `A-B = 20 ms`, `A-C = 40 ms` y `B-C = 25 ms`, evaluando fragmentación **Horizontal + Replicación** frente a **Vertical + Centralizada** sobre 1,000,000 de citas hospitalarias.

---

## 1. Inicio con Docker 

### Requisitos Previos
* [Docker Desktop](https://www.docker.com/products/docker-desktop/) activo (`Engine running`) con Docker Compose v2.
* Python 3.10+ (para ejecutar los scripts de benchmark y distribución).
* Puertos libres en host: `5173` (Frontend), `3000` (Backend), `5432` (PostgreSQL principal), `5433–5435` (Nodos distribuidos A, B, C).

### Iniciar el Sistema Hospitalario + PostgreSQL con T-Tree

En la raíz del proyecto:

```powershell
docker compose up -d --build
```

*(Si ya existían contenedores antiguos con los mismos nombres y aparece conflicto de nombre, limpia primero con `docker compose down --remove-orphans` y `docker rm -f bd-parcial hospital-backend hospital-frontend`, y vuelve a ejecutar `docker compose up -d --build`.)*

Este comando automáticamente:
1. Compila e instala la extensión nativa en C **`t_tree`** (`t_tree.so`, `.control`, `--1.0.sql`) dentro de PostgreSQL 18.6.
2. Inicia PostgreSQL y ejecuta `CREATE EXTENSION IF NOT EXISTS t_tree;`.
3. Aplica el esquema con Prisma (`npx prisma db push`) y corre el seeder inicial.
4. Levanta el Backend API (`hospital-backend`) y el Frontend Web (`hospital-frontend`).

### URLs, Puertos y Credenciales

| Servicio | URL / Host | Puerto | Descripción |
| :--- | :--- | :--- | :--- |
| **Frontend Web** | [http://localhost:5173](http://localhost:5173) | `5173` | Interfaz de usuario SPA (React 18 + Vite) |
| **Backend API** | [http://localhost:3000](http://localhost:3000) | `3000` | API REST (Express + TypeScript + Prisma) |
| **Health Check** | [http://localhost:3000/health](http://localhost:3000/health) | `3000` | Verificación de conexión Backend ↔ PostgreSQL |
| **PostgreSQL 18.6** | `localhost:5432` | `5432` | Base de datos `postgres` con extensión `t_tree` |

*Credenciales por defecto de PostgreSQL:* Usuario `postgres` | Contraseña `admin` | Base `postgres`.

### Detener el Sistema Principal

```powershell
docker compose down
```
Para detener y eliminar también los volúmenes de datos:
```powershell
docker compose down -v
```

---

## 2. Secuencia de Pruebas y Qué Muestra Cada Una

### Paso A: Verificación rápida automatizada de `t_tree`
Con `bd-parcial` activo, ejecuta el script de prueba incluido en la extensión:

```powershell
docker exec -i bd-parcial psql -U postgres -d postgres -f /tmp/extension/test_extension.sql
```

**Qué ejecuta y qué muestra:**
* Crea una tabla con `100,000` filas y construye `CREATE INDEX idx_prueba_ttree ON prueba_ttree USING ttree (codigo);`.
* Ejecuta `EXPLAIN ANALYZE` para igualdad (`WHERE codigo = 50000`) y para rango (`WHERE codigo BETWEEN 10000 AND 10100`), mostrando **`Index Scan using idx_prueba_ttree`** (prueba de que el optimizador de PostgreSQL usa tu índice en C).
* Inserta dinámicamente la clave `100001` y la consulta de inmediato para validar `ttree_insert_tuple`.
* Consulta `pg_backend_memory_contexts WHERE name = 'TTreeContext'` para mostrar los bytes exactos ocupados en RAM por el árbol.

---

### Paso B: Pruebas interactivas manuales en `psql`
Puedes entrar directamente al motor PostgreSQL:

```powershell
docker exec -it bd-parcial psql -U postgres -d postgres
```

Y ejecutar manualmente pruebas de igualdad, rango, inserción y eliminación individual:

```sql
-- 1. Crear tabla con 100,000 registros
CREATE TABLE prueba_t (id serial primary key, codigo int);
INSERT INTO prueba_t (codigo) SELECT (random() * 1000000)::int FROM generate_series(1, 100000);

-- 2. Crear el índice T-Tree nativo
CREATE INDEX idx_prueba_ttree ON prueba_t USING ttree (codigo);

-- 3. Forzar uso de índice y verificar búsqueda puntual (=) y por rango (BETWEEN)
SET enable_seqscan = off;
SET enable_bitmapscan = off;
EXPLAIN ANALYZE SELECT * FROM prueba_t WHERE codigo = 50000;
EXPLAIN ANALYZE SELECT * FROM prueba_t WHERE codigo BETWEEN 50000 AND 51000;

-- 4. Pruebas de inserción y eliminación individual
SELECT * FROM prueba_t ORDER BY id DESC LIMIT 3;
INSERT INTO prueba_t (codigo) VALUES (999999) RETURNING *;
SELECT * FROM prueba_t WHERE codigo = 999999;
DELETE FROM prueba_t WHERE codigo = 999999 RETURNING *;
SELECT * FROM prueba_t WHERE codigo = 999999;

-- 5. Ver memoria exacta del árbol en RAM y limpiar
SELECT name, used_bytes, total_bytes FROM pg_backend_memory_contexts WHERE name = 'TTreeContext';
DROP TABLE prueba_t;
\q
```

**Qué demuestra:** Confirma en vivo el plan de ejecución (`Index Scan`), el funcionamiento de inserciones DML incrementales (`ttree_insert_tuple`), la visibilidad MVCC de PostgreSQL al borrar registros en el heap y el consumo de memoria en `TTreeContext`. *(Nota: si un `EXPLAIN` abre el paginador `(END)`, se sale presionando la tecla **`q`**.)*

---

### Paso C: Benchmark Rápido desde el Backend (TypeScript + Prisma)
Compara un escaneo secuencial contra el índice `USING ttree` sobre `100,000` registros de la tabla hospitalaria `medicamento`:

```powershell
docker compose exec backend npm run benchmark
```

**Qué muestra:** Una tabla comparativa directa en consola con el `Execution Time (ms)` de `Secuencial` frente a `T-Tree (C)` para la consulta `SELECT * FROM medicamento WHERE codigo = 50000;`.

---

## 3. Suite Formal de Benchmark (`experiments/`)

Evalúa el rendimiento algorítmico completo frente a tres tamaños de datos (**`N = 100,000`**, **`500,000`** y **`1,000,000`**) con **1 repetición de calentamiento (`warmup`) + 5 repeticiones medidas**, `SET jit = off` y `SET max_parallel_workers_per_gather = 0`.

### Secuencia de Ejecución

```powershell
# 1. Generar todos los datasets y cargas de trabajo deterministas (SEED=42)
python experiments/scripts/generate_data.py

# 2. Ejecutar el benchmark completo contra PostgreSQL (bd-parcial debe estar activo)
python experiments/scripts/run_benchmark.py
```

*Opciones útiles si deseas correr un subconjunto rápido:*
```powershell
python experiments/scripts/run_benchmark.py --datasets D1 D2 --sizes 100000 500000 --reps 3
```

---

### Qué es y qué muestra cada Dataset (`D1`, `D2`, `D3`)

| Dataset | Tipo y Distribución de Datos | Propósito Experimental y Qué Muestra |
| :--- | :--- | :--- |
| **`D1`** | `INTEGER` secuencial único (`1..N`) | **Caso ordenado / crítico para rotaciones:** Todas las claves entran en orden estrictamente creciente hacia la rama derecha. Muestra el costo continuo de rebalanceo AVL en `T-Tree` frente al llenado empaquetado secuencial de páginas en `B-tree`. |
| **`D2`** | `INTEGER` aleatorio único en `[1, 10·N]` en orden aleatorio (`SEED=42`) | **Caso estándar uniforme (línea base imparcial):** Simula inserciones y búsquedas uniformemente distribuidas sin sesgo de orden. Permite comparar la profundidad, saltos de punteros y localidad de caché entre `T-Tree` y `B-tree`. |
| **`D3`** | Datos base `D2` con consultas sesgadas por distribución **Zipf (`alpha=1.2`)** | **Caso de acceso sesgado / *hotspot*:** Una pequeña fracción de claves concentra la mayoría de las consultas `W1` y `W4`. Muestra cómo responden las estructuras ante alta localidad temporal y uso repetido de caché/nodos calientes. |

---

### Qué es y qué muestra cada Escenario (`[A]`, `[B]`, `[C]`)

| Escenario | Método en PostgreSQL | Qué Representa y Qué Muestra |
| :--- | :--- | :--- |
| **`[A]` Sin Índice** | `Seq Scan` (`enable_indexscan = off`) | Línea base $\mathcal{O}(N)$ de recorrido completo de tabla (*heap scan*). Usa submuestra de `200` consultas en `W1/W2` y `50` en `W4` para medir latencia por consulta ($\mu\text{s/op}$) sin tardar horas. |
| **`[B]` B-tree** | `CREATE INDEX ... USING btree` | Estándar industrial $\mathcal{O}(\log N)$ en disco de PostgreSQL (páginas de 8 KB en `shared_buffers`, persistente y multi-sesión). |
| **`[C]` T-Tree** | `CREATE INDEX ... USING ttree` | Implementación propia en C puro residente en memoria (`TTreeContext`). Ejecuta `BUILD`, `W1`, `W2`, `W4` y `W3` dentro de **una misma sesión** `psql` usando exactamente las mismas sentencias SQL que `B-tree`. |

---

### Qué es y qué muestra cada Workload (`BUILD`, `W1`–`W4`)

| Workload | Operación y Cantidad | Qué Mide y Qué Muestra |
| :--- | :--- | :--- |
| **`BUILD`** | `CREATE INDEX` sobre las `N` filas iniciales | Tiempo total (ms) de construcción completa del índice desde el heap (`table_index_build_scan` en C para `T-Tree` vs construcción masiva de `B-tree`). |
| **`W1`** | **10,000** búsquedas puntuales exitosas (`WHERE id = k`) | Latencia total (ms) y promedio por consulta ($\mu\text{s/op}$) cuando la clave **sí existe**. Verifica que `hits = 10,000`. |
| **`W2`** | **10,000** búsquedas puntuales no exitosas (`WHERE id = k`) | Peor caso de búsqueda puntual: obliga a descender hasta la hoja donde debería estar la clave para confirmar su ausencia (`hits = 0`). |
| **`W3`** | **10% de `N`** inserciones nuevas (`10k`, `50k`, `100k`) | Costo incremental DML (`INSERT INTO bench_data`): mide el *overhead* de insertar fila a fila, dividir/desplazar claves y rebalancear nodos dinámicamente (`T-Tree`) frente a actualización de páginas/WAL (`B-tree`) y tabla sin índice (`W3_heap`). |
| **`W4`** | **1,000** búsquedas por rango (`WHERE id >= lo AND id <= hi`) | Evalúa el recorrido ordenado in-order del `T-Tree` (`push_left` + pila). Usa selectividad controlada (~100 tuplas por consulta: ancho `100` en `D1` y `1000` en `D2/D3`, `0.01%–0.1%`) para garantizar `Index Scan` real en `B-tree` y `T-Tree`, verificando que ambos devuelvan exactamente la misma cantidad de filas. |

### Dónde ver los resultados del Benchmark
* **Informe completo en Markdown:** [`experiments/results/BENCHMARK_RESULTADOS.md`](experiments/results/BENCHMARK_RESULTADOS.md) *(incluye validación de correctitud, mediana, media, desviación estándar, coeficiente de variación CV, $\mu\text{s/op}$, tamaño en disco vs RAM en `TTreeContext` y salidas reales de `EXPLAIN ANALYZE`)*.
* **Datos crudos en CSV:** [`experiments/results/raw.csv`](experiments/results/raw.csv).

---

## 4. Entorno Distribuido (3 Nodos Docker + Latencias)

Implementa el escenario distribuido hospitalario sobre **3 contenedores PostgreSQL 18.6** independientes (`pg-node-a`, `pg-node-b`, `pg-node-c`), cada uno con la extensión `t_tree` y `postgres_fdw` habilitados.

### Esquema Hospitalario Distribuido (5 Relaciones Vinculadas)
* `departamento` (`30` filas — Sedes Norte `1..10`, Centro `11..20`, Sur `21..30`)
* `especialidad` (`20` filas)
* `doctor` (`1,000` filas)
* `paciente` (`100,000` filas)
* **`cita`** (**`1,000,000` de filas** — relación principal)

### Topología y Latencias Aplicadas

| Nodo | Contenedor | IP Docker | Puerto Host | Latencias entre Nodos (`tc netem` / RTT) |
| :--- | :--- | :--- | :--- | :--- |
| **A** | `pg-node-a` | `172.28.0.11` | `5433` | `A ↔ B = 20 ms` |
| **B** | `pg-node-b` | `172.28.0.12` | `5434` | `A ↔ C = 40 ms` |
| **C** | `pg-node-c` | `172.28.0.13` | `5435` | `B ↔ C = 25 ms` |

### Secuencia de Ejecución

```powershell
# 1. Levantar los 3 nodos PostgreSQL con t_tree y herramientas de red (iproute2/ping)
docker compose -f docker-compose.distributed.yml up -d --build

# 2. Aplicar latencias, poblar 1M de citas y correr las pruebas distribuidas (E1 vs E2)
python distributed/run_distributed.py
```

Para apagar el clúster distribuido al terminar:
```powershell
docker compose -f docker-compose.distributed.yml down -v
```

### Qué Estrategias Compara y Qué Muestra Cada Prueba

1. **Estrategia `E1` (Recomendada): Fragmentación Horizontal por Sede + Replicación de Catálogos**
   * `cita` (`1,000,000` filas) y `paciente` (`100,000` filas) se fragmentan horizontalmente por `id_departamento`: **Norte (`1..10`) en A**, **Centro (`11..20`) en B**, **Sur (`21..30`) en C**.
   * `departamento`, `especialidad` y `doctor` se **replican** en los 3 nodos para resolver `JOIN`s locales sin latencia de red.
2. **Estrategia `E2` (Comparación): Fragmentación Vertical + Catálogos Centralizados en A**
   * `cita` se divide verticalmente por columnas: `cita_core` + catálogos sin replicar en **A**, `cita_finanzas(costo_consulta)` en **B** y `cita_notas(observaciones)` en **C**.
   * **Qué muestra:** Demuestra el impacto severo de reconstruir registros vía `JOIN` remoto (`postgres_fdw`) cruzando los enlaces de `20 ms` y `40 ms` en cada operación.

**Pruebas que ejecuta `run_distributed.py` (5 repeticiones + 1 calentamiento, carga `70% lecturas / 30% escrituras`):**
* **`Local_A_70R30W`:** Operaciones 100% locales en Sede Norte (latencia mínima, `0` saltos remotos).
* **`Balanceado_33_33_33_70R30W`:** Tráfico repartido uniformemente entre A, B y C.
* **`Hotspot_80pct_C_70R30W`:** Cambio de concentración de accesos (`80%` hacia Nodo C desde A a través del enlace de `40 ms`), mostrando la sensibilidad a la asignación frente a la latencia.
* **`Join_MultiNodo_Global`:** Consulta agregada sobre `v_cita_global` (`A ∪ B ∪ C`) midiendo transferencia distribuida.
* **`B-tree vs T-Tree` en fragmento local:** Compara búsquedas puntuales (`1,000` consultas) y por rango (`200` consultas) sobre las `333,333` citas del Nodo A, mostrando cuándo conviene cada índice (`B-tree` para persistencia/FDW multi-sesión; `T-Tree` para lecturas rápidas en memoria dentro de sesión).
* **Indisponibilidad de Nodo (`pg-node-c` detenido):** Detiene `pg-node-c` con `docker stop` y verifica que en **`E1`** los nodos A y B siguen operando normalmente con sus catálogos replicados (solo cae la Sede Sur), mientras que en **`E2`** la reconstrucción completa de `cita` falla totalmente.

### Dónde ver los resultados Distribuidos
* **Informe distribuido en Markdown:** [`experiments/results/DISTRIBUCION_RESULTADOS.md`](experiments/results/DISTRIBUCION_RESULTADOS.md)
* **Datos crudos en CSV:** [`experiments/results/distributed_raw.csv`](experiments/results/distributed_raw.csv)

---

## 5. Estructura Principal del Repositorio

```text
├── Docker/
│   ├── Dockerfile                   # PostgreSQL 18.6 + compilacion t_tree (app principal)
│   ├── Dockerfile.node              # PostgreSQL 18.6 + t_tree + iproute2/ping (nodos A, B, C)
│   ├── Dockerfile.backend           # Backend Node.js / Prisma
│   └── Dockerfile.frontend          # Frontend React / Vite
├── backend/
│   ├── extension/
│   │   ├── t_tree.h                 # Estructuras, constantes y prototipos T-Tree
│   │   ├── t_tree.c                 # Implementacion AVL + IndexAmRoutine + scan por rango
│   │   ├── t_tree--1.0.sql          # Registro ACCESS METHOD ttree y 5 operadores (<,<=,=,>=,>)
│   │   ├── t_tree.control           # Metadatos extension PostgreSQL
│   │   ├── Makefile                 # Compilacion PGXS
│   │   └── test_extension.sql       # Prueba rapida de igualdad, rango y TTreeContext
│   ├── benchmark.ts                 # Benchmark rapido TypeScript sobre tabla medicamento
│   └── prisma/schema.prisma         # Modelo relacional completo del sistema hospitalario
├── distributed/
│   ├── apply_latencies.sh           # Reglas tc netem (A-B=20ms, A-C=40ms, B-C=25ms)
│   └── run_distributed.py           # Setup 3 nodos (1M citas) + experimentos E1 vs E2
├── experiments/
│   ├── scripts/
│   │   ├── generate_data.py         # Generador determinista D1, D2, D3 + W1..W4
│   │   └── run_benchmark.py         # Benchmark completo Sin Indice vs B-tree vs T-Tree
│   ├── workloads/                   # CSVs generados para las pruebas
│   └── results/                     # BENCHMARK_RESULTADOS.md, DISTRIBUCION_RESULTADOS.md y CSVs
├── docker-compose.yml               # Sistema hospitalario completo (bd-parcial, backend, frontend)
└── docker-compose.distributed.yml   # Cluster de 3 nodos distribuidos (pg-node-a, b, c)









# ==================================================
# 1. LEVANTAR EL SISTEMA HOSPITALARIO
# ==================================================

# Construir e iniciar PostgreSQL, Backend y Frontend
docker compose up -d --build

# Verificar los contenedores
docker compose ps

# Ver los registros
docker compose logs -f

# Abrir el sistema:
# http://localhost:5173

# Comprobar el backend:
# http://localhost:3000/health


# ==================================================
# 2. PROBAR POSTGRESQL Y LA EXTENSION T-TREE
# ==================================================

# Conectarse a PostgreSQL principal
docker exec -it bd-parcial psql -U postgres -d postgres

# Dentro de PostgreSQL:

# Crear tabla de prueba
CREATE TABLE prueba_t (
    id SERIAL PRIMARY KEY,
    codigo INT
);

# Insertar 100 000 registros
INSERT INTO prueba_t (codigo)
SELECT (random() * 1000000)::INT
FROM generate_series(1, 100000);

# Crear índice T-Tree
CREATE INDEX idx_prueba_ttree
ON prueba_t USING ttree (codigo);

# Comprobar búsqueda
EXPLAIN ANALYZE
SELECT * FROM prueba_t
WHERE codigo = 50000;

# Probar búsqueda por rango
EXPLAIN ANALYZE
SELECT * FROM prueba_t
WHERE codigo BETWEEN 100 AND 200;

# Salir de PostgreSQL
\q


# ==================================================
# 3. BENCHMARK RAPIDO DEL BACKEND
# ==================================================

# Ejecutar comparación de rendimiento
docker compose exec backend npm run benchmark


# ==================================================
# 4. BENCHMARK FORMAL: EXPERIMENTS
# ==================================================

# Generar datos y cargas de trabajo
python experiments/scripts/generate_data.py

# Ejecutar los experimentos
python experiments/scripts/run_benchmark.py

# Consultar los resultados generados
# experiments/results/BENCHMARK_RESULTADOS.md


# ==================================================
# 5. LEVANTAR LOS TRES NODOS DISTRIBUIDOS
# ==================================================

docker compose -f docker-compose.distributed.yml up -d --build

# Comprobar estado
docker compose -f docker-compose.distributed.yml ps

# Ver registros
docker compose -f docker-compose.distributed.yml logs -f


# ==================================================
# 6. CONECTARSE A LOS TRES NODOS
# ==================================================

# Nodo A
docker exec -it pg-node-a psql -U postgres -d hospital_dist

# Nodo B
docker exec -it pg-node-b psql -U postgres -d hospital_dist

# Nodo C
docker exec -it pg-node-c psql -U postgres -d hospital_dist

# Dentro de cada nodo:
SELECT inet_server_addr(), inet_server_port();


# ==================================================
# 7. PROBAR COMUNICACION ENTRE NODOS
# ==================================================

# A -> B
docker exec pg-node-a ping -c 10 172.28.0.12

# A -> C
docker exec pg-node-a ping -c 10 172.28.0.13

# B -> C
docker exec pg-node-b ping -c 10 172.28.0.13


# ==================================================
# 8. SIMULAR RETRASO DE RED
# ==================================================

# Agregar 100 ms de retraso en A
docker exec pg-node-a tc qdisc add dev eth0 root netem delay 100ms

# Medir latencia
docker exec pg-node-a ping -c 10 172.28.0.12

# Eliminar retraso
docker exec pg-node-a tc qdisc del dev eth0 root


# ==================================================
# 9. SIMULAR CAIDA DE UN NODO
# ==================================================

# Detener nodo B
docker stop pg-node-b

# Comprobar comunicación
docker exec pg-node-a ping -c 4 172.28.0.12

# Recuperar nodo B
docker start pg-node-b


# ==================================================
# 10. MONITOREAR LOS CONTENEDORES
# ==================================================

# Ver uso de CPU y memoria
docker stats

# Ver todos los contenedores
docker ps -a


# ==================================================
# 11. DETENER LOS SERVICIOS
# ==================================================

# Detener nodos distribuidos
docker compose -f docker-compose.distributed.yml down

# Detener sistema principal
docker compose down

# NO usar -v si quieres conservar los datos.







```






