"""Compile the common 169-action catalogue from a paid ROOT execution."""

from collections import deque
from copy import deepcopy
from itertools import combinations

from cp1.recording import canonical, digest

from . import scenarios
from .pool_tail import salt

VERSION = "i05-adapter50-v1"


def recipes():
    result = {"ROOT": ()}

    def add(*atoms):
        name = "+".join(":".join(map(str, atom)) for atom in atoms)
        if name in result:
            raise ValueError("Duplicate action")
        result[name] = atoms

    for role in range(4):
        for quarter in range(4):
            for kind in ("D", "I"):
                for pole in ("lo", "hi"):
                    add((kind, role, quarter, pole))
        for step in (-2, -1, 1, 2):
            add(("P", role, step))
        for graph_edit in ("GA", "GR"):
            add((graph_edit, role))
        for quarter in range(4):
            for kind in ("D", "I"):
                add(
                    ("P", role, (-1, 1)[quarter % 2]),
                    (kind, role, quarter, ("lo", "hi")[quarter % 2]),
                )
                add(("GA", role), (kind, role, quarter, ("hi", "lo")[quarter % 2]))
        for graph_edit in ("GA", "GR"):
            for step in (-1, 1):
                add((graph_edit, role), ("P", role, step))
    assert len(result) == 169
    return result


RECIPES = recipes()
ACTIONS = tuple(RECIPES)
# Small public smoke menu. Every action is also part of the experimental menu.
DEMO_ACTIONS = (
    "ROOT",
    "D:0:0:lo",
    "D:0:0:hi",
    "I:0:1:hi",
    "P:0:-1",
    "GA:0",
    "GR:1",
    "GA:2+P:2:1",
)


def distances(n, edges, source):
    adjacency = [set() for _ in range(n)]
    for i, j in edges:
        adjacency[i].add(j)
        adjacency[j].add(i)
    result = {source: 0}
    pending = deque([source])
    while pending:
        i = pending.popleft()
        for j in adjacency[i]:
            if j not in result:
                result[j] = result[i] + 1
                pending.append(j)
    return result


