"""POOL-TAIL over an action-aligned bank of independently checked outcomes.

The full policy and the frozen-weight control reproduce the I06-I11 selection
rules. The policy receives only observations of actions it has already chosen.
"""

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from math import comb

import numpy as np

from .search_automatic import initial_weights


def salt(*parts):
    return int.from_bytes(sha256(repr(parts).encode()).digest()[:8], "big")


def campaign_order(actions, seed):
    return sorted(range(len(actions)), key=lambda i: salt("campaign", seed, i))


def uniform_order(actions, seed):
    return [
        "ROOT",
        *sorted(
            actions[1:], key=lambda a: sha256(f"c50-tie|{seed}|{a}".encode()).digest()
        ),
    ]


@dataclass
class PoolModel:
    actions: tuple
    families: np.ndarray
    blocks: np.ndarray
    labels: dict
    outcomes: np.ndarray
    bins: np.ndarray


def train(reference, actions):
    actions = tuple(actions)
    if not actions or actions[0] != "ROOT" or len(set(actions)) != len(actions):
        raise ValueError("Unique action IDs with ROOT first are required")
    conditions = defaultdict(dict)
    for sample in reference:
        condition = conditions[sample["family"], sample["block"]]
        if sample["action"] in condition:
            raise ValueError("Duplicate reference action")
        if sample.get("status", "ok") != "ok":
            raise ValueError("Reference bank requires successful, checked observations")
        label, bin_ = sample["label"], sample["bin"]
        if label is not None and (not isinstance(label, str) or not label):
            raise ValueError("Expected an adverse label or None")
        if not isinstance(bin_, str):
            raise TypeError("Expected a string response bin")
        condition[sample["action"]] = label, bin_
    if not conditions or any(set(row) != set(actions) for row in conditions.values()):
        raise ValueError("Each reference condition needs one observation per action")
    # Original donor order is block then family, which also keeps ties stable.
    table = sorted(conditions.items(), key=lambda item: (item[0][1], item[0][0]))
    labels = {None: 0}
    outcomes, bins = [], []
    for _, samples in table:
        outcomes.append(
            [labels.setdefault(samples[a][0], len(labels)) for a in actions]
        )
        bins.append([samples[a][1] for a in actions])
    return PoolModel(
        actions,
        np.array([key[0] for key, _ in table]),
        np.array([key[1] for key, _ in table]),
        labels,
        np.asarray(outcomes),
        np.asarray(bins),
    )


class PoolTail:
    def __init__(self, model, family, seed, *, feedback=True):
        if family not in model.families:
            raise ValueError("Target family not in reference bank")
        self.model = model
        self.weights = initial_weights(model.families, family)
        self.order = campaign_order(model.actions, seed)
        self.feedback = feedback
        self.used = set()
        self.discovered = set()
        self.pending = None

    def choose(self, budget):
        if self.pending is not None:
            raise ValueError("Missing paid response")
        m = self.model
        available = np.array([i for i in range(len(m.actions)) if i not in self.used])
        count = len(available)
        if not 1 <= budget <= count:
            raise ValueError("Remaining budget does not fit available actions")
        if not self.used:
            self.pending = 0
        else:
            outcomes = m.outcomes[:, available]
            new = (outcomes != 0) & ~np.isin(outcomes, list(self.discovered))
            immediate = self.weights @ new
            score = np.zeros(count)
            if budget == 1:
                score = immediate
            elif budget < count:
                denominator = comb(count - 1, budget - 1)
                factors = np.array(
                    [
                        comb(count - 1 - n, budget - 1) / denominator
                        if count - 1 - n >= budget - 1
                        else 0.0
                        for n in range(count + 1)
                    ]
                )
                for code in m.labels.values():
                    if code and code not in self.discovered:
                        carries = outcomes == code
                        score += (self.weights * factors[carries.sum(axis=1)]) @ carries
            indices = {i: position for position, i in enumerate(available)}
            self.pending = max(
                (i for i in self.order if i in indices),
                key=lambda i: (
                    round(float(score[indices[i]]), 9),
                    round(float(immediate[indices[i]]), 9),
                ),
            )
        return m.actions[self.pending]

    def observe(self, action, label, bin_="NA", *, ok=True):
        m = self.model
        if self.pending is None or action != m.actions[self.pending]:
            raise ValueError("Reply does not match the paid action")
        slot = self.pending
        if self.feedback and ok:
            code = m.labels.get(label, -1)
            if code > 0:
                self.discovered.add(code)
            equivalent = m.outcomes[:, slot] == code
            matching = equivalent & (m.bins[:, slot] == bin_)
            if len(set(m.blocks[matching])) < 2:
                matching = equivalent
            if len(set(m.blocks[matching])) >= 2:
                updated = self.weights * (1.0 + 2.0 * matching)
                self.weights = 0.95 * updated / updated.sum() + 0.05 / len(updated)
        self.used.add(slot)
        self.pending = None


def search(model, family, seed, budget, run, *, feedback=True):
    """Call the subject exactly once for each selected intervention."""
    if not 1 <= budget <= len(model.actions):
        raise ValueError("Invalid attempt budget")
    policy = PoolTail(model, family, seed, feedback=feedback)
    timeline = []
    for remaining in range(budget, 0, -1):
        action = policy.choose(remaining)
        result = run(action)
        ok = result.get("status", "ok") == "ok"
        policy.observe(action, result.get("label"), result.get("bin", "NA"), ok=ok)
        timeline.append(
            {
                "action": action,
                "status": result.get("status", "ok"),
                "label": result.get("label") if ok else None,
            }
        )
    return timeline
