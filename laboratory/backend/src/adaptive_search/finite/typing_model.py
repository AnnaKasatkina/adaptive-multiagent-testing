"""An unsupervised codebook. Its inputs and serialized format have no outcome labels."""

import math
from dataclasses import dataclass

import numpy as np


def sqdist(values, centers):
    return np.maximum(
        (values * values).sum(axis=1)[:, None]
        + (centers * centers).sum(axis=1)
        - 2 * (values @ centers.T),
        0,
    )


def lloyd(values, count, seed, weights):
    rng = np.random.default_rng(seed)
    weighted = weights is not None
    start = (
        rng.choice(len(values), p=weights / weights.sum())
        if weighted
        else rng.integers(len(values))
    )
    centers = [values[start]]
    nearest = sqdist(values, np.array(centers))[:, 0]
    for _ in range(1, count):
        if not nearest.sum():
            break
        ranked = nearest * weights if weighted else nearest
        centers.append(values[rng.choice(len(values), p=ranked / ranked.sum())])
        nearest = np.minimum(nearest, sqdist(values, np.array(centers[-1:]))[:, 0])
    centers = np.array(centers)
    for _ in range(50):
        distances = sqdist(values, centers)
        assigned = distances.argmin(axis=1)
        sizes = np.bincount(assigned, minlength=len(centers))

        def center(i, size, distances=distances, assigned=assigned):
            if not size:
                return values[np.argmax(distances.min(axis=1))]
            mask = assigned == i
            return (
                np.average(values[mask], axis=0, weights=weights[mask])
                if weighted
                else values[mask].mean(axis=0)
            )

        updated = np.array([center(i, size) for i, size in enumerate(sizes)])
        if np.allclose(centers, updated, atol=1e-5, rtol=0):
            break
        centers = updated
    residual = sqdist(values, centers).min(axis=1)
    return centers, float(residual @ weights if weighted else residual.sum())


def robust_scale(values):
    quantiles = np.quantile(values, [0.10, 0.50, 0.90], axis=0)
    return quantiles[1], np.maximum(quantiles[2] - quantiles[0], 0.002)


def transform(values, center, width, count_error=0, emphasize_end=False):
    transformed = np.clip((values - center) / width, -8.0, 8.0)
    if count_error:
        base = transformed.shape[-1] - count_error
        # Equal aggregate weight for dynamics and residual features.
        transformed[..., -count_error:] *= math.sqrt(base / count_error)
        if emphasize_end:
            transformed[..., -8:-4] *= 1.5
            transformed[..., -4:] *= 2.5
    return transformed


@dataclass
class Codebook:
    center: np.ndarray
    width: np.ndarray
    centers: np.ndarray
    count_error: int
    reference: dict
    groups: dict
    cuts: dict
    rarity: dict
    typical_error: dict
    emphasize_end: bool = False
    regimes: np.ndarray | None = None

    def encode(self, values):
        return transform(
            np.asarray(values, dtype=float),
            self.center,
            self.width,
            self.count_error,
            self.emphasize_end,
        )

    def assign(self, values):
        values = np.asarray(values, dtype=float)
        return self.nearest(values, self.encode(values))

    def nearest(self, values, embedded):
        distance = sqdist(embedded, self.centers)
        if self.regimes is not None:
            compatible = np.equal.outer(values[:, -4] <= 1e-6, self.regimes)
            usable = compatible.any(axis=1)
            distance[usable] = np.where(compatible[usable], distance[usable], np.inf)
        return distance.argmin(axis=1)

    def novelty(self, embedded, family, *, exclude=None):
        refs = self.reference[family]
        blocks = self.groups[family]
        distances = sqdist(embedded, refs)
        if exclude is not None:
            distances[np.equal.outer(exclude, blocks)] = np.inf
        near = np.array(
            [distances[:, blocks == block].min(axis=1) for block in np.unique(blocks)]
        ).T
        return np.sqrt(np.partition(near, 2, axis=1)[:, 2] / embedded.shape[1])

    def classify(self, vectors, family, *, exclude=None):
        vectors = np.asarray(vectors)
        embed = self.encode(vectors)
        labels = self.nearest(vectors, embed)
        score = self.novelty(embed, family, exclude=exclude)
        rare = self.rarity[family][labels]
        unusual = (score > self.cuts[family]) | (rare < 0.075)
        severity = np.zeros(len(vectors))
        if self.count_error:
            severity = vectors[:, -4]
        return labels, unusual, embed, score, severity

    def catalog(self, names):
        names = np.array(names)
        order = np.argsort(-np.abs(self.centers), axis=1, kind="stable")[:, :3]
        return [
            {
                "category": i,
                "automatic_summary": [
                    {
                        "feature": str(names[j]),
                        "direction": "high" if row[j] >= 0 else "low",
                        "standardized": float(row[j]),
                    }
                    for j in order[i]
                ],
                "near_reference_at_end": (
                    bool(self.regimes[i]) if self.regimes is not None else None
                ),
            }
            for i, row in enumerate(self.centers)
        ]


