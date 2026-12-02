#!/usr/bin/env python3
import argparse
import csv
import datetime
import os
import random
import statistics
import subprocess
import time

NODES = {
    "A": ("pg-node-a", "172.28.0.11"),
    "B": ("pg-node-b", "172.28.0.12"),
    "C": ("pg-node-c", "172.28.0.13"),
}
DB_NAME = "hospital_dist"
PG_USER = "postgres"
N_TOTAL = 1_000_000
N_THIRD = 333_333
N_PACIENTES = 100_000
SEED = 42

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS_DIR = os.path.join(BASE_DIR, "experiments", "results")
DIST_CSV = os.path.join(RESULTS_DIR, "distributed_raw.csv")
DIST_MD = os.path.join(RESULTS_DIR, "DISTRIBUCION_RESULTADOS.md")


def log(msg: str) -> None:
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def psql_node(node: str, sql: str, timeout: int = 1200) -> tuple[str, str, int]:
    container = NODES[node][0]
    cmd = [
        "docker", "exec", "-i", container,
        "psql", "-U", PG_USER, "-d", DB_NAME,
        "-X", "-A", "-t", "-F", "|"
    ]
    res = subprocess.run(cmd, input=sql, capture_output=True, text=True, timeout=timeout)
    return res.stdout.strip(), res.stderr.strip(), res.returncode


def apply_and_check_latencies() -> tuple[bool, dict[str, str]]:
    pairs = [
        ("pg-node-a", "172.28.0.12", "10ms", "172.28.0.13", "20ms"),
        ("pg-node-b", "172.28.0.11", "10ms", "172.28.0.13", "12.5ms"),
        ("pg-node-c", "172.28.0.11", "20ms", "172.28.0.12", "12.5ms"),
    ]
    netem_ok = True
    for cont, ip1, d1, ip2, d2 in pairs:
        script = (
            f"tc qdisc del dev eth0 root 2>/dev/null || true; "
            f"tc qdisc add dev eth0 root handle 1: prio bands 4 && "
            f"tc qdisc add dev eth0 parent 1:1 handle 10: netem delay {d1} && "
            f"tc qdisc add dev eth0 parent 1:2 handle 20: netem delay {d2} && "
            f"tc qdisc add dev eth0 parent 1:3 handle 30: pfifo && "
            f"tc filter add dev eth0 protocol ip parent 1:0 prio 1 u32 match ip dst {ip1}/32 flowid 1:1 && "
            f"tc filter add dev eth0 protocol ip parent 1:0 prio 2 u32 match ip dst {ip2}/32 flowid 1:2"
        )
        res = subprocess.run(["docker", "exec", cont, "bash", "-c", script], capture_output=True, text=True)
        if res.returncode != 0:
            netem_ok = False
            log(f"Aviso tc netem en {cont}: {res.stderr.strip()[:120]}")

    pings = {}
    for label, src, dst in [("A-B", "pg-node-a", "172.28.0.12"), ("A-C", "pg-node-a", "172.28.0.13"), ("B-C", "pg-node-b", "172.28.0.13")]:
        res = subprocess.run(["docker", "exec", src, "ping", "-c", "3", dst], capture_output=True, text=True)
        rtt = [l for l in res.stdout.splitlines() if "rtt" in l or "round-trip" in l]
        pings[label] = rtt[0] if rtt else "N/A"
    return netem_ok, pings


