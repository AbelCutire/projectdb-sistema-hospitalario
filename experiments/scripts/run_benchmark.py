#!/usr/bin/env python3
import argparse
import csv
import datetime
import os
import statistics
import subprocess

CONTAINER = "bd-parcial"
PG_USER = "postgres"
DB_NAME = "postgres"
DEFAULT_SIZES = [100_000, 500_000, 1_000_000]
DEFAULT_DATASETS = ["D1", "D2", "D3"]
DEFAULT_REPS = 5
SEQSCAN_POINT_N = 200
SEQSCAN_RANGE_N = 50

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKLOAD_DIR = os.path.join(BASE_DIR, "workloads")
RESULTS_DIR = os.path.join(BASE_DIR, "results")
RAW_CSV = os.path.join(RESULTS_DIR, "raw.csv")
REPORT_MD = os.path.join(RESULTS_DIR, "BENCHMARK_RESULTADOS.md")

TIMESTAMP_RUN = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
SESSION_CONFIG = "SET jit = off; SET max_parallel_workers_per_gather = 0; SET enable_hashjoin = off;"

RAW_HEADER = [
    "timestamp", "dataset", "N", "scenario", "workload",
    "metric", "rep", "value", "unit", "notes"
]


def log(msg: str) -> None:
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def run_psql(sql_block: str, timeout: int = 7200) -> tuple[str, str, int]:
    cmd = [
        "docker", "exec", "-i", CONTAINER,
        "psql", "-U", PG_USER, "-d", DB_NAME,
        "-X", "-A", "-t", "-F", "|"
    ]
    res = subprocess.run(cmd, input=sql_block, capture_output=True, text=True, timeout=timeout)
    return res.stdout.strip(), res.stderr.strip(), res.returncode


def docker_cp(local_path: str, container_path: str) -> None:
    subprocess.run(
        ["docker", "cp", local_path, f"{CONTAINER}:{container_path}"],
        check=True, capture_output=True
    )


def parse_metrics(stderr: str) -> dict[str, tuple[float, int]]:
    parsed = {}
    for line in stderr.splitlines():
        if "METRIC|" in line:
            part = line.split("METRIC|", 1)[1].strip()
            fields = part.split("|")
            if len(fields) >= 3:
                tag = fields[0]
                try:
                    ms = float(fields[1])
                    cnt = int(fields[2])
                    parsed[tag] = (ms, cnt)
                except ValueError:
                    pass
    return parsed


def parse_kv_lines(stdout: str, prefix: str) -> str | None:
    for line in stdout.splitlines():
        if line.startswith(prefix):
            return line[len(prefix):]
    return None


