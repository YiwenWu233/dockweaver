"""Aggregation, confidence intervals, and paired comparisons."""
from __future__ import annotations

import math
import random
from typing import Any, Iterable


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def summarize_results(results: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = list(results)
    n = len(rows)
    out: dict[str, Any] = {"n": n}
    for metric in (
        "build_success",
        "runtime_success",
        "functional_success",
        "static_match",
        "validated",
        "verification_success",
    ):
        vals = [r.get(metric) for r in rows if r.get(metric) is not None]
        k = sum(1 for v in vals if v is True)
        lo, hi = wilson_ci(k, len(vals)) if vals else (0.0, 1.0)
        out[metric] = {
            "k": k,
            "n_defined": len(vals),
            "n_total": n,
            "rate": (k / len(vals)) if vals else None,
            "ci95": [lo, hi],
        }

    def _mean(path: tuple[str, ...]) -> float | None:
        vals: list[float] = []
        for row in rows:
            cur: Any = row
            for key in path:
                cur = cur.get(key) if isinstance(cur, dict) else None
            if isinstance(cur, (int, float)) and not isinstance(cur, bool):
                vals.append(float(cur))
        return sum(vals) / len(vals) if vals else None

    out["mean_debug_rounds"] = _mean(("debug_rounds",))
    out["mean_prompt_tokens"] = _mean(("llm", "prompt_tokens"))
    out["mean_completion_tokens"] = _mean(("llm", "completion_tokens"))
    out["status_counts"] = _count_status(rows)
    return out


def _count_status(rows: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        status = str(row.get("status", "unknown"))
        counts[status] = counts.get(status, 0) + 1
    return counts


def paired_bootstrap(
    a: dict[str, float],
    b: dict[str, float],
    *,
    n_boot: int = 5000,
    seed: int = 42,
) -> dict[str, Any]:
    """Paired comparison of a - b on the intersection of keys.

    For binary metrics this is a paired difference in proportions; for
    continuous metrics it is a paired mean difference.  The p-value is a
    two-sided bootstrap sign test (fraction of resampled differences on the
    opposite side of zero, doubled).
    """
    keys = sorted(set(a) & set(b))
    diffs = [float(a[k]) - float(b[k]) for k in keys]
    n = len(diffs)
    if n == 0:
        return {"n": 0, "mean_diff": None, "ci95": [None, None], "p_value": None}
    rng = random.Random(seed)
    boot_means = []
    for _ in range(n_boot):
        sample = [diffs[rng.randrange(n)] for _ in range(n)]
        boot_means.append(sum(sample) / n)
    boot_means.sort()
    lo = boot_means[int(0.025 * n_boot)]
    hi = boot_means[min(n_boot - 1, int(0.975 * n_boot))]
    mean_diff = sum(diffs) / n
    if mean_diff == 0:
        p = 1.0
    else:
        opposite = sum(1 for d in boot_means if (d <= 0 if mean_diff > 0 else d >= 0))
        p = min(1.0, 2.0 * opposite / n_boot)
    return {
        "n": n,
        "mean_diff": mean_diff,
        "ci95": [lo, hi],
        "p_value": p,
        "wins": sum(1 for d in diffs if d > 0),
        "losses": sum(1 for d in diffs if d < 0),
        "ties": sum(1 for d in diffs if d == 0),
    }
