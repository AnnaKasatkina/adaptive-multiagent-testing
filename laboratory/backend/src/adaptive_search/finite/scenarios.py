"""Deterministic input families used by the finite-menu testing method."""

from itertools import combinations
from random import Random

from ..local import local_profile
from ..maxsum import profile as maxsum_profile
from .pool_tail import salt

FAMILIES = ("C", "D", "E", "F")


def weighted(edges):
    return [[i, j, w] for (i, j), w in sorted(edges.items())]


def connected(n, edges):
    seen = {0}
    for _ in range(n):
        for i, j in edges:
            if i in seen or j in seen:
                seen.update((i, j))
    return len(seen) == n


def local_or_maxsum(task, family, block):
    """Reproduce the Local/Max-Sum configurations used in I05-I13."""
    if task not in ("local", "maxsum") or family not in FAMILIES:
        raise ValueError("Unknown subject or graph family")
    original = {"E": "C", "F": "D"}.get(family, family)
    rng = Random(salt("instance", task, original, block))
    n = {"C": 7, "D": 8}[original]
    pairs = {(i, i + 1) for i in range(n - 1)}
    if original == "C":
        pairs.add((0, n - 1))
        extras = [(0, 2), (1, 3), (3, 5), (4, 6)]
    else:
        pairs.update([(0, 3), (4, 7)])
        extras = [(1, 3), (0, 2), (4, 6), (5, 7)]
    pairs.update(rng.sample(extras, 2))
    if task == "maxsum":
        config = maxsum_profile("tree", n)
        config["edges"] = [[a, b, rng.randint(3, 9)] for a, b in sorted(pairs)]
        config["unary"] = [[rng.randint(0, 4) for _ in range(3)] for _ in range(n)]
    else:
        config = local_profile("development")
        config["nodes"] = [
            {
                "id": f"a{i}",
                "initial": rng.randint(-3, 11),
                "overrides": {
                    "first_update_ms": 850 + 47 * i,
                    "interval_ms": rng.randint(1100, 1800),
                    "interval_jitter_ms": 210,
                },
            }
            for i in range(n)
        ]
        config["edges"] = [
            {"source": f"a{i}", "target": f"a{j}", "overrides": {}}
            for a, b in sorted(pairs)
            for i, j in ((a, b), (b, a))
        ]
    config["name"] = f"i02-{original}-{block}"
    if family in ("C", "D"):
        return config
    rng = Random(salt("new-graph", family, block))
    if family == "E":
        pairs = {(j, 6) for j in range(6)} | {(j, j + 1) for j in range(5)} | {(0, 5)}
        pairs.add(rng.choice([(0, 2), (1, 3), (2, 4), (3, 5)]))
    else:
        pairs = {(j, j + 1) for j in (0, 1, 2, 4, 5, 6)} | {
            (j, j + 4) for j in range(4)
        }
        pairs.update(rng.sample([(0, 5), (1, 4), (1, 6), (2, 5), (2, 7), (3, 6)], 2))
    if task == "maxsum":
        old = {tuple(sorted(e[:2])): e[2] for e in config["edges"]}
        config["edges"] = [
            [i, j, old.get((i, j), 3 + salt("factor", block, i, j) % 7)]
            for i, j in sorted(pairs)
        ]
    else:
        config["edges"] = [
            {"source": f"a{i}", "target": f"a{j}", "overrides": {}}
            for a, b in sorted(pairs)
            for i, j in ((a, b), (b, a))
        ]
    config["name"] = f"x-{family}-{block}"
    return config


def route(family, block):
    """Distance-vector input plus the four role-specific static interventions."""
    rng = Random(salt("dv-world-i09", family, block))
    n = 8
    cycle = {(i, i + 1) for i in range(1, 7)} | {(1, 7)}
    chords = {
        "C": {(1, 3), (4, 6)},
        "D": {(2, 4), (2, 6), (5, 7)},
        "E": {(1, 4), (2, 5), (3, 7)},
        "F": {(1, 5), (3, 5), (3, 7), (2, 6)},
    }[family]
    interior = {edge: rng.choice([1, 1, 1, 2, 3]) for edge in sorted(cycle | chords)}
    edges = {(0, 1): rng.randint(25, 38), (0, 7): rng.randint(29, 43), **interior}
    choices = list(range(1, n))
    rng.shuffle(choices)
    roles = choices[:4]
    sources = [
        min(j if i == r else i for i, j in interior if r in (i, j)) for r in roles
    ]
    added, removed, valued = [], [], []
    unused_add = set(combinations(range(n), 2)) - set(edges)
    unused_remove = {e for e in edges if connected(n, sorted(set(edges) - {e}))}
    for i, r in enumerate(roles):

        def key(e, role=r, index=i):
            return int(role not in e), salt("dv-address", family, block, index, *e)

        value_edge = (
            ((0, 1), (0, 7))[i] if i < 2 else min(set(interior) - set(valued), key=key)
        )
        edges[value_edge] = max(3, edges[value_edge])
        add_edge = min(unused_add, key=key)
        remove_edge = min(unused_remove - {value_edge}, key=key)
        unused_add.remove(add_edge)
        unused_remove.remove(remove_edge)
        added.append(
            (add_edge, rng.randint(19, 40) if 0 in add_edge else rng.randint(2, 5))
        )
        removed.append(remove_edge)
        valued.append(value_edge)
    config = {
        "nodes": n,
        "edges": weighted(edges),
        "previous_edges": weighted({**edges, (0, 1): 1}),
        "first_update_ms": [rng.randint(0, 1100) for _ in range(n)],
        "interval_ms": [1400, 3100],
        "delay_ms": [150, 1700],
        "horizon_ms": 60000,
    }
    return config, roles, sources, added, removed, valued