def load_workloads(dataset: str, n: int) -> tuple[int, int, int]:
    data_file = f"data_{'D2' if dataset == 'D3' else dataset}_N{n}.csv"
    w2_ds = "D2" if dataset == "D3" else dataset
    files = [
        ("data", data_file),
        ("w1", f"w1_hits_{dataset}_N{n}.csv"),
        ("w1s", f"w1_hits_small_{dataset}_N{n}.csv"),
        ("w2", f"w2_misses_{w2_ds}_N{n}.csv"),
        ("w2s", f"w2_misses_small_{w2_ds}_N{n}.csv"),
        ("w3", f"w3_inserts_{w2_ds}_N{n}.csv"),
        ("w4", f"w4_ranges_{dataset}_N{n}.csv"),
        ("w4s", f"w4_ranges_small_{dataset}_N{n}.csv"),
    ]
    for _, fname in files:
        docker_cp(os.path.join(WORKLOAD_DIR, fname), f"/tmp/bench_{fname}")

    sql = f"""
{SESSION_CONFIG}
DROP TABLE IF EXISTS data_load, w1_keys, w1_keys_small, w2_keys, w2_keys_small, w3_keys, w4_ranges, w4_ranges_small CASCADE;
CREATE UNLOGGED TABLE data_load (id integer NOT NULL);
CREATE UNLOGGED TABLE w1_keys (key integer NOT NULL);
CREATE UNLOGGED TABLE w1_keys_small (key integer NOT NULL);
CREATE UNLOGGED TABLE w2_keys (key integer NOT NULL);
CREATE UNLOGGED TABLE w2_keys_small (key integer NOT NULL);
CREATE UNLOGGED TABLE w3_keys (key integer NOT NULL);
CREATE UNLOGGED TABLE w4_ranges (lo integer NOT NULL, hi integer NOT NULL);
CREATE UNLOGGED TABLE w4_ranges_small (lo integer NOT NULL, hi integer NOT NULL);

COPY data_load(id) FROM '/tmp/bench_{data_file}' CSV HEADER;
COPY w1_keys(key) FROM '/tmp/bench_w1_hits_{dataset}_N{n}.csv' CSV HEADER;
COPY w1_keys_small(key) FROM '/tmp/bench_w1_hits_small_{dataset}_N{n}.csv' CSV HEADER;
COPY w2_keys(key) FROM '/tmp/bench_w2_misses_{w2_ds}_N{n}.csv' CSV HEADER;
COPY w2_keys_small(key) FROM '/tmp/bench_w2_misses_small_{w2_ds}_N{n}.csv' CSV HEADER;
COPY w3_keys(key) FROM '/tmp/bench_w3_inserts_{w2_ds}_N{n}.csv' CSV HEADER;
COPY w4_ranges(lo, hi) FROM '/tmp/bench_w4_ranges_{dataset}_N{n}.csv' CSV HEADER;
COPY w4_ranges_small(lo, hi) FROM '/tmp/bench_w4_ranges_small_{dataset}_N{n}.csv' CSV HEADER;

SELECT 'SAMPLE_KEY:' || (SELECT key FROM w1_keys LIMIT 1);
SELECT 'SAMPLE_RANGE:' || (SELECT lo || '|' || hi FROM w4_ranges LIMIT 1);
"""
    stdout, stderr, rc = run_psql(sql)
    if rc != 0:
        raise RuntimeError(f"Error cargando workloads {dataset} N={n}: {stderr[:300]}")

    sample_key = int(parse_kv_lines(stdout, "SAMPLE_KEY:") or "1")
    sr = (parse_kv_lines(stdout, "SAMPLE_RANGE:") or "1|100").split("|")
    return sample_key, int(sr[0]), int(sr[1])


def reset_bench_tables_sql() -> str:
    return f"""
{SESSION_CONFIG}
DROP TABLE IF EXISTS bench_data, bench_data_noindex CASCADE;
CREATE UNLOGGED TABLE bench_data (id integer NOT NULL);
CREATE UNLOGGED TABLE bench_data_noindex (id integer NOT NULL);
INSERT INTO bench_data(id) SELECT id FROM data_load;
INSERT INTO bench_data_noindex(id) SELECT id FROM data_load;
ANALYZE bench_data;
"""


