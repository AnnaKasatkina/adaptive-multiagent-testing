"""Public label-free search loop for an adapter that produces numeric observations."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256

import numpy as np

from .observation import ERROR_NAMES, WINDOW_NAMES
from .onboard import vector
from .search_automatic import Bank, Policy
from .typing_model import Codebook, fit


@dataclass
class SearchModel:
    codebook: Codebook
    bank: Bank
    with_error: bool
    variant: str


def train(reference, actions, *, with_error=False, variant="stratified"):
    """Each reference request provides the same ordered menu of valid action IDs."""
    actions = tuple(actions)
    if not actions or actions[0] != "ROOT" or len(set(actions)) != len(actions):
        raise ValueError(
            "Unique action IDs with ROOT in the first position are required"
        )
    conditions = defaultdict(dict)
    for sample in reference:
        samples = conditions[sample["family"], sample["block"]]
        action = sample["action"]
        if action in samples:
            raise ValueError("A reference condition contains a duplicate action")
        samples[action] = sample
    if any(set(samples) != set(actions) for samples in conditions.values()):
        raise ValueError("Each reference condition needs one observation per action")
    # The finite-menu benchmark used block-major order, including for the
    # deterministic centroid initialization. A one-family catalog is unchanged.
    table = sorted(conditions.items(), key=lambda item: (item[0][1], item[0][0]))
    families = np.array([key[0] for key, _ in table for _ in actions])
    blocks = np.array([key[1] for key, _ in table for _ in actions])
    matrix = np.array(
        [
            vector(samples[action], with_error)
            for _, samples in table
            for action in actions
        ]
    )
    k = len(ERROR_NAMES) * len(WINDOW_NAMES) if with_error else 0
    codebook = fit(matrix, families, blocks, count_error=k, variant=variant)
    assignments = np.zeros(len(matrix), dtype=int)
    flagged = np.zeros(len(matrix), dtype=bool)
    risks = np.zeros(len(matrix))
    for family in set(families):
        rows = families == family
        assignments[rows], flagged[rows], _, _, risks[rows] = codebook.classify(
            matrix[rows], family, exclude=blocks[rows]
        )
    shape = len(table), len(actions)
    bank = Bank(
        actions,
        families[:: len(actions)],
        assignments.reshape(shape),
        flagged.reshape(shape),
        codebook.encode(matrix).reshape((*shape, matrix.shape[-1])),
        risks.reshape(shape),
        codebook.typical_error,
    )
    return SearchModel(codebook, bank, with_error, variant)


def search(
    model: SearchModel,
    family: str,
    seed: int,
    budget: int,
    run: Callable[[str], dict],
    *,
    feedback=True,
):
    """Invoke run(action) once per paid choice and never request unselected outcomes."""
    if family not in model.codebook.reference or not 1 <= budget <= len(
        model.bank.actions
    ):
        raise ValueError("A fitted family and a feasible number of trials are required")
    order = sorted(
        range(len(model.bank.actions)),
        key=lambda i: sha256(repr(("campaign", seed, i)).encode()).digest()[:8],
    )
    policy = Policy(model.bank, family, order, feedback=feedback, variant=model.variant)
    transcript = []
    for remaining in range(budget, 0, -1):
        action = policy.choose(remaining)
        response = run(action)
        if response.get("status", "ok") != "ok":
            policy.reject(action)
            transcript.append({"action": action, "status": response["status"]})
            continue
        answer = [vector(response, model.with_error)]
        category, unusual, embedded, score, risk = model.codebook.classify(
            answer, family
        )
        policy.observe(action, category[0], unusual[0], embedded[0], risk[0])
        transcript.append(
            {
                "action": action,
                "category": int(category[0]),
                "unusual": bool(unusual[0]),
                "novelty": float(score[0]),
                "risk": float(risk[0]),
            }
        )
    return transcript
