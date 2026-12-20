"""Independent numerical oracle and observable route classification."""

from heapq import heappop, heappush


def oracle(config):
    n = config["nodes"]
    adjacent = [[] for _ in range(n)]
    for u, v, w in config["edges"]:
        adjacent[u].append((v, w))
        adjacent[v].append((u, w))
    answer = [None] * n
    pending = [(0, 0)]
    while pending:
        d, u = heappop(pending)
        if answer[u] is not None:
            continue
        answer[u] = d
        for v, weight in adjacent[u]:
            if answer[v] is None:
                heappush(pending, (d + weight, v))
    if any(d is None for d in answer):
        raise ValueError("Distance-vector experiment requires a connected graph")
    return tuple(answer)


def has_loop(hops):
    for u in range(1, len(hops)):
        visited = set()
        while u not in (0, None):
            if u in visited:
                return True
            visited.add(u)
            u = hops[u]
    return False


def stability_bound_ms(config):
    """Conservative envelope for connected static graphs and nonnegative old estimates."""
    interval, delay = config["interval_ms"][1], config["delay_ms"][1]
    rounds = max(config["nodes"] - 1, max(oracle(config)))
    return (
        max(config["first_update_ms"])
        + rounds * (2 * interval + delay + 1)
        + interval
        + delay
        + 1
    )


def assess(result):
    config = result["config"]
    optimal = oracle(config)
    _, distances, hops = result["states"][-1]
    loop = has_loop(hops)
    transient = any(has_loop(h) for _, _, h in result["states"])
    under = sum(v is not None and v < best for v, best in zip(distances, optimal))
    over = sum(v is None or v > best for v, best in zip(distances, optimal))
    if loop:
        label = "terminal_loop"
    elif under and over:
        label = "mixed_estimates"
    elif under:
        label = "underestimated"
    elif over:
        label = "overestimated_or_missing"
    elif transient:
        label = "recovered_loop"
    else:
        label = None
    edges = {(u, v): w for u, v, w in config["edges"]}
    valid_hops = all(
        h is not None
        and (min(i, h), max(i, h)) in edges
        and optimal[i] == optimal[h] + edges[min(i, h), max(i, h)]
        for i, h in enumerate(hops)
        if i
    )
    caches_sound = all(
        result["inbox"][i].get(j) == optimal[j]
        and result["inbox"][j].get(i) == optimal[i]
        for i, j in edges
    )
    pending_sound = all(value == optimal[j] for _, j, value in result["pending"])
    stable = (
        distances == optimal
        and not loop
        and valid_hops
        and caches_sound
        and pending_sound
    )
    last_mismatch = max(
        (
            i
            for i, (_, d, h) in enumerate(result["states"])
            if d != optimal or has_loop(h)
        ),
        default=-1,
    )
    settled = None
    if last_mismatch + 1 < len(result["states"]):
        settled = result["states"][last_mismatch + 1][0]
    return {
        "signature": label,
        "severity": under + over + int(loop),
        "under": under,
        "over": over,
        "optimal": list(optimal),
        "distances": list(distances),
        "correct": distances == optimal and not loop,
        "transient_loop": transient,
        "stable": stable,
        "stayed_correct_from_ms": settled,
    }
