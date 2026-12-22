"""Independently verify the numerical outcome from observed states."""

import bisect
import itertools
import math


def channel_assignment(problem, observed):
    u = problem["unary"]
    n = len(u)
    q = len(u[0])
    x = tuple(observed)
    if not (
        0 < n <= 12
        and q == 3
        and all(len(r) == q for r in u)
        and len(x) == n
        and all(isinstance(a, int) and 0 <= a < q for a in x)
    ):
        raise ValueError(
            "checker contract: n in 1..12, each agent exactly three valid channels"
        )
    edges = [(int(i), int(j), w) for i, j, w in problem["edges"]]
    if any(not (0 <= i < n and 0 <= j < n and i != j) for i, j, w in edges):
        raise ValueError("invalid edge")

    def factors(at):
        return sum(r[c] for r, c in zip(u, at)) + sum(
            w for i, j, w in edges if at[i] == at[j]
        )

    fx = factors(x)
    matched = sum(x[i] == x[j] for i, j, w in edges)
    best = fx
    best1 = fx
    for a in itertools.product(range(q), repeat=n):
        cost = factors(a)
        best = min(best, cost)
        if cost < best1 and sum(i != j for i, j in zip(x, a)) == 1:
            best1 = cost
    gap = fx - best
    gain = fx - best1
    label = (
        (
            ("conflict" if matched else "preferences")
            + "/"
            + ("one-step-improvable" if gain > 0 else "one-step-minimum")
        )
        if gap > 0
        else None
    )
    return {
        "signature": label,
        "severity": gap,
        "cost": fx,
        "optimum": best,
        "conflicts": matched,
        "best_one_sensor_gain": gain,
    }


def local_trajectory(problem, observations):
    horizon = problem["horizon_ms"]
    agents = tuple(q["id"] for q in problem["nodes"])
    init = [q["initial"] for q in problem["nodes"]]
    if horizon != 60000:
        raise ValueError("this checker supports the frozen 60000ms label specification")
    lo, hi = min(init), max(init)
    span = hi - lo
    mean = math.fsum(init) / len(init)
    if not span > 0:
        raise ValueError("requires positive initial range")
    times = []
    states = []
    for t, z in observations:
        if times and t < times[-1]:
            raise ValueError("timestamps must be ordered")
        if set(z) != set(agents) or any(not math.isfinite(i) for i in z.values()):
            raise ValueError("incomplete or nonfinite state")
        if times and times[-1] == t:
            states[-1] = tuple(z[a] for a in agents)
        else:
            times.append(t)
            states.append(tuple(z[a] for a in agents))
    if not times or times[0] != 0 or times[-1] != horizon:
        raise ValueError("incomplete time horizon")
    # Right-continuous held states: an observation at exact timestamp replaces the preceding layer.
    def index(t):
        return bisect.bisect_right(times, t) - 1

    error = [max(abs(y - mean) for y in v) / span for v in states]
    spread = [(max(v) - min(v)) / span for v in states]
    precise = 0.001
    threshold = 0.01
    outcome_bad = error[-1] >= threshold
    bias = all(
        error[i] >= threshold and spread[i] <= precise
        for i in range(index(horizon - 10000), len(times))
    )
    outside = any(
        min(v) < lo - 0.01 * span or max(v) > hi + 0.01 * span for v in states
    )
    # Mark closed-at-left, open-at-right intervals of continuously high precision. If a later
    # bad layer begins exactly after 5000ms of high precision this suffices for relapse.
    last_precise = None
    first_qualified = None
    for i, (t, e) in enumerate(zip(times, error)):
        if e <= precise and last_precise is None:
            last_precise = t
        if e > precise and last_precise is not None:
            if t - last_precise >= 5000:
                first_qualified = last_precise + 5000
                break
            last_precise = None
    relapse = first_qualified is not None and any(
        e >= threshold for t, e in zip(times, error) if t >= first_qualified
    )
    oscill = False
    for a in range(len(agents)):
        signs = []
        for state in states[index(horizon - 20000) :]:
            v = (state[a] - mean) / span
            if abs(v) > 0.01:
                signs.append(v > 0)
        if sum(i != j for i, j in itertools.pairwise(signs)) >= 4:
            oscill = True
            break
    e2, e4, e6 = (error[index(k)] for k in (20000, 40000, 60000))
    growth = e4 >= 2 * max(e2, precise) and e6 >= 2 * e4
    adverse = outcome_bad or outside or relapse
    category = (
        ("biased_consensus" if bias else "inaccurate" if outcome_bad else "transient")
        if adverse
        else ("accurate" if error[-1] <= precise else "intermediate")
    )
    tags = [
        name
        for name, flag in [
            ("growth", growth),
            ("oscillation", oscill),
            ("outside", outside),
            ("relapse", relapse),
        ]
        if flag
    ]
    label = "|".join([category, *tags]) if adverse else None
    return {
        "signature": label,
        "adverse": adverse,
        "outcome": category,
        "precise": error[-1] <= precise,
        "E": error[-1],
        "Q": spread[-1],
        "severity": error[-1],
        "growth": growth,
        "oscillation": oscill,
        "outside": outside,
        "relapse": relapse,
        "threshold": threshold,
    }


def derive(name, trace):
    if name == "local":
        return local_trajectory(
            trace["configuration"], ((r["time_ms"], r["z"]) for r in trace["trace"])
        )
    if name == "maxsum":
        if trace["trace"][-1]["time_ms"] != trace["config"]["horizon_ms"]:
            raise ValueError("incomplete horizon")
        return channel_assignment(trace["config"], trace["trace"][-1]["channels"])
    raise ValueError("unknown system")


def discrepancies(derived, claimed):
    # Threshold, flags, canonical label, all Max integer fields compare exactly. Tolerance on
    # reported real E/Q/severity only; it never softens the discrete threshold or class.
    def eq(k, v, w):
        if (
            k in ("E", "Q", "severity")
            and isinstance(v, float)
            and isinstance(w, (float, int))
        ):
            return math.isclose(v, w, rel_tol=1e-13, abs_tol=1e-15)
        return v == w

    return {
        k: [v, claimed.get(k)]
        for k, v in derived.items()
        if k not in claimed or not eq(k, v, claimed[k])
    }