def build_noindex_sql() -> str:
    return f"""
{SESSION_CONFIG}
SET enable_seqscan = on;
SET enable_indexscan = off;
SET enable_bitmapscan = off;

DO $$
DECLARE t0 timestamptz; t1 timestamptz; ms double precision; k integer; hits integer := 0;
BEGIN
    t0 := clock_timestamp();
    FOR k IN SELECT key FROM w1_keys_small LOOP
        IF EXISTS (SELECT 1 FROM bench_data WHERE id = k) THEN hits := hits + 1; END IF;
    END LOOP;
    t1 := clock_timestamp();
    ms := extract(epoch FROM (t1 - t0)) * 1000.0;
    RAISE NOTICE 'METRIC|W1|%|%', ms, hits;
END; $$;

DO $$
DECLARE t0 timestamptz; t1 timestamptz; ms double precision; k integer; hits integer := 0;
BEGIN
    t0 := clock_timestamp();
    FOR k IN SELECT key FROM w2_keys_small LOOP
        IF EXISTS (SELECT 1 FROM bench_data WHERE id = k) THEN hits := hits + 1; END IF;
    END LOOP;
    t1 := clock_timestamp();
    ms := extract(epoch FROM (t1 - t0)) * 1000.0;
    RAISE NOTICE 'METRIC|W2|%|%', ms, hits;
END; $$;

DO $$
DECLARE t0 timestamptz; t1 timestamptz; ms double precision; lo_v integer; hi_v integer; c bigint; total_rows bigint := 0;
BEGIN
    t0 := clock_timestamp();
    FOR lo_v, hi_v IN SELECT lo, hi FROM w4_ranges_small LOOP
        SELECT count(*) INTO c FROM bench_data WHERE id >= lo_v AND id <= hi_v;
        total_rows := total_rows + c;
    END LOOP;
    t1 := clock_timestamp();
    ms := extract(epoch FROM (t1 - t0)) * 1000.0;
    RAISE NOTICE 'METRIC|W4|%|%', ms, total_rows;
END; $$;

DO $$
DECLARE t0 timestamptz; t1 timestamptz; ms double precision; k integer; cnt integer := 0;
BEGIN
    t0 := clock_timestamp();
    FOR k IN SELECT key FROM w3_keys LOOP
        INSERT INTO bench_data_noindex(id) VALUES (k);
        cnt := cnt + 1;
    END LOOP;
    t1 := clock_timestamp();
    ms := extract(epoch FROM (t1 - t0)) * 1000.0;
    RAISE NOTICE 'METRIC|W3_heap|%|%', ms, cnt;
END; $$;
"""


def build_index_session_sql(am_name: str, capture_explain: bool, sample_key: int, r_lo: int, r_hi: int) -> str:
    explain_block = ""
    if capture_explain:
        explain_block = f"""
SELECT 'EXPL_EQ_START';
EXPLAIN ANALYZE SELECT * FROM bench_data WHERE id = {sample_key};
SELECT 'EXPL_EQ_END';
SELECT 'EXPL_RNG_START';
EXPLAIN ANALYZE SELECT count(*) FROM bench_data WHERE id >= {r_lo} AND id <= {r_hi};
SELECT 'EXPL_RNG_END';
"""
    mem_or_size_block = """
SELECT 'BTREE_BYTES:' || pg_relation_size('bench_data') || '|' || pg_relation_size('bench_idx');
""" if am_name == "btree" else """
SELECT 'TTREE_BYTES:' || COALESCE(sum(used_bytes), 0) || '|' || COALESCE(sum(total_bytes), 0)
FROM pg_backend_memory_contexts WHERE name = 'TTreeContext';
"""

    return f"""
{SESSION_CONFIG}
DROP INDEX IF EXISTS bench_idx;

DO $$
DECLARE t0 timestamptz; t1 timestamptz; ms double precision;
BEGIN
    t0 := clock_timestamp();
    EXECUTE 'CREATE INDEX bench_idx ON bench_data USING {am_name} (id)';
    t1 := clock_timestamp();
    ms := extract(epoch FROM (t1 - t0)) * 1000.0;
    RAISE NOTICE 'METRIC|BUILD|%|0', ms;
END; $$;

ANALYZE bench_data;
{mem_or_size_block}

SET enable_seqscan = off;
SET enable_bitmapscan = off;
SET enable_indexscan = on;
{explain_block}

DO $$
DECLARE t0 timestamptz; t1 timestamptz; ms double precision; k integer; hits integer := 0;
BEGIN
    t0 := clock_timestamp();
    FOR k IN SELECT key FROM w1_keys LOOP
        IF EXISTS (SELECT 1 FROM bench_data WHERE id = k) THEN hits := hits + 1; END IF;
    END LOOP;
    t1 := clock_timestamp();
    ms := extract(epoch FROM (t1 - t0)) * 1000.0;
    RAISE NOTICE 'METRIC|W1|%|%', ms, hits;
END; $$;

DO $$
DECLARE t0 timestamptz; t1 timestamptz; ms double precision; k integer; hits integer := 0;
BEGIN
    t0 := clock_timestamp();
    FOR k IN SELECT key FROM w2_keys LOOP
        IF EXISTS (SELECT 1 FROM bench_data WHERE id = k) THEN hits := hits + 1; END IF;
    END LOOP;
    t1 := clock_timestamp();
    ms := extract(epoch FROM (t1 - t0)) * 1000.0;
    RAISE NOTICE 'METRIC|W2|%|%', ms, hits;
END; $$;

DO $$
DECLARE t0 timestamptz; t1 timestamptz; ms double precision; lo_v integer; hi_v integer; c bigint; total_rows bigint := 0;
BEGIN
    t0 := clock_timestamp();
    FOR lo_v, hi_v IN SELECT lo, hi FROM w4_ranges LOOP
        SELECT count(*) INTO c FROM bench_data WHERE id >= lo_v AND id <= hi_v;
        total_rows := total_rows + c;
    END LOOP;
    t1 := clock_timestamp();
    ms := extract(epoch FROM (t1 - t0)) * 1000.0;
    RAISE NOTICE 'METRIC|W4|%|%', ms, total_rows;
END; $$;

DO $$
DECLARE t0 timestamptz; t1 timestamptz; ms double precision; k integer; cnt integer := 0;
BEGIN
    t0 := clock_timestamp();
    FOR k IN SELECT key FROM w3_keys LOOP
        INSERT INTO bench_data(id) VALUES (k);
        cnt := cnt + 1;
    END LOOP;
    t1 := clock_timestamp();
    ms := extract(epoch FROM (t1 - t0)) * 1000.0;
    RAISE NOTICE 'METRIC|W3|%|%', ms, cnt;
END; $$;

DROP INDEX IF EXISTS bench_idx;
"""


