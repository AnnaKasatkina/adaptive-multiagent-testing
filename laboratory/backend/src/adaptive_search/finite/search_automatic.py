"""Budgeted search using only automatically assigned behaviors and observations."""

from dataclasses import dataclass
from math import comb

import numpy as np

from .typing_model import sqdist


@dataclass
class Bank:
    actions: tuple
    families: np.ndarray
    types: np.ndarray
    unusual: np.ndarray
    embeddings: np.ndarray
    risk: np.ndarray
    risks_by_family: dict


def initial_weights(families, target):
    groups, sizes = np.unique(families, return_counts=True)
    if len(groups) == 1:
        return np.full(len(families), 1 / len(families))
    priors = {
        family: (0.5 if family == target else 0.5 / (len(groups) - 1)) / size
        for family, size in zip(groups, sizes, strict=True)
    }
    return np.array([priors[f] for f in families])


class Policy:
    def __init__(self, bank, family, order, *, feedback=True, variant="initial"):
        self.bank, self.family, self.order = bank, family, tuple(order)
        self.prior = initial_weights(bank.families, family)
        self.weights = self.prior.copy()
        self.feedback = feedback
        self.variant = variant
        self.training_thresholds = np.array(
            [bank.risks_by_family[f] for f in bank.families]
        )
        self.seen = np.zeros(int(bank.types.max()) + 1, dtype=int)
        self.used = set()
        self.pending = None
        self.replies = []

    def choose(self, remaining):
        if self.pending is not None:
            raise ValueError("A previous proposal has no reply")
        bank = self.bank
        available = np.array([i for i in self.order if i not in self.used])
        if not 1 <= remaining <= len(available):
            raise ValueError("Invalid remaining budget")
        if not self.used:
            self.pending = 0
            return bank.actions[0]
        types = bank.types[:, available]
        support = bank.unusual[:, available] | (
            bank.risk[:, available] > self.training_thresholds[:, None]
        )
        # The same finite-menu idea as TAIL. Types achievable by many other actions
        # have little priority. Soft discount keeps an observed type explorable.
        count = len(available)
        n_after = remaining - 1
        denominator = comb(count - 1, n_after)
        tail = np.array(
            [
                comb(count - hits, n_after) / denominator
                if hits and count - hits >= n_after
                else 0.0
                for hits in range(count + 1)
            ]
        )
        score = np.zeros(len(available))
        switched = types != bank.types[:, :1]
        if self.variant != "initial":
            displacement = bank.embeddings[:, available] - bank.embeddings[:, :1]
            contrast = np.sqrt(np.mean(displacement * displacement, axis=-1))
            contrast = (1.0 + 0.75 * switched) * (1.0 + np.minimum(2.0, contrast))
        for code in range(len(self.seen)):
            mask = (types == code) & support
            hit = mask.sum(axis=1)
            discount = 1.0 + 0.5 * self.seen[code]
            if self.variant != "initial":
                marginal = self.weights * (0.03 + 0.97 * tail[hit]) / discount
                score += marginal @ (mask * contrast)
            else:
                marginal = self.weights * (0.15 + 0.85 * tail[hit]) / discount
                score += marginal @ mask
        # Weak diversity term remains available for patterns in the interior of the catalog.
        interior = np.array(
            [(0.03 / (1 + 0.5 * self.seen[code])) for code in range(len(self.seen))]
        )
        score += self.weights @ interior[types]
        self.pending = int(available[np.round(score, 12).argmax()])
        return bank.actions[self.pending]

    def observe(self, action, category, unusual, embedded, severity):
        if self.pending is None or action != self.bank.actions[self.pending]:
            raise ValueError("Reply does not match the paid action")
        slot = self.pending
        # Entirely novel patterns can be outside the bank. They still inform its
        # weights through continuous distance, while known descriptors are softly counted.
        if category < len(self.seen) and (
            unusual or severity > self.bank.risks_by_family[self.family]
        ):
            self.seen[category] += 1
        if self.feedback:
            distance = sqdist(
                np.atleast_2d(embedded), self.bank.embeddings[:, slot]
            ).ravel()
            positive = distance[distance > 1.0e-8]
            if len(positive):
                kernel = np.exp(-0.5 * distance / np.median(positive))
                likelihood = self.prior * kernel
                self.weights = 0.6 * self.prior + 0.4 * likelihood / likelihood.sum()
        self.replies.append((action, int(category), bool(unusual)))
        self.used.add(slot)
        self.pending = None

    def reject(self, action):
        """Consume a failed paid trial without fabricating a behaviour observation."""
        if self.pending is None or action != self.bank.actions[self.pending]:
            raise ValueError("Reply does not match the paid action")
        self.used.add(self.pending)
        self.pending = None
