"""Single-destination asynchronous distance-vector Bellman–Ford."""

import heapq
from copy import deepcopy

from cp1.event_engine import EventDecisions
from cp1.recording import digest


def neighbors(edges, n):
    adjacent = [{} for _ in range(n)]
    for u, v, w in edges:
        if (
            any(type(x) is not int for x in (u, v, w))
            or not 0 <= u < v < n
            or w < 1
            or v in adjacent[u]
        ):
            raise ValueError("Invalid positive undirected edge")
        adjacent[u][v], adjacent[v][u] = w, w
    return [dict(sorted(row.items())) for row in adjacent]


def profile(name="development"):
    if name not in ("development", "cold", "heldout", "holdout"):
        raise ValueError("Unknown distance-vector profile")
    edges = [
        [0, 1, 29],
        [0, 5, 36],
        [1, 2, 1],
        [1, 5, 2],
        [2, 3, 1],
        [2, 5, 2],
        [3, 4, 1],
        [4, 5, 1],
    ]
    old = [[u, v, 1 if (u, v) == (0, 1) else w] for u, v, w in edges]
    return {
        "nodes": 6,
        "edges": edges,
        "previous_edges": None if name == "cold" else old,
        "first_update_ms": [0, 100, 230, 360, 490, 610],
        "interval_ms": [1400, 3100],
        "delay_ms": [150, 1700],
        "horizon_ms": 60000,
    }


def initial_table(config, current):
    """Install the pre-change routing table using deterministic relaxation."""
    n = len(current)
    distances = [0] + [None] * (n - 1)
    old = config.get("previous_edges")
    if old is None:
        return distances, [None] * n, [{} for _ in current]
    adjacent = neighbors(old, n)
    for _ in range(n - 1):
        for i in range(1, n):
            paths = [
                distances[j] + w
                for j, w in adjacent[i].items()
                if distances[j] is not None
            ]
            if paths:
                d = min(paths)
                distances[i] = d if distances[i] is None else min(d, distances[i])
    hops = [None]
    for i in range(1, n):
        paths = [
            j
            for j, w in adjacent[i].items()
            if distances[j] is not None and distances[j] + w == distances[i]
        ]
        hops.append(min(paths) if paths else None)
    inbox = [
        {j: distances[j] for j in row if j in adjacent[i]}
        for i, row in enumerate(current)
    ]
    return distances, hops, inbox


def simulate(config, seed, *, overrides=None, parent=None, cut=None, capture=True):
    n = config["nodes"]
    horizon = config["horizon_ms"]
    first = config["first_update_ms"]
    if (
        type(n) is not int
        or n < 2
        or type(seed) is not int
        or len(first) != n
        or type(horizon) is not int
        or horizon <= 0
        or any(type(t) is not int or not 0 <= t <= horizon for t in first)
    ):
        raise ValueError("Invalid time or agent count")
    for key in ("interval_ms", "delay_ms"):
        lo, hi = config[key]
        if type(lo) is not int or type(hi) is not int or not 1 <= lo <= hi:
            raise ValueError("Invalid timing bounds")
    adjacent = neighbors(config["edges"], n)
    distances, hops, inbox = initial_table(config, adjacent)
    if parent is not None and (
        not capture or config != parent["config"] or not parent["trace"]
    ):
        raise ValueError("Replay needs the original configuration and full trace")
    if cut is not None and (
        parent is None or type(cut) is not int or not 0 <= cut < len(parent["trace"])
    ):
        raise ValueError("Invalid prefix")
    stop = (
        (len(parent["trace"]) - 1 if cut is None else cut) if parent is not None else -1
    )
    source = EventDecisions(seed)
    overrides = dict(overrides or {})
    used = set()
    queue, watermarks = [], {}
    seq = 0
    sent = delivered = steps = 0
    trace = []
    states = [(0, tuple(distances), tuple(hops))]

    def push(time, order, agent, message=None):
        nonlocal seq
        seq += 1
        heapq.heappush(queue, (time, order, agent, seq, message))

    def decide(kind, entity):
        key = (kind, entity, source.counters.get(f"{kind}:{entity}", 0))
        if key in overrides:
            used.add(key)
        return source.choose(
            kind, entity, *config[f"{kind}_ms"], explicit=overrides.get(key)
        )

    def record(time, event, messages):
        row = {
            "time_ms": time,
            "event": event,
            "sent": messages,
            "decisions": list(source.records),
            "distances": list(distances),
            "hops": list(hops),
        }
        if len(trace) <= stop:
            prior = parent["trace"][len(trace)]
            if row != prior and digest(row) != digest(prior):
                raise ValueError("Distance-vector replay mismatch")
        trace.append(row)

    source.begin()
    if capture:
        record(0, {"kind": "start"}, [])
    for i, time in enumerate(first):
        push(time, 1, i)
    push(horizon, 3, -1)
    while queue:
        t, order, i, _, payload = heapq.heappop(queue)
        steps += 1
        decisions = (
            parent["trace"][len(trace)]["decisions"] if len(trace) <= stop else None
        )
        source.begin(decisions)
        messages = []
        if order == 1:
            event = {"kind": "update", "agent": i}
            if i:
                choices = [
                    (w + inbox[i][j], j)
                    for j, w in adjacent[i].items()
                    if inbox[i].get(j) is not None
                ]
                distance, hop = min(choices) if choices else (None, None)
                if (distance, hop) != (distances[i], hops[i]):
                    distances[i], hops[i] = distance, hop
                    row = (t, tuple(distances), tuple(hops))
                    if states[-1][0] == t:
                        states[-1] = row
                    else:
                        states.append(row)
            push(t + decide("interval", f"s{i}"), 1, i)
            for j in adjacent[i]:
                lag = decide("delay", f"s{i}>s{j}")
                edge = (i, j)
                due = max(t + lag, watermarks.get(edge, 0))
                watermarks[edge] = due
                push(due, 2, j, (i, distances[i]))
                sent += 1
                if capture:
                    messages.append([i, j, distances[i], t, lag, due])
        elif order == 2:
            sender, estimate = payload
            inbox[i][sender] = estimate
            delivered += 1
            event = {
                "kind": "delivery",
                "agent": i,
                "sender": sender,
                "estimate": estimate,
            }
        else:
            event = {"kind": "finish"}
        source.finish()
        if capture:
            record(t, event, messages)
        if order == 3:
            break
    if used != set(overrides):
        raise ValueError("An override was never consumed")
    if parent is not None and cut is None and len(trace) != len(parent["trace"]):
        raise ValueError("Distance-vector replay length mismatch")
    pending = [
        (j, payload[0], payload[1]) for _, order, j, _, payload in queue if order == 2
    ]
    return {
        "config": deepcopy(config),
        "seed": seed,
        "overrides": [[*k, v] for k, v in sorted(overrides.items())],
        "trace": trace,
        "states": states,
        "inbox": inbox,
        "pending": pending,
        "sent": sent,
        "delivered": delivered,
        "processed_events": steps,
        "prefix_events": max(0, stop) if cut is not None else 0,
    }


def fingerprint(result):
    return digest(
        [
            result["config"],
            result["seed"],
            result["overrides"],
            result["states"],
            result["pending"],
            result["sent"],
            result["delivered"],
        ]
    )