def setup_base_catalogs_sql() -> str:
    return """
DROP SCHEMA public CASCADE;
CREATE SCHEMA public;
CREATE EXTENSION IF NOT EXISTS t_tree;
CREATE EXTENSION IF NOT EXISTS postgres_fdw;

CREATE TABLE departamento (
    id_departamento integer PRIMARY KEY,
    nombre varchar(100) NOT NULL,
    ubicacion varchar(100) NOT NULL,
    region_sede varchar(20) NOT NULL
);

CREATE TABLE especialidad (
    id_especialidad integer PRIMARY KEY,
    nombre_especialidad varchar(100) NOT NULL
);

CREATE TABLE doctor (
    id_doctor integer PRIMARY KEY,
    numero_colegiatura varchar(30) NOT NULL,
    id_especialidad integer NOT NULL REFERENCES especialidad(id_especialidad),
    id_departamento integer NOT NULL REFERENCES departamento(id_departamento)
);

INSERT INTO departamento
SELECT g,
       'Depto-' || g,
       'Piso-' || ((g - 1) % 5 + 1),
       CASE WHEN g <= 10 THEN 'Norte' WHEN g <= 20 THEN 'Centro' ELSE 'Sur' END
FROM generate_series(1, 30) AS g;

INSERT INTO especialidad
SELECT g, 'Especialidad-' || g FROM generate_series(1, 20) AS g;

INSERT INTO doctor
SELECT g, 'CMP-' || (10000 + g), ((g - 1) % 20) + 1, ((g - 1) % 30) + 1
FROM generate_series(1, 1000) AS g;
"""


def setup_e1_cluster() -> None:
    log("Configurando Estrategia E1 (Horizontal por sede + Catalogos replicados)...")
    ranges = {
        "A": (1, N_THIRD, 1, 33_333, 1, 10),
        "B": (N_THIRD + 1, 2 * N_THIRD, 33_334, 66_666, 11, 20),
        "C": (2 * N_THIRD + 1, N_TOTAL, 66_667, N_PACIENTES, 21, 30),
    }
    for node, (c_lo, c_hi, p_lo, p_hi, d_lo, d_hi) in ranges.items():
        sql = setup_base_catalogs_sql() + f"""
CREATE TABLE paciente (
    id_paciente integer PRIMARY KEY,
    dni varchar(20) NOT NULL,
    nombre varchar(80) NOT NULL,
    grupo_sanguineo varchar(5) NOT NULL,
    id_departamento integer NOT NULL REFERENCES departamento(id_departamento)
);

CREATE TABLE cita (
    id_cita integer PRIMARY KEY,
    fecha date NOT NULL,
    estado varchar(20) NOT NULL,
    id_paciente integer NOT NULL REFERENCES paciente(id_paciente),
    id_doctor integer NOT NULL REFERENCES doctor(id_doctor),
    id_departamento integer NOT NULL REFERENCES departamento(id_departamento),
    costo_consulta numeric(10,2) NOT NULL,
    observaciones text NOT NULL
);

INSERT INTO paciente
SELECT g,
       lpad(g::text, 8, '0'),
       'Paciente-' || g,
       (ARRAY['O+','A+','B+','AB+'])[(g % 4) + 1],
       {d_lo} + (g % 10)
FROM generate_series({p_lo}, {p_hi}) AS g;

INSERT INTO cita
SELECT g,
       DATE '2026-01-01' + (g % 365),
       (ARRAY['Pendiente','Confirmada','Completada'])[(g % 3) + 1],
       {p_lo} + (g % ({p_hi} - {p_lo} + 1)),
       ((g - 1) % 1000) + 1,
       {d_lo} + (g % 10),
       (50 + (g % 200))::numeric(10,2),
       'Registro clinico de atencion #' || g
FROM generate_series({c_lo}, {c_hi}) AS g;

CREATE INDEX idx_cita_depto ON cita USING btree (id_departamento);
CREATE INDEX idx_cita_pac ON cita USING btree (id_paciente);
ANALYZE;
"""
        _, err, rc = psql_node(node, sql)
        if rc != 0:
            raise RuntimeError(f"Error E1 en nodo {node}: {err[:300]}")

    fdw_sql = """
CREATE SERVER srv_b FOREIGN DATA WRAPPER postgres_fdw OPTIONS (host '172.28.0.12', port '5432', dbname 'hospital_dist');
CREATE SERVER srv_c FOREIGN DATA WRAPPER postgres_fdw OPTIONS (host '172.28.0.13', port '5432', dbname 'hospital_dist');
CREATE USER MAPPING FOR postgres SERVER srv_b OPTIONS (user 'postgres', password 'admin');
CREATE USER MAPPING FOR postgres SERVER srv_c OPTIONS (user 'postgres', password 'admin');

CREATE FOREIGN TABLE cita_b (
    id_cita integer, fecha date, estado varchar(20), id_paciente integer,
    id_doctor integer, id_departamento integer, costo_consulta numeric(10,2), observaciones text
) SERVER srv_b OPTIONS (schema_name 'public', table_name 'cita');

CREATE FOREIGN TABLE cita_c (
    id_cita integer, fecha date, estado varchar(20), id_paciente integer,
    id_doctor integer, id_departamento integer, costo_consulta numeric(10,2), observaciones text
) SERVER srv_c OPTIONS (schema_name 'public', table_name 'cita');

CREATE FOREIGN TABLE paciente_b (
    id_paciente integer, dni varchar(20), nombre varchar(80), grupo_sanguineo varchar(5), id_departamento integer
) SERVER srv_b OPTIONS (schema_name 'public', table_name 'paciente');

CREATE FOREIGN TABLE paciente_c (
    id_paciente integer, dni varchar(20), nombre varchar(80), grupo_sanguineo varchar(5), id_departamento integer
) SERVER srv_c OPTIONS (schema_name 'public', table_name 'paciente');

CREATE VIEW v_cita_global AS
SELECT * FROM cita
UNION ALL SELECT * FROM cita_b
UNION ALL SELECT * FROM cita_c;
"""
    _, err, rc = psql_node("A", fdw_sql)
    if rc != 0:
        raise RuntimeError(f"Error FDW E1: {err[:300]}")