def extract_between(stdout: str, start_tag: str, end_tag: str) -> str:
    lines = stdout.splitlines()
    collecting = False
    out = []
    for line in lines:
        if line.strip() == start_tag:
            collecting = True
            continue
        if line.strip() == end_tag:
            break
        if collecting:
            out.append(line)
    return "\n".join(out).strip()


def collect_env() -> dict[str, str]:
    info = {}
    out, _, _ = run_psql("SELECT version();")
    info["pg_version"] = out.strip()
    out2, _, _ = run_psql(
        "SELECT current_setting('shared_buffers') || '|' || current_setting('work_mem') || '|' || "
        "current_setting('maintenance_work_mem') || '|' || current_setting('effective_cache_size');"
    )
    parts = out2.split("|")
    info["shared_buffers"] = parts[0] if len(parts) > 0 else "?"
    info["work_mem"] = parts[1] if len(parts) > 1 else "?"
    info["maintenance_work_mem"] = parts[2] if len(parts) > 2 else "?"
    info["effective_cache_size"] = parts[3] if len(parts) > 3 else "?"
    return info


def measure_loop_overhead() -> float | None:
    sql = f"""
{SESSION_CONFIG}
DO $$
DECLARE t0 timestamptz; t1 timestamptz; ms double precision; i integer;
BEGIN
    t0 := clock_timestamp();
    FOR i IN 1..10000 LOOP
        PERFORM 1;
    END LOOP;
    t1 := clock_timestamp();
    ms := extract(epoch FROM (t1 - t0)) * 1000.0;
    RAISE NOTICE 'METRIC|LOOP|%|0', ms;
END; $$;
"""
    _, stderr, _ = run_psql(sql)
    m = parse_metrics(stderr)
    return m["LOOP"][0] if "LOOP" in m else None


