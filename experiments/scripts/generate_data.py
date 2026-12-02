#!/usr/bin/env python3
import argparse
import bisect
import csv
import math
import os
import random
import time

SEED = 42
DEFAULT_SIZES = [100_000, 500_000, 1_000_000]
W1_W2_SIZE = 10_000
W3_FRACTION = 0.1
W4_SIZE = 1_000
SMALL_SEQSCAN_POINT = 200
SMALL_SEQSCAN_RANGE = 50
ZIPF_ALPHA = 1.2
WORKLOAD_DIR = os.path.join(os.path.dirname(__file__), "..", "workloads")


def save_single(path: str, values: list[int], header: str) -> None:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow([header])
        for v in values:
            w.writerow([v])


def save_ranges(path: str, ranges: list[tuple[int, int]]) -> None:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["lo", "hi"])
        for lo, hi in ranges:
            w.writerow([lo, hi])


def zipf_sample(data: list[int], count: int, alpha: float, rng: random.Random) -> list[int]:
    n = len(data)
    cdf = []
    acc = 0.0
    for r in range(1, n + 1):
        acc += 1.0 / math.pow(r, alpha)
        cdf.append(acc)
    total = cdf[-1]
    out = []
    for _ in range(count):
        u = rng.random() * total
        idx = bisect.bisect_left(cdf, u)
        if idx >= n:
            idx = n - 1
        out.append(data[idx])
    return out


def generate_for_size(n: int) -> None:
    t0 = time.time()
    w3_size = max(1, int(n * W3_FRACTION))

    d1 = list(range(1, n + 1))
    save_single(os.path.join(WORKLOAD_DIR, f"data_D1_N{n}.csv"), d1, "id")

    rng_d1_w1 = random.Random(SEED + 101)
    d1_w1 = rng_d1_w1.sample(d1, min(W1_W2_SIZE, n))
    save_single(os.path.join(WORKLOAD_DIR, f"w1_hits_D1_N{n}.csv"), d1_w1, "key")
    save_single(os.path.join(WORKLOAD_DIR, f"w1_hits_small_D1_N{n}.csv"), d1_w1[:SMALL_SEQSCAN_POINT], "key")

    rng_d1_w2 = random.Random(SEED + 102)
    d1_w2 = rng_d1_w2.sample(range(n + 1, 2 * n + 1), W1_W2_SIZE)
    save_single(os.path.join(WORKLOAD_DIR, f"w2_misses_D1_N{n}.csv"), d1_w2, "key")
    save_single(os.path.join(WORKLOAD_DIR, f"w2_misses_small_D1_N{n}.csv"), d1_w2[:SMALL_SEQSCAN_POINT], "key")

    d1_w3 = list(range(2 * n + 1, 2 * n + w3_size + 1))
    save_single(os.path.join(WORKLOAD_DIR, f"w3_inserts_D1_N{n}.csv"), d1_w3, "key")

    rng_d1_w4 = random.Random(SEED + 104)
    d1_w4 = [(lo, lo + 99) for lo in (rng_d1_w4.randint(1, n - 99) for _ in range(W4_SIZE))]
    save_ranges(os.path.join(WORKLOAD_DIR, f"w4_ranges_D1_N{n}.csv"), d1_w4)
    save_ranges(os.path.join(WORKLOAD_DIR, f"w4_ranges_small_D1_N{n}.csv"), d1_w4[:SMALL_SEQSCAN_RANGE])

    rng_d2 = random.Random(SEED)
    d2 = rng_d2.sample(range(1, 10 * n + 1), n)
    save_single(os.path.join(WORKLOAD_DIR, f"data_D2_N{n}.csv"), d2, "id")

    rng_d2_w1 = random.Random(SEED + 201)
    d2_w1 = rng_d2_w1.sample(d2, min(W1_W2_SIZE, n))
    save_single(os.path.join(WORKLOAD_DIR, f"w1_hits_D2_N{n}.csv"), d2_w1, "key")
    save_single(os.path.join(WORKLOAD_DIR, f"w1_hits_small_D2_N{n}.csv"), d2_w1[:SMALL_SEQSCAN_POINT], "key")

    rng_d2_w2 = random.Random(SEED + 202)
    d2_w2 = rng_d2_w2.sample(range(10 * n + 1, 20 * n + 1), W1_W2_SIZE)
    save_single(os.path.join(WORKLOAD_DIR, f"w2_misses_D2_N{n}.csv"), d2_w2, "key")
    save_single(os.path.join(WORKLOAD_DIR, f"w2_misses_small_D2_N{n}.csv"), d2_w2[:SMALL_SEQSCAN_POINT], "key")

    rng_d2_w3 = random.Random(SEED + 203)
    d2_w3 = rng_d2_w3.sample(range(20 * n + 1, 30 * n + 1), w3_size)
    save_single(os.path.join(WORKLOAD_DIR, f"w3_inserts_D2_N{n}.csv"), d2_w3, "key")

    rng_d2_w4 = random.Random(SEED + 204)
    d2_w4 = [(lo, lo + 999) for lo in (rng_d2_w4.randint(1, 10 * n - 999) for _ in range(W4_SIZE))]
    save_ranges(os.path.join(WORKLOAD_DIR, f"w4_ranges_D2_N{n}.csv"), d2_w4)
    save_ranges(os.path.join(WORKLOAD_DIR, f"w4_ranges_small_D2_N{n}.csv"), d2_w4[:SMALL_SEQSCAN_RANGE])

    rng_d3_perm = random.Random(SEED + 300)
    d2_hot_order = list(d2)
    rng_d3_perm.shuffle(d2_hot_order)

    rng_d3_w1 = random.Random(SEED + 301)
    d3_w1 = zipf_sample(d2_hot_order, W1_W2_SIZE, ZIPF_ALPHA, rng_d3_w1)
    save_single(os.path.join(WORKLOAD_DIR, f"w1_hits_D3_N{n}.csv"), d3_w1, "key")
    save_single(os.path.join(WORKLOAD_DIR, f"w1_hits_small_D3_N{n}.csv"), d3_w1[:SMALL_SEQSCAN_POINT], "key")

    rng_d3_w4 = random.Random(SEED + 304)
    d3_centers = zipf_sample(d2_hot_order, W4_SIZE, ZIPF_ALPHA, rng_d3_w4)
    d3_w4 = [(max(1, c - 499), min(10 * n, c + 500)) for c in d3_centers]
    save_ranges(os.path.join(WORKLOAD_DIR, f"w4_ranges_D3_N{n}.csv"), d3_w4)
    save_ranges(os.path.join(WORKLOAD_DIR, f"w4_ranges_small_D3_N{n}.csv"), d3_w4[:SMALL_SEQSCAN_RANGE])

    print(f"N={n:>9,} -> D1, D2, D3 + W1..W4 generados en {time.time() - t0:.2f}s")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sizes", type=int, nargs="+", default=DEFAULT_SIZES)
    args = parser.parse_args()

    os.makedirs(WORKLOAD_DIR, exist_ok=True)
    for old in os.listdir(WORKLOAD_DIR):
        if old.endswith(".csv"):
            os.remove(os.path.join(WORKLOAD_DIR, old))

    print(f"Generando datasets D1, D2, D3 (SEED={SEED}, ZIPF_ALPHA={ZIPF_ALPHA}) en {os.path.abspath(WORKLOAD_DIR)}")
    for n in args.sizes:
        generate_for_size(n)


if __name__ == "__main__":
    main()