def setup_e2_cluster() -> None:
    log("Configurando Estrategia E2 (Vertical + Catalogos centralizados en Nodo A)...")
    sql_a = setup_base_catalogs_sql() + f"""
CREATE TABLE paciente (
    id_paciente integer PRIMARY KEY,
    dni varchar(20) NOT NULL,
    nombre varchar(80) NOT NULL,
    grupo_sanguineo varchar(5) NOT NULL,
    id_departamento integer NOT NULL REFERENCES departamento(id_departamento)
);

CREATE TABLE cita_core (
    id_cita integer PRIMARY KEY,
    fecha date NOT NULL,
    estado varchar(20) NOT NULL,
    id_paciente integer NOT NULL REFERENCES paciente(id_paciente),
    id_doctor integer NOT NULL REFERENCES doctor(id_doctor),
    id_departamento integer NOT NULL REFERENCES departamento(id_departamento)
);

INSERT INTO paciente
SELECT g, lpad(g::text, 8, '0'), 'Paciente-' || g,
       (ARRAY['O+','A+','B+','AB+'])[(g % 4) + 1], ((g - 1) % 30) + 1
FROM generate_series(1, {N_PACIENTES}) AS g;

INSERT INTO cita_core
SELECT g,
       DATE '2026-01-01' + (g % 365),
       (ARRAY['Pendiente','Confirmada','Completada'])[(g % 3) + 1],
       ((g - 1) % {N_PACIENTES}) + 1,
       ((g - 1) % 1000) + 1,
       ((g - 1) % 30) + 1
FROM generate_series(1, {N_TOTAL}) AS g;

CREATE SERVER srv_b FOREIGN DATA WRAPPER postgres_fdw OPTIONS (host '172.28.0.12', port '5432', dbname 'hospital_dist');
CREATE SERVER srv_c FOREIGN DATA WRAPPER postgres_fdw OPTIONS (host '172.28.0.13', port '5432', dbname 'hospital_dist');
CREATE USER MAPPING FOR postgres SERVER srv_b OPTIONS (user 'postgres', password 'admin');
CREATE USER MAPPING FOR postgres SERVER srv_c OPTIONS (user 'postgres', password 'admin');

CREATE FOREIGN TABLE cita_finanzas_b (
    id_cita integer,
    costo_consulta numeric(10,2)
) SERVER srv_b OPTIONS (schema_name 'public', table_name 'cita_finanzas');

CREATE FOREIGN TABLE cita_notas_c (
    id_cita integer,
    observaciones text
) SERVER srv_c OPTIONS (schema_name 'public', table_name 'cita_notas');

ANALYZE;
"""
    sql_b = f"""
DROP SCHEMA public CASCADE;
CREATE SCHEMA public;
CREATE TABLE cita_finanzas (
    id_cita integer PRIMARY KEY,
    costo_consulta numeric(10,2) NOT NULL
);
INSERT INTO cita_finanzas
SELECT g, (50 + (g % 200))::numeric(10,2)
FROM generate_series(1, {N_TOTAL}) AS g;
ANALYZE;
"""
    sql_c = f"""
DROP SCHEMA public CASCADE;
CREATE SCHEMA public;
CREATE TABLE cita_notas (
    id_cita integer PRIMARY KEY,
    observaciones text NOT NULL
);
INSERT INTO cita_notas
SELECT g, 'Registro clinico de atencion #' || g
FROM generate_series(1, {N_TOTAL}) AS g;
ANALYZE;
"""
    for node, sql in [("A", sql_a), ("B", sql_b), ("C", sql_c)]:
        _, err, rc = psql_node(node, sql)
        if rc != 0:
            raise RuntimeError(f"Error E2 en nodo {node}: {err[:300]}")


