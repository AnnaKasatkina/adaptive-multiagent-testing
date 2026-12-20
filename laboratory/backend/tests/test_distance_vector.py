import copy
import json

import pytest
from adaptive_search import distance_vector as dv
from adaptive_search.distance_vector_adapter import DistanceVectorProblem
from adaptive_search.distance_vector_monitor import assess, oracle
from adaptive_search.search import Plan, run_session, verify_witnesses


def test_manual_path_and_fifo():
    config = {
        "nodes": 4,
        "edges": [[0, 1, 2], [1, 2, 5], [2, 3, 1], [0, 3, 15]],
        "first_update_ms": [0] * 4,
        "interval_ms": [200, 500],
        "delay_ms": [20, 900],
        "horizon_ms": 10000,
    }
    adapter = DistanceVectorProblem(config)
    result = adapter.simulate(17)
    assert oracle(config) == (0, 2, 7, 8)
    assert result["outcome"]["stable"]
    assert adapter.validate(json.loads(json.dumps(result)))["valid"]
    assert any(row["event"]["kind"] == "delivery" for row in result["trace"])
    altered = copy.deepcopy(result)
    altered["trace"][2]["distances"][0] = 7
    with pytest.raises(ValueError, match="replay mismatch"):
        adapter.validate(altered)


def test_warm_start_loop_can_recover_and_closed_prefix():
    config = dv.profile()
    adapter = DistanceVectorProblem(config)
    parent = adapter.simulate(5)
    child = adapter.simulate(16, parent=parent, cut=20)
    assert child["trace"][:21] == parent["trace"][:21]
    long = dv.simulate({**config, "horizon_ms": 480000}, 5, capture=False)
    assert tuple(row for row in long["states"] if row[0] <= 60000) == tuple(
        parent["states"]
    )
    assert assess(long)["transient_loop"] and assess(long)["stable"]


def test_independent_search_contract():
    problem = DistanceVectorProblem(dv.profile())
    session = run_session(problem, seed=3, method="independent", plan=Plan(2, 1))
    assert len(session.rows) == 2
    assert all(row["events"] > 0 for row in session.rows)
    assert session.witnesses and len(verify_witnesses(problem, session)) == len(
        session.witnesses
    )
