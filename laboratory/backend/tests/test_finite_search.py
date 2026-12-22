import json
import subprocess
import sys
from copy import deepcopy

import numpy as np
import pytest
from adaptive_search.finite import automatic_session, pool_tail
from adaptive_search.finite.__main__ import campaign
from adaptive_search.finite.menu import ACTIONS, DEMO_ACTIONS
from adaptive_search.finite.onboard import deserialize, serialize, vector
from adaptive_search.finite.subjects import RapsSubject, Subject


def reference_records():
    actions = ("ROOT", "A", "B", "C")
    records = []
    for block in range(4):
        for index, action in enumerate(actions):
            records.append(
                {
                    "family": "C",
                    "block": block,
                    "action": action,
                    "trace": [index + block / 10] * 35,
                    "label": None
                    if index == 0
                    else ("rare" if index == 1 else "common"),
                    "bin": "move0",
                }
            )
    return actions, records


def test_pool_fixed_and_label_free_selection_budget():
    actions, records = reference_records()
    ref = pool_tail.train(records, actions)
    first = pool_tail.search(
        ref, "C", 42, 3, lambda a: {"label": "common"}, feedback=False
    )
    second = pool_tail.search(
        ref, "C", 42, 3, lambda a: {"label": "rare"}, feedback=False
    )
    assert [r["action"] for r in first] == [r["action"] for r in second]
    assert first[0]["action"] == "ROOT"
    assert len({r["action"] for r in first}) == 3

    auto = automatic_session.train(records, actions)
    calls = []

    def run(action):
        calls.append(action)
        if len(calls) == 2:
            return {"status": "failed"}
        return {"trace": [actions.index(action)] * 35, "label": "hidden"}

    transcript = automatic_session.search(auto, "C", 42, 3, run)
    assert calls == [r["action"] for r in transcript]
    assert calls[0] == "ROOT" and len(set(calls)) == 3
    assert transcript[1]["status"] == "failed"
    assert "category" in transcript[2]


def test_onboarding_is_independent_of_outcome_labels():
    actions, records = reference_records()
    altered = deepcopy(records)
    for record in altered:
        record["label"] = "unrelated"
    left = automatic_session.train(records, actions)
    right = automatic_session.train(altered, actions)
    assert np.array_equal(left.codebook.centers, right.codebook.centers)
    assert np.array_equal(left.bank.types, right.bank.types)
    recovered = deserialize(json.loads(json.dumps(serialize(left.codebook, False))))
    assert np.array_equal(
        recovered.assign([record["trace"] for record in records]),
        left.bank.types.ravel(),
    )
    assert (
        len(
            vector(
                {
                    "times_ms": [0, 60_000],
                    "states": [[1, 2], [1.5, 1.5]],
                    "edges": [[0, 1]],
                },
                False,
            )
        )
        == 35
    )
    with pytest.raises(ValueError, match="finite trace"):
        vector({"trace": [1]}, False)


@pytest.mark.parametrize(
    "task,block",
    [("local", 5501000), ("maxsum", 5501000), ("distance-vector", 5641000)],
)
def test_physical_menu_and_reproducible_actions(task, block):
    subject = Subject(task, "C", block)
    assert len(ACTIONS) == len(set(ACTIONS)) == 169
    with pytest.raises(ValueError, match="ROOT"):
        subject.menu.materialize(DEMO_ACTIONS[1])
    root = subject.run("ROOT")
    assert root["status"] == "ok" and len(root["trace"]) == 35
    assert len(root["residual"]) == 55
    assert len(subject.menu.anchors) == 32
    # These representative changes exercise a timer, an edge and a compound.
    for action in (DEMO_ACTIONS[1], "GR:1", "GA:2+P:2:1"):
        row = subject.run(action)
        assert row["status"] == "ok" and row["events"] > 0
        assert row["raw_hash"] == subject.run(action)["raw_hash"]


def test_raps_timing_onboarding():
    configuration = {
        "algorithm": "raps",
        "horizon_ms": 60000,
        "max_gap_ms": 12000,
        "max_delay_ms": 8000,
        "defaults": {"interval_ms": 1000, "delay_ms": 200, "first_update_ms": 1000},
        "nodes": [{"id": f"a{i}", "initial": 0, "overrides": {}} for i in range(6)],
        "edges": [
            {"source": f"a{i}", "target": f"a{j}", "overrides": {}}
            for i in range(6)
            for j in ((i + 1) % 6, (i - 1) % 6)
        ],
    }
    subject = RapsSubject(configuration, 5701000)
    result = subject.run("ROOT")
    assert len(result["trace"]) == 35
    assert "label" in result
    assert result["raw_hash"] == subject.run("ROOT")["raw_hash"]


def test_campaign_never_provides_unpaid_target_results(monkeypatch):
    actions, records = reference_records()
    bank = {"version": 1, "algorithm": "local", "actions": actions, "records": records}
    calls = []

    class FakeSubject:
        def run(self, action):
            calls.append(action)
            return {
                "action": action,
                "family": "C",
                "block": 100,
                "status": "ok",
                "label": "known",
                "bin": "move0",
                "trace": [actions.index(action)] * 35,
            }

    monkeypatch.setattr(
        "adaptive_search.finite.__main__.make_subject", lambda *args: FakeSubject()
    )
    for method in ("random", "pool-tail", "pool-fixed", "automatic"):
        calls.clear()
        result = campaign(bank, "C", 100, 42, 3, method)
        assert calls == [r["action"] for r in result["rows"]]
        assert calls == [r["action"] for r in result["decisions"]]
        assert calls[0] == "ROOT" and len(set(calls)) == 3
    with pytest.raises(ValueError, match="outside"):
        campaign(bank, "C", 0, 42, 3, "automatic")


def test_live_search_smoke(tmp_path):
    """Exercise the real CLI, including bank generation and independent checks."""
    bank_path = tmp_path / "bank.json"
    command = [sys.executable, "-m", "adaptive_search.finite"]
    subprocess.run(
        [
            *command,
            "collect",
            "--algorithm",
            "maxsum",
            "--families",
            "C",
            "--start-block",
            "1000",
            "--blocks",
            "4",
            "--demo",
            "--output",
            str(bank_path),
        ],
        check=True,
    )
    bank = json.loads(bank_path.read_text(encoding="utf-8"))
    assert len(bank["records"]) == 32
    assert all(row["status"] == "ok" for row in bank["records"])
    assert tuple(bank["actions"]) == DEMO_ACTIONS

    fingerprints = {}
    for method in ("random", "pool-tail", "pool-fixed", "automatic"):
        output = tmp_path / f"{method}.json"
        subprocess.run(
            [
                *command,
                "search",
                "--bank",
                str(bank_path),
                "--family",
                "C",
                "--block",
                "2000",
                "--trials",
                "4",
                "--seed",
                "42",
                "--method",
                method,
                "--output",
                str(output),
            ],
            check=True,
        )
        result = json.loads(output.read_text(encoding="utf-8"))
        rows = result["rows"]
        actions = [row["action"] for row in rows]
        assert len(actions) == len(set(actions)) == result["budget"] == 4
        assert actions[0] == "ROOT" and set(actions) <= set(DEMO_ACTIONS)
        assert actions == [row["action"] for row in result["decisions"]]
        assert all(row["status"] == "ok" and row["events"] > 0 for row in rows)
        assert result["found"] == sorted({row["label"] for row in rows if row["label"]})
        for row in rows:
            expected = fingerprints.setdefault(row["action"], row["raw_hash"])
            assert row["raw_hash"] == expected