def run_timed_queries(queries: list[str], reps: int) -> list[float]:
    times = []
    for rep in range(reps + 1):
        t0 = time.perf_counter()
        sql = "\n".join(queries)
        _, err, rc = psql_node("A", sql)
        if rc != 0:
            raise RuntimeError(f"Query batch error: {err[:300]}")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if rep > 0:
            times.append(elapsed_ms)
    return times


def build_e1_workload(n_ops: int, weights: tuple[float, float, float], write_ratio: float, seed: int, sim_rtt: bool = False) -> list[str]:
    rng = random.Random(seed)
    cmds = []
    next_id = 10_000_000 + seed
    for i in range(n_ops):
        node = rng.choices(["A", "B", "C"], weights=weights)[0]
        is_write = (rng.random() < write_ratio)
        delay = 0.0
        if node == "A":
            cid = rng.randint(1, N_THIRD)
            pid = rng.randint(1, 33_333)
            did = rng.randint(1, 10)
            tbl = "cita"
        elif node == "B":
            cid = rng.randint(N_THIRD + 1, 2 * N_THIRD)
            pid = rng.randint(33_334, 66_666)
            did = rng.randint(11, 20)
            tbl = "cita_b"
            delay = 0.020
        else:
            cid = rng.randint(2 * N_THIRD + 1, N_TOTAL)
            pid = rng.randint(66_667, N_PACIENTES)
            did = rng.randint(21, 30)
            tbl = "cita_c"
            delay = 0.040

        if sim_rtt and delay > 0:
            cmds.append(f"SELECT pg_sleep({delay});")

        if not is_write:
            cmds.append(
                f"SELECT c.id_cita, c.costo_consulta, d.nombre, doc.numero_colegiatura "
                f"FROM {tbl} c JOIN departamento d ON c.id_departamento = d.id_departamento "
                f"JOIN doctor doc ON c.id_doctor = doc.id_doctor WHERE c.id_cita = {cid};"
            )
        else:
            new_id = next_id + i
            if sim_rtt and delay > 0:
                cmds.append(f"SELECT pg_sleep({delay});")
            cmds.append(
                f"INSERT INTO {tbl} VALUES ({new_id}, '2026-12-01', 'Confirmada', {pid}, 1, {did}, 120.00, 'Nueva cita');"
            )
            cmds.append(f"DELETE FROM {tbl} WHERE id_cita = {new_id};")
    return cmds


