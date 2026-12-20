"""Convert a completed execution to a common numeric representation."""

from itertools import pairwise

import numpy as np

WINDOWS = (0, 5000, 10000, 20000, 40000, 60000)
WINDOW_NAMES = ("0–5", "5–10", "10–20", "20–40", "40–60")
METRICS = (
    "active",
    "repeat",
    "changes",
    "return",
    "size",
    "agreement",
    "edge_agreement",
)
ERROR_NAMES = ("maximum", "average", "signed", "dispersion")


def columns(with_error=False):
    names = [f"{name}@{window}" for window in WINDOW_NAMES for name in METRICS]
    if with_error:
        names += [
            f"error_{name}@{window}" for window in WINDOW_NAMES for name in ERROR_NAMES
        ]
    return names


def describe(times, values, edges, *, categorical=False, error=None):
    """Inputs are observed agent states, topology and an optional numerical residual."""
    values = np.asarray(values, dtype=float)
    times = np.asarray(times)
    if (
        values.ndim != 2
        or len(values) != len(times)
        or len(times) == 0
        or times[0] != 0
        or times[-1] > WINDOWS[-1]
        or (np.diff(times) < 0).any()
    ):
        raise ValueError("Expected ordered time layers and a time-aligned state matrix")
    keep = np.r_[np.diff(times) > 0, True]
    time = times[keep]
    state = values[keep]
    bounds = np.searchsorted(time, WINDOWS, side="right") - 1
    if categorical:
        keys = np.where(np.isnan(state), np.inf, state)
    else:
        initial = state[0, np.isfinite(state[0])]
        if not len(initial):
            initial = np.array([0.0])
        span = (
            np.ptp(initial) if np.ptp(initial) > 0 else max(1.0, np.abs(initial).max())
        )
        state = (state - initial.min()) / span
        keys = np.where(np.isnan(state), np.inf, np.rint(state / 0.001))
    changes = keys[1:] != keys[:-1]
    if categorical:
        sizes = changes.astype(float)
    else:
        with np.errstate(invalid="ignore"):
            sizes = np.abs(np.diff(state, axis=0))
        sizes = np.where(np.isnan(sizes), 1.0, sizes)
    if len(edges):
        u, v = np.asarray(edges, dtype=int).T
    common = []
    for start, stop in pairwise(bounds):
        change = changes[start:stop]
        counts = change.sum(axis=0)
        active = counts > 0
        magnitudes = sizes[start:stop][change]
        _, multiplicities = np.unique(keys[stop], return_counts=True)
        edge_agreement = (
            float((keys[stop, u] == keys[stop, v]).mean()) if len(edges) else 0.0
        )
        common.extend(
            (
                float(active.mean()),
                float((counts - active).sum() / max(1, counts.sum())),
                float(np.log1p(counts.mean())),
                float((active & (keys[start] == keys[stop])).mean()),
                float(np.log1p(magnitudes.mean())) if len(magnitudes) else 0.0,
                float(multiplicities.max() / len(counts)),
                edge_agreement,
            )
        )
    numeric = []
    if error is not None:
        residual = np.asarray(error, dtype=float).reshape(len(values), -1)[keep]
        if not np.isfinite(residual).all():
            raise ValueError("Numerical residual must be finite")
        for row in residual[bounds[1:]]:
            transformed = np.sign(row) * np.log1p(np.abs(row))
            numeric.extend(
                (
                    float(np.abs(transformed).max()),
                    float(np.abs(transformed).mean()),
                    float(transformed.mean()),
                    float(np.ptp(transformed)),
                )
            )
    return {"trace": common, "residual": common + numeric if numeric else None}


def local(raw):
    config = raw["configuration"]
    nodes = [n["id"] for n in config["nodes"]]
    index = {node: i for i, node in enumerate(nodes)}
    edges = sorted(
        {
            tuple(sorted((index[e["source"]], index[e["target"]])))
            for e in config["edges"]
        }
    )
    layers = {}
    for row in raw["trace"]:
        layers[row["time_ms"]] = row["z"]
    values = np.array([[z[node] for node in nodes] for z in layers.values()])
    initial = np.array([n["initial"] for n in config["nodes"]])
    residual = (values - initial.mean()) / max(np.ptp(initial), 1)
    return describe(list(layers), values, edges, error=residual)


def maxsum(raw):
    rows = raw["trace"]
    config = raw["config"]
    scale = max(
        1,
        sum(edge[2] for edge in config["edges"])
        + sum(max(u) - min(u) for u in config["unary"]),
    )
    edges = [edge[:2] for edge in config["edges"]]
    return describe(
        [r["time_ms"] for r in rows],
        [r["channels"] for r in rows],
        edges,
        categorical=True,
        error=[r["metrics"]["gap"] / scale for r in rows],
    )


def route(states, config, reference):
    times, values, _ = zip(*states)
    matrix = np.array(values, dtype=float)
    target = np.asarray(reference, dtype=float)
    residual = (
        np.where(np.isfinite(matrix), matrix, target + max(1, target.max())) - target
    ) / max(1, np.ptp(target))
    return describe(times, matrix, [e[:2] for e in config["edges"]], error=residual)