class Menu:
    def __init__(self, task, family, block):
        if (
            task not in ("local", "maxsum", "distance-vector")
            or family not in scenarios.FAMILIES
        ):
            raise ValueError("Unknown subject or graph family")
        if type(block) is not int or block < 0:
            raise ValueError("Block must be a nonnegative integer")
        self.task, self.family, self.block = task, family, block
        if task == "distance-vector":
            (
                self.config,
                self.roles,
                self.sources,
                self.added,
                self.removed,
                self.valued,
            ) = scenarios.route(family, block)
            self.seed = salt("dv-schedule-i09", family, block)
        else:
            self.config = scenarios.local_or_maxsum(task, family, block)
            self.seed = int(
                digest([VERSION, "independent-exogenous-tape", task, family, block])[
                    :15
                ],
                16,
            )
            self.roles, self.sources, self.added, self.removed = self._graph_addresses()
        self.anchors = None

    def _graph_addresses(self):
        local = self.task == "local"
        n = len(self.config["nodes"] if local else self.config["unary"])
        edges = (
            {
                tuple(sorted((int(e["source"][1:]), int(e["target"][1:]))))
                for e in self.config["edges"]
            }
            if local
            else {tuple(sorted(e[:2])) for e in self.config["edges"]}
        )
        if len(distances(n, edges, 0)) != n:
            raise ValueError("Disconnected base graph")
        adj = [{j if i == r else i for i, j in edges if r in (i, j)} for r in range(n)]
        ranked = sorted(
            range(n),
            key=lambda i: (
                -len(adj[i]),
                digest([VERSION, "role", self.family, self.block, i]),
            ),
        )
        roles = [ranked[round(k * (n - 1) / 3)] for k in range(4)]
        sources = [
            min(
                adj[r],
                key=lambda i: (
                    -len(adj[i]),
                    digest([VERSION, "incoming", self.family, self.block, r, i]),
                ),
            )
            for r in roles
        ]
        pools = {
            "GA": set(combinations(range(n), 2)) - edges,
            "GR": {e for e in edges if len(distances(n, edges - {e}, 0)) == n},
        }
        edited = {}
        for kind, pool in pools.items():
            if len(pool) < 4:
                raise ValueError(f"Fewer than four legal {kind} edits")
            selected = []
            for role, r in enumerate(roles):
                dist = distances(n, edges, r)
                edge = min(
                    pool,
                    key=lambda e: (
                        min(dist[e[0]], dist[e[1]]),
                        dist[e[0]] + dist[e[1]],
                        digest([VERSION, kind, self.family, self.block, role, e]),
                    ),
                )
                selected.append(edge)
                pool.remove(edge)
            edited[kind] = selected
        return roles, sources, edited["GA"], edited["GR"]

    def anchor(self, trace):
        """Extract addressable decisions from ROOT, never from future executions."""
        prefix = "a" if self.task == "local" else "s"
        addresses = {
            ("interval", f"{prefix}{r}"): ("I", i) for i, r in enumerate(self.roles)
        }
        addresses.update(
            {
                ("delay", f"{prefix}{s}>{prefix}{r}"): ("D", i)
                for i, (s, r) in enumerate(zip(self.sources, self.roles, strict=True))
            }
        )
        horizon = self.config["horizon_ms"]
        candidates = {}
        for row in trace:
            t = row["time_ms"]
            if t >= horizon:
                continue
            quarter = 4 * t // horizon
            for decision in row["decisions"]:
                address = (decision["kind"], decision["entity"])
                if address not in addresses or decision["hi"] - decision["lo"] < 3:
                    continue
                key = (*addresses[address], quarter)
                rank = abs(8 * t - (2 * quarter + 1) * horizon), t, decision["ordinal"]
                if key not in candidates or rank < candidates[key][0]:
                    candidates[key] = (rank, decision)
        if len(candidates) != 32:
            raise ValueError("ROOT lacks predetermined temporal addresses")
        self.anchors = {k: deepcopy(v[1]) for k, v in candidates.items()}
        plans = [self.materialize(a) for a in ACTIONS]
        hashes = {
            digest(
                [
                    self.seed,
                    sorted(cfg["edges"], key=canonical),
                    {k: v for k, v in cfg.items() if k != "edges"},
                    sorted([*k, v] for k, v in changes.items()),
                ]
            )
            for cfg, changes in plans
        }
        if len(hashes) != len(ACTIONS):
            raise ValueError("Catalogue contains aliased physical interventions")

    def materialize(self, action):
        if action not in RECIPES:
            raise ValueError("Unknown action")
        if action != "ROOT" and self.anchors is None:
            raise ValueError("A paid ROOT execution is required")
        config = deepcopy(self.config)
        overrides = {}
        if self.task == "distance-vector":
            edges = {(i, j): w for i, j, w in config["edges"]}
        for kind, role, *args in RECIPES[action]:
            node = self.roles[role]
            if kind == "P":
                step = args[0]
                if self.task == "local":
                    config["nodes"][node]["initial"] += 2 * step
                elif self.task == "maxsum":
                    costs = config["unary"][node]
                    costs[0] += step
                    offset = min(0, min(costs))
                    config["unary"][node] = [x - offset for x in costs]
                else:
                    edges[self.valued[role]] += step
            elif kind == "GA":
                if self.task == "local":
                    u, v = self.added[role]
                    config["edges"].extend(
                        {"source": f"a{i}", "target": f"a{j}", "overrides": {}}
                        for i, j in ((u, v), (v, u))
                    )
                elif self.task == "maxsum":
                    config["edges"].append([*self.added[role], 6])
                else:
                    edge, weight = self.added[role]
                    edges[edge] = weight
            elif kind == "GR":
                edge = self.removed[role]
                if self.task == "local":
                    config["edges"] = [
                        e
                        for e in config["edges"]
                        if tuple(sorted((int(e["source"][1:]), int(e["target"][1:]))))
                        != edge
                    ]
                elif self.task == "maxsum":
                    config["edges"] = [
                        e for e in config["edges"] if tuple(sorted(e[:2])) != edge
                    ]
                else:
                    del edges[edge]
            else:
                quarter, pole = args
                anchor = self.anchors[kind, role, quarter]
                lo, base, hi = (anchor[k] for k in ("lo", "value", "hi"))
                low, high = lo + (lo == base), hi - (hi == base)
                if not lo <= low < high <= hi or base in (low, high):
                    raise ValueError("Invalid temporal intervention")
                key = anchor["kind"], anchor["entity"], anchor["ordinal"]
                overrides[key] = low if pole == "lo" else high
        if self.task == "distance-vector":
            config["edges"] = scenarios.weighted(edges)
        if self.task == "local" and len({n["initial"] for n in config["nodes"]}) < 2:
            raise ValueError("Zero initial value range")
        return config, overrides