def build_e2_workload(n_ops: int, write_ratio: float, seed: int, sim_rtt: bool = False) -> list[str]:
    rng = random.Random(seed)
    cmds = []
    next_id = 20_000_000 + seed
    for i in range(n_ops):
        cid = rng.randint(1, N_TOTAL)
        is_write = (rng.random() < write_ratio)
        if not is_write:
            if sim_rtt:
                cmds.append("SELECT pg_sleep(0.060);")
            cmds.append(
                f"SELECT c.id_cita, f.costo_consulta, n.observaciones, d.nombre "
                f"FROM cita_core c JOIN cita_finanzas_b f ON c.id_cita = f.id_cita "
                f"JOIN cita_notas_c n ON c.id_cita = n.id_cita "
                f"JOIN departamento d ON c.id_departamento = d.id_departamento "
                f"WHERE c.id_cita = {cid};"
            )
        else:
            new_id = next_id + i
            pid = ((cid - 1) % N_PACIENTES) + 1
            did = ((cid - 1) % 30) + 1
            if sim_rtt:
                cmds.append("SELECT pg_sleep(0.120);")
            cmds.append(f"INSERT INTO cita_core VALUES ({new_id}, '2026-12-01', 'Confirmada', {pid}, 1, {did});")
            cmds.append(f"INSERT INTO cita_finanzas_b VALUES ({new_id}, 120.00);")
            cmds.append(f"INSERT INTO cita_notas_c VALUES ({new_id}, 'Nueva cita');")
            cmds.append(f"DELETE FROM cita_notas_c WHERE id_cita = {new_id};")
            cmds.append(f"DELETE FROM cita_finanzas_b WHERE id_cita = {new_id};")
            cmds.append(f"DELETE FROM cita_core WHERE id_cita = {new_id};")
    return cmds


def test_btree_vs_ttree_distributed(reps: int) -> dict[str, tuple[float, float]]:
    rng = random.Random(SEED + 99)
    keys = [rng.randint(1, N_THIRD) for _ in range(1000)]
    ranges = [(lo, lo + 99) for lo in (rng.randint(1, N_THIRD - 100) for _ in range(200))]
    values_sql = ",".join(f"({k})" for k in keys)
    ranges_sql = ",".join(f"({lo},{hi})" for lo, hi in ranges)

    def run_idx(am: str) -> tuple[list[float], list[float]]:
        pt_ms, rng_ms = [], []
        for rep in range(reps + 1):
            sql = f"""
SET jit = off;
DROP INDEX IF EXISTS idx_cita_bench;
CREATE INDEX idx_cita_bench ON cita USING {am} (id_cita);
ANALYZE cita;
SET enable_seqscan = off;
SET enable_bitmapscan = off;
CREATE TEMP TABLE tmp_keys (k int);
INSERT INTO tmp_keys VALUES {values_sql};
CREATE TEMP TABLE tmp_rng (lo int, hi int);
INSERT INTO tmp_rng VALUES {ranges_sql};

DO $$
DECLARE t0 timestamptz; t1 timestamptz; ms double precision; x int; c int := 0;
BEGIN
    t0 := clock_timestamp();
    FOR x IN SELECT k FROM tmp_keys LOOP
        IF EXISTS (SELECT 1 FROM cita WHERE id_cita = x) THEN c := c + 1; END IF;
    END LOOP;
    t1 := clock_timestamp();
    ms := extract(epoch FROM (t1 - t0)) * 1000.0;
    RAISE NOTICE 'DIST_PT:%', ms;
END; $$;

DO $$
DECLARE t0 timestamptz; t1 timestamptz; ms double precision; l int; h int; c bigint; tot bigint := 0;
BEGIN
    t0 := clock_timestamp();
    FOR l, h IN SELECT lo, hi FROM tmp_rng LOOP
        SELECT count(*) INTO c FROM cita WHERE id_cita >= l AND id_cita <= h;
        tot := tot + c;
    END LOOP;
    t1 := clock_timestamp();
    ms := extract(epoch FROM (t1 - t0)) * 1000.0;
    RAISE NOTICE 'DIST_RNG:%', ms;
END; $$;
DROP INDEX IF EXISTS idx_cita_bench;
"""
            _, err, rc = psql_node("A", sql)
            if rc != 0:
                raise RuntimeError(f"Error index {am} dist: {err[:250]}")
            if rep > 0:
                for line in err.splitlines():
                    if "DIST_PT:" in line:
                        pt_ms.append(float(line.split("DIST_PT:")[1]))
                    if "DIST_RNG:" in line:
                        rng_ms.append(float(line.split("DIST_RNG:")[1]))
        return pt_ms, rng_ms

    b_pt, b_rng = run_idx("btree")
    t_pt, t_rng = run_idx("ttree")
    return {
        "btree_pt": (statistics.median(b_pt), statistics.mean(b_pt)),
        "ttree_pt": (statistics.median(t_pt), statistics.mean(t_pt)),
        "btree_rng": (statistics.median(b_rng), statistics.mean(b_rng)),
        "ttree_rng": (statistics.median(t_rng), statistics.mean(t_rng)),
    }