def calc_stats(vals: list[float]) -> dict:
    if not vals:
        return {"median": "N/A", "mean": "N/A", "std": "N/A", "min": "N/A", "max": "N/A", "cv": "N/A", "n": 0}
    vs = sorted(vals)
    mean = statistics.mean(vs)
    std = statistics.stdev(vs) if len(vs) > 1 else 0.0
    med = statistics.median(vs)
    cv = (std / mean * 100.0) if mean > 0 else 0.0
    return {
        "median": f"{med:.2f}",
        "mean": f"{mean:.2f}",
        "std": f"{std:.2f}",
        "min": f"{vs[0]:.2f}",
        "max": f"{vs[-1]:.2f}",
        "cv": f"{cv:.1f}%",
        "n": len(vs),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sizes", type=int, nargs="+", default=DEFAULT_SIZES)
    parser.add_argument("--datasets", type=str, nargs="+", default=DEFAULT_DATASETS)
    parser.add_argument("--reps", type=int, default=DEFAULT_REPS)
    args = parser.parse_args()

    os.makedirs(RESULTS_DIR, exist_ok=True)
    log("Verificando extension t_tree en PostgreSQL...")
    _, stderr_ext, rc_ext = run_psql("CREATE EXTENSION IF NOT EXISTS t_tree;")
    if rc_ext != 0:
        raise RuntimeError(f"No se pudo habilitar t_tree: {stderr_ext}")

    env = collect_env()
    loop_oh = measure_loop_overhead()
    raw_rows = []
    explains = {}
    sizes_mem = {}

    for ds in args.datasets:
        for n in args.sizes:
            log(f"=== Dataset {ds} | N={n:,} ===")
            sample_key, r_lo, r_hi = load_workloads(ds, n)

            for rep in range(args.reps + 1):
                rep_label = "warmup" if rep == 0 else str(rep)
                is_warmup = (rep == 0)
                log(f"  [{ds} N={n:,}] Rep {rep_label}")

                _, err, rc = run_psql(reset_bench_tables_sql())
                if rc != 0:
                    raise RuntimeError(f"Reset tables failed: {err}")

                _, err_a, rc_a = run_psql(build_noindex_sql())
                if rc_a != 0:
                    log(f"    ERROR A_noindex: {err_a[:200]}")
                else:
                    m_a = parse_metrics(err_a)
                    for wl in ["W1", "W2", "W4", "W3_heap"]:
                        if wl in m_a:
                            ms, cnt = m_a[wl]
                            raw_rows.append([TIMESTAMP_RUN, ds, n, "A_noindex", wl, "time_ms", rep_label, f"{ms:.4f}", "ms", f"cnt={cnt}"])

                if not is_warmup and (ds, n, "A_noindex") not in explains:
                    expl_sql = (
                        f"{SESSION_CONFIG}\nSET enable_indexscan=off; SET enable_bitmapscan=off;\n"
                        f"SELECT 'EXPL_EQ_START'; EXPLAIN ANALYZE SELECT * FROM bench_data WHERE id = {sample_key}; SELECT 'EXPL_EQ_END';\n"
                        f"SELECT 'EXPL_RNG_START'; EXPLAIN ANALYZE SELECT count(*) FROM bench_data WHERE id >= {r_lo} AND id <= {r_hi}; SELECT 'EXPL_RNG_END';"
                    )
                    out_ea, _, _ = run_psql(expl_sql)
                    explains[(ds, n, "A_noindex")] = (
                        extract_between(out_ea, "EXPL_EQ_START", "EXPL_EQ_END"),
                        extract_between(out_ea, "EXPL_RNG_START", "EXPL_RNG_END"),
                    )

                cap_b = (not is_warmup) and ((ds, n, "B_btree") not in explains)
                out_b, err_b, rc_b = run_psql(build_index_session_sql("btree", cap_b, sample_key, r_lo, r_hi))
                if rc_b != 0:
                    log(f"    ERROR B_btree: {err_b[:200]}")
                else:
                    m_b = parse_metrics(err_b)
                    for wl in ["BUILD", "W1", "W2", "W4", "W3"]:
                        if wl in m_b:
                            ms, cnt = m_b[wl]
                            raw_rows.append([TIMESTAMP_RUN, ds, n, "B_btree", wl, "time_ms", rep_label, f"{ms:.4f}", "ms", f"cnt={cnt}"])
                    b_sz = parse_kv_lines(out_b, "BTREE_BYTES:")
                    if b_sz and not is_warmup:
                        tb, ib = map(int, b_sz.split("|"))
                        sizes_mem[(ds, n, "table_bytes")] = tb
                        sizes_mem[(ds, n, "btree_bytes")] = ib
                    if cap_b:
                        explains[(ds, n, "B_btree")] = (
                            extract_between(out_b, "EXPL_EQ_START", "EXPL_EQ_END"),
                            extract_between(out_b, "EXPL_RNG_START", "EXPL_RNG_END"),
                        )

                run_psql(f"{SESSION_CONFIG}\nTRUNCATE bench_data; INSERT INTO bench_data(id) SELECT id FROM data_load; ANALYZE bench_data;")

                cap_c = (not is_warmup) and ((ds, n, "C_ttree") not in explains)
                out_c, err_c, rc_c = run_psql(build_index_session_sql("ttree", cap_c, sample_key, r_lo, r_hi))
                if rc_c != 0:
                    log(f"    ERROR C_ttree: {err_c[:200]}")
                else:
                    m_c = parse_metrics(err_c)
                    for wl in ["BUILD", "W1", "W2", "W4", "W3"]:
                        if wl in m_c:
                            ms, cnt = m_c[wl]
                            raw_rows.append([TIMESTAMP_RUN, ds, n, "C_ttree", wl, "time_ms", rep_label, f"{ms:.4f}", "ms", f"cnt={cnt}"])
                    t_sz = parse_kv_lines(out_c, "TTREE_BYTES:")
                    if t_sz and not is_warmup:
                        used_b, alloc_b = map(int, t_sz.split("|"))
                        sizes_mem[(ds, n, "ttree_used_bytes")] = used_b
                        sizes_mem[(ds, n, "ttree_alloc_bytes")] = alloc_b
                    if cap_c:
                        explains[(ds, n, "C_ttree")] = (
                            extract_between(out_c, "EXPL_EQ_START", "EXPL_EQ_END"),
                            extract_between(out_c, "EXPL_RNG_START", "EXPL_RNG_END"),
                        )

    with open(RAW_CSV, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(RAW_HEADER)
        w.writerows(raw_rows)
        for (ds, n, kind), val in sorted(sizes_mem.items()):
            w.writerow([TIMESTAMP_RUN, ds, n, "SIZE_MEM", kind, "bytes", "measured", val, "bytes", ""])

    generate_report(raw_rows, env, loop_oh, sizes_mem, explains, args.datasets, args.sizes, args.reps)
    log(f"Benchmark finalizado. Resultados en {RAW_CSV} y {REPORT_MD}")


def generate_report(raw_rows, env, loop_oh, sizes_mem, explains, datasets, sizes, reps) -> None:
    grouped = {}
    counts_check = {}
    for row in raw_rows:
        _, ds, n, scen, wl, metric, rep, val, _, notes = row
        if metric != "time_ms":
            continue
        key = (ds, int(n), scen, wl)
        grouped.setdefault(key, []).append((rep, float(val), notes))
        if rep != "warmup" and "cnt=" in notes:
            counts_check.setdefault(key, set()).add(int(notes.split("cnt=")[1]))

    def measured_vals(ds, n, scen, wl):
        return [v for r, v, _ in grouped.get((ds, n, scen, wl), []) if r != "warmup"]

    L = []
    L.append("# Resultados del Benchmark: T-Tree vs B-tree vs Sin Indice")
    L.append("")
    L.append(f"**Fecha de ejecucion:** {TIMESTAMP_RUN}")
    L.append("")
    L.append("## 1. Entorno y Metodologia")
    L.append("")
    L.append(f"- **PostgreSQL:** `{env.get('pg_version', 'N/A')}`")
    L.append(f"- **Parametros:** `shared_buffers={env.get('shared_buffers')}`, `work_mem={env.get('work_mem')}`, `maintenance_work_mem={env.get('maintenance_work_mem')}`, `effective_cache_size={env.get('effective_cache_size')}`, `jit=off`, `max_parallel_workers_per_gather=0`")
    L.append(f"- **Extension T-Tree:** Access Method nativo `USING ttree` (`MAX_KEYS=4`, `MIN_KEYS=2`, 5 estrategias `<, <=, =, >=, >`, memoria aislada en `TTreeContext`)")
    L.append(f"- **Repeticiones:** 1 calentamiento (`warmup`) + {reps} mediciones por configuracion; se reporta la **mediana** (robusta ante picos del OS/GC) junto con media, desviacion estandar y CV.")
    if loop_oh is not None:
        L.append(f"- **Overhead bucle vacio (10,000 iteraciones PL/pgSQL):** `{loop_oh:.2f} ms` (`{loop_oh / 10.0:.3f} us/iter`).")
    L.append("")
    L.append("### Datasets y Cargas de Trabajo")
    L.append("- **D1:** Claves `INTEGER` secuenciales `1..N` (caso critico de crecimiento ordenado / rotaciones continuas).")
    L.append("- **D2:** `N` claves `INTEGER` aleatorias unicas en `[1, 10*N]` en orden aleatorio (`SEED=42`).")
    L.append("- **D3:** Datos base D2 con consultas `W1` y `W4` sesgadas por distribucion **Zipf (`alpha=1.2`)**.")
    L.append("- **W1:** 10,000 busquedas puntuales exitosas (`200` en `A_noindex`).")
    L.append("- **W2:** 10,000 busquedas puntuales no exitosas (`200` en `A_noindex`).")
    L.append("- **W3:** Inserciones del `10%` adicional de `N`.")
    L.append("- **W4:** 1,000 busquedas por rango (`50` en `A_noindex`), ancho `100` en D1 y `1000` en D2/D3 (~100 tuplas por consulta, selectividad `~0.01%-0.1%`).")
    L.append("")

    L.append("## 2. Validacion de Correctitud")
    L.append("")
    L.append("| Dataset | N | B-tree W1 hits | T-Tree W1 hits | B-tree W2 hits | T-Tree W2 hits | B-tree W4 filas | T-Tree W4 filas | Estado |")
    L.append("|---------|---|----------------|----------------|----------------|----------------|-----------------|-----------------|--------|")
    for ds in datasets:
        for n in sizes:
            bw1 = counts_check.get((ds, n, "B_btree", "W1"), set())
            tw1 = counts_check.get((ds, n, "C_ttree", "W1"), set())
            bw2 = counts_check.get((ds, n, "B_btree", "W2"), set())
            tw2 = counts_check.get((ds, n, "C_ttree", "W2"), set())
            bw4 = counts_check.get((ds, n, "B_btree", "W4"), set())
            tw4 = counts_check.get((ds, n, "C_ttree", "W4"), set())
            ok = (bw1 == {10000} and tw1 == {10000} and bw2 == {0} and tw2 == {0} and bw4 == tw4 and len(bw4) == 1)
            fset = lambda s: str(next(iter(s))) if len(s) == 1 else str(sorted(s))
            L.append(f"| {ds} | {n:,} | {fset(bw1)} | {fset(tw1)} | {fset(bw2)} | {fset(tw2)} | {fset(bw4)} | {fset(tw4)} | {'OK' if ok else 'REVISAR'} |")
    L.append("")

    for ds in datasets:
        L.append(f"## 3. Resultados Dataset {ds}")
        L.append("")
        for wl, title, qmap in [
            ("BUILD", "Construccion del Indice (CREATE INDEX)", lambda n: n),
            ("W1", "W1 — Busquedas Exitosas (=)", lambda n: 200),
            ("W2", "W2 — Busquedas No Exitosas (=)", lambda n: 200),
            ("W4", "W4 — Busquedas por Rango (BETWEEN)", lambda n: 50),
            ("W3", "W3 — Inserciones (+10%)", lambda n: max(1, int(n * 0.1))),
        ]:
            L.append(f"### {ds} — {title}")
            L.append("")
            L.append("| N | Escenario | n_ops | Mediana (ms) | Media (ms) | Std (ms) | CV | us/op |")
            L.append("|---|-----------|-------|--------------|------------|----------|----|-------|")
            scens = [("B_btree", "B-tree", wl), ("C_ttree", "T-Tree", wl)]
            if wl in ("W1", "W2", "W4"):
                scens = [("A_noindex", "Sin Indice", wl)] + scens
            elif wl == "W3":
                scens = [("A_noindex", "Heap (Sin Indice)", "W3_heap")] + scens
            for n in sizes:
                for sc, label, wkey in scens:
                    vals = measured_vals(ds, n, sc, wkey)
                    s = calc_stats(vals)
                    if sc == "A_noindex" and wl in ("W1", "W2", "W4"):
                        n_ops = qmap(n)
                    elif wl in ("W1", "W2"):
                        n_ops = 10000
                    elif wl == "W4":
                        n_ops = 1000
                    else:
                        n_ops = qmap(n)
                    us = f"{float(s['median']) / n_ops * 1000.0:.2f}" if s["median"] != "N/A" else "N/A"
                    L.append(f"| {n:,} | {label} | {n_ops:,} | {s['median']} | {s['mean']} | {s['std']} | {s['cv']} | {us} |")
            L.append("")

    L.append("## 4. Uso de Espacio: Disco (B-tree) vs RAM (`TTreeContext`)")
    L.append("")
    L.append("| Dataset | N | Tabla (MB) | Indice B-tree (MB) | T-Tree usado RAM (MB) | T-Tree asignado RAM (MB) |")
    L.append("|---------|---|------------|--------------------|-----------------------|--------------------------|")
    for ds in datasets:
        for n in sizes:
            tb = sizes_mem.get((ds, n, "table_bytes"))
            ib = sizes_mem.get((ds, n, "btree_bytes"))
            tu = sizes_mem.get((ds, n, "ttree_used_bytes"))
            ta = sizes_mem.get((ds, n, "ttree_alloc_bytes"))
            mb = lambda x: f"{x / (1024 * 1024):.2f}" if isinstance(x, int) else "N/A"
            L.append(f"| {ds} | {n:,} | {mb(tb)} | {mb(ib)} | {mb(tu)} | {mb(ta)} |")
    L.append("")

    L.append("## 5. Evidencia de Ejecucion (`EXPLAIN ANALYZE`, N=100,000)")
    L.append("")
    sample_ds = datasets[0]
    sample_n = sizes[0]
    for sc, label in [("A_noindex", "Sin Indice"), ("B_btree", "B-tree"), ("C_ttree", "T-Tree")]:
        eq_p, rng_p = explains.get((sample_ds, sample_n, sc), ("N/A", "N/A"))
        L.append(f"### {label} ({sample_ds}, N={sample_n:,})")
        L.append("```text")
        L.append("--- Igualdad (W1) ---")
        L.append(eq_p)
        L.append("")
        L.append("--- Rango (W4) ---")
        L.append(rng_p)
        L.append("```")
        L.append("")

    with open(REPORT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(L))


if __name__ == "__main__":
    main()