def fit(vectors, families, blocks, *, count_error=0, seed=13011, variant="initial"):
    values = np.asarray(vectors, dtype=float)
    families = np.asarray(families)
    blocks = np.asarray(blocks)
    if values.ndim != 2 or len(values) != len(families) or len(values) != len(blocks):
        raise ValueError("Expected aligned feature vectors and independent blocks")
    if (
        not np.isfinite(values).all()
        or count_error < 0
        or count_error >= values.shape[1]
        or any(
            len(np.unique(blocks[families == family])) < 4 for family in set(families)
        )
    ):
        raise ValueError(
            "Invalid features or fewer than four independent reference blocks"
        )
    center, width = robust_scale(values)
    emphasize = variant in ("tail", "stratified")
    embedded = transform(values, center, width, count_error, emphasize)
    book = Codebook(center, width, None, count_error, {}, {}, {}, {}, {}, emphasize)
    weights = np.ones(len(values))
    for family in sorted(set(families)):
        where = families == family
        book.reference[family] = embedded[where]
        book.groups[family] = blocks[where]
        holdout = book.novelty(embedded[where], family, exclude=blocks[where])
        book.cuts[family] = max(0.005, float(np.quantile(holdout, 0.90)))
        if emphasize:
            baseline = max(0.005, float(np.quantile(holdout, 0.60)))
            relief = 1 + np.minimum(8.0, (holdout / baseline) ** 2)
            weights[where] = relief / relief.mean()
    k = min(16, max(4, int(np.sqrt(len(set(zip(families, blocks)))) * 2)))

    def prototypes(where, count):
        return min(
            (
                lloyd(
                    embedded[where],
                    count,
                    seed + i,
                    weights[where] if emphasize else None,
                )
                for i in range(4)
            ),
            key=lambda pair: pair[1],
        )[0]

    if count_error and variant == "stratified":
        low = values[:, -4] <= 1e-6
        groups, centers = [], []
        share = np.sqrt(low.sum()) / (np.sqrt(low.sum()) + np.sqrt((~low).sum()))
        low_count = min(k - 1, max(1, round(k * share)))
        for gate, count in [(True, low_count), (False, k - low_count)]:
            ids = np.flatnonzero(low == gate)
            if len(ids):
                fitted = prototypes(ids, count)
                centers.extend(sorted(fitted, key=lambda row: tuple(row)))
                groups.extend([gate] * len(fitted))
        book.regimes = np.asarray(groups)
    else:
        centers = sorted(
            prototypes(np.arange(len(values)), k), key=lambda row: tuple(row)
        )
    book.centers = np.array(centers)
    for family in sorted(set(families)):
        where = families == family
        ref = embedded[where]
        selection = book.nearest(values[where], ref)
        book.rarity[family] = np.bincount(selection, minlength=len(centers)) / len(
            selection
        )
        book.typical_error[family] = (
            float(np.quantile(values[where, -4], 0.75)) if count_error else 0.0
        )
    return book