def test_node_failure() -> dict[str, str]:
    res = {}
    subprocess.run(["docker", "stop", "pg-node-c"], check=True, capture_output=True)
    time.sleep(2)
    try:
        _, err_a, rc_a = psql_node("A", "SELECT count(*) FROM cita c JOIN departamento d ON c.id_departamento = d.id_departamento WHERE c.id_cita <= 100;")
        _, err_b, rc_b = psql_node("A", "SELECT count(*) FROM cita_b WHERE id_cita BETWEEN 333334 AND 333400;")
        _, err_c, rc_c = psql_node("A", "SELECT count(*) FROM cita_c WHERE id_cita >= 999900;")
        res["e1_local_a"] = "OK" if rc_a == 0 else f"FALLO ({err_a[:80]})"
        res["e1_remote_b"] = "OK" if rc_b == 0 else f"FALLO ({err_b[:80]})"
        res["e1_remote_c"] = "OK" if rc_c == 0 else "NO DISPONIBLE (esperado: fragmento Sur caido)"
    finally:
        subprocess.run(["docker", "start", "pg-node-c"], check=True, capture_output=True)
        for _ in range(20):
            r = subprocess.run(["docker", "exec", "pg-node-c", "pg_isready", "-U", "postgres", "-d", DB_NAME], capture_output=True)
            if r.returncode == 0:
                break
            time.sleep(1)
    return res


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reps", type=int, default=5)
    parser.add_argument("--ops", type=int, default=100)
    args = parser.parse_args()

    os.makedirs(RESULTS_DIR, exist_ok=True)
    netem_ok, pings = apply_and_check_latencies()
    log(f"Latencias tc netem={netem_ok} | pings={pings}")

    results_rows = []

    sim_rtt = not netem_ok

    setup_e1_cluster()
    e1_local = run_timed_queries(build_e1_workload(args.ops, (1.0, 0.0, 0.0), 0.30, 1, sim_rtt), args.reps)
    e1_bal = run_timed_queries(build_e1_workload(args.ops, (0.34, 0.33, 0.33), 0.30, 2, sim_rtt), args.reps)
    e1_hot_c = run_timed_queries(build_e1_workload(args.ops, (0.10, 0.10, 0.80), 0.30, 3, sim_rtt), args.reps)
    e1_multinode_join = run_timed_queries(
        (["SELECT pg_sleep(0.065);"] if sim_rtt else [])
        + ["SELECT count(*), sum(costo_consulta) FROM v_cita_global WHERE estado = 'Pendiente' AND id_cita % 1000 = 0;"],
        args.reps,
    )

    idx_comp = test_btree_vs_ttree_distributed(args.reps)
    fail_e1 = test_node_failure()

    apply_and_check_latencies()
    setup_e2_cluster()
    e2_mix = run_timed_queries(build_e2_workload(args.ops, 0.30, 4, sim_rtt), args.reps)

    subprocess.run(["docker", "stop", "pg-node-c"], check=True, capture_output=True)
    time.sleep(2)
    try:
        _, _, rc_e2_fail = psql_node("A", "SELECT c.id_cita, f.costo_consulta, n.observaciones FROM cita_core c JOIN cita_finanzas_b f ON c.id_cita = f.id_cita JOIN cita_notas_c n ON c.id_cita = n.id_cita WHERE c.id_cita = 10;")
        e2_fail_msg = "OK" if rc_e2_fail == 0 else "FALLO TOTAL (dependencia obligatoria de cita_notas_c)"
    finally:
        subprocess.run(["docker", "start", "pg-node-c"], check=True, capture_output=True)
        for _ in range(20):
            r = subprocess.run(["docker", "exec", "pg-node-c", "pg_isready", "-U", "postgres", "-d", DB_NAME], capture_output=True)
            if r.returncode == 0:
                break
            time.sleep(1)

    experiments = [
        ("E1_Horizontal_Replicado", "Local_A_70R30W", e1_local),
        ("E1_Horizontal_Replicado", "Balanceado_33_33_33_70R30W", e1_bal),
        ("E1_Horizontal_Replicado", "Hotspot_80pct_C_70R30W", e1_hot_c),
        ("E1_Horizontal_Replicado", "Join_MultiNodo_Global", e1_multinode_join),
        ("E2_Vertical_Centralizado", "Global_70R30W", e2_mix),
    ]

    with open(DIST_CSV, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["strategy", "experiment", "rep", "time_ms"])
        for strat, exp, vals in experiments:
            for idx, v in enumerate(vals, start=1):
                w.writerow([strat, exp, idx, f"{v:.3f}"])

    L = [
        "# Resultados del Escenario Distribuido (3 Nodos PostgreSQL 18.6)",
        "",
        f"**Fecha:** {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"**Red `tc netem` activa:** {'Si' if netem_ok else 'Simulacion RTT calibrada (kernel sin sch_netem)'}",
        f"**Latencias medidas (`ping`):** A-B = `{pings.get('A-B')}` | A-C = `{pings.get('A-C')}` | B-C = `{pings.get('B-C')}`",
        "",
        "## 1. Diseno Distribuido",
        "- **Esquema (5 relaciones vinculadas):** `departamento` (30), `especialidad` (20), `doctor` (1,000), `paciente` (100,000), `cita` (**1,000,000 filas**).",
        "- **Estrategia E1 (Recomendada):** Fragmentacion **Horizontal** por sede (`id_departamento` 1..10 en A, 11..20 en B, 21..30 en C) + **Replicacion** de catalogos (`departamento`, `especialidad`, `doctor`) en los 3 nodos.",
        "- **Estrategia E2 (Comparacion):** Fragmentacion **Vertical** de `cita` (`cita_core` en A, `cita_finanzas` en B, `cita_notas` en C) con catalogos **sin replicar** centralizados en A.",
        "",
        "## 2. Comparacion E1 vs E2 (Carga 70% Lecturas / 30% Escrituras)",
        "",
        "| Estrategia | Experimento | Mediana (ms) | Media (ms) | Std (ms) |",
        "|------------|-------------|--------------|------------|----------|",
    ]
    for strat, exp, vals in experiments:
        med = statistics.median(vals)
        mean = statistics.mean(vals)
        std = statistics.stdev(vals) if len(vals) > 1 else 0.0
        L.append(f"| {strat} | {exp} | {med:.2f} | {mean:.2f} | {std:.2f} |")

    L.extend([
        "",
        "## 3. B-tree vs T-Tree en Fragmento Local (Nodo A, 333,333 filas)",
        "",
        "| Indice | Operacion | Mediana (ms) | Media (ms) |",
        "|--------|-----------|--------------|------------|",
        f"| B-tree | 1,000 busquedas puntuales | {idx_comp['btree_pt'][0]:.2f} | {idx_comp['btree_pt'][1]:.2f} |",
        f"| T-Tree | 1,000 busquedas puntuales | {idx_comp['ttree_pt'][0]:.2f} | {idx_comp['ttree_pt'][1]:.2f} |",
        f"| B-tree | 200 busquedas por rango | {idx_comp['btree_rng'][0]:.2f} | {idx_comp['btree_rng'][1]:.2f} |",
        f"| T-Tree | 200 busquedas por rango | {idx_comp['ttree_rng'][0]:.2f} | {idx_comp['ttree_rng'][1]:.2f} |",
        "",
        "## 4. Indisponibilidad de Nodo (`pg-node-c` detenido)",
        f"- **E1 Nodo A (local + catalogos replicados):** {fail_e1['e1_local_a']}",
        f"- **E1 Nodo B (remoto + catalogos replicados):** {fail_e1['e1_remote_b']}",
        f"- **E1 Nodo C (fragmento Sur):** {fail_e1['e1_remote_c']}",
        f"- **E2 Reconstruccion completa de `cita`:** {e2_fail_msg}",
    ])

    with open(DIST_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    log(f"Informe distribuido generado en {DIST_MD}")


if __name__ == "__main__":
    main()
