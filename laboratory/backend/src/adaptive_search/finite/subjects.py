"""Physical execution adapters for finite-menu policies."""

from bisect import bisect_right
from copy import deepcopy
from random import Random
from time import process_time

from cp1.event_engine import execute_events
from cp1.event_models import EventConfiguration
from cp1.event_validator import validate_event_trace
from cp1.recording import digest

from .. import distance_vector
from ..distance_vector_adapter import DistanceVectorProblem
from ..local import LocalProblem, _run_core
from ..maxsum_adapter import MaxSumProblem
from . import monitor, observation
from .menu import Menu
from .pool_tail import salt


def response_bin(task, raw):
    """The compact, independently interpretable POOL response at 10 and 20 s."""
    rows = raw["states"] if task == "distance-vector" else raw["trace"]
    if task == "distance-vector":
        times = [row[0] for row in rows]
        left, right = (rows[bisect_right(times, t) - 1][1] for t in (10000, 20000))
        changed = sum(a != b for a, b in zip(left, right, strict=True))
    else:
        times = [row["time_ms"] for row in rows]
        first, second = (rows[bisect_right(times, t) - 1] for t in (10000, 20000))
        if task == "maxsum":
            left, right = first["channels"], second["channels"]
            changed = sum(a != b for a, b in zip(left, right, strict=True))
        else:
            initial = [n["initial"] for n in raw["configuration"]["nodes"]]
            span = max(initial) - min(initial)
            left = [first["z"][n] for n in first["z"]]
            right = [second["z"][n] for n in first["z"]]
            changed = sum(
                abs(a - b) > 0.01 * span for a, b in zip(left, right, strict=True)
            )
    return (
        "move0"
        if not changed
        else "move_le_half"
        if 2 * changed <= len(left)
        else "move_gt_half"
    )


class Subject:
    """Execute one configuration/action per call and validate its response.

    The caller owns the paid action budget. Validation cost is reported
    separately (Distance-vector validation includes a physical replay).
    """

    def __init__(self, task, family, block):
        self.menu = Menu(task, family, block)
        self.task, self.family, self.block = task, family, block

    def run(self, action):
        started = process_time()
        config, overrides = self.menu.materialize(action)
        cls = {
            "local": LocalProblem,
            "maxsum": MaxSumProblem,
            "distance-vector": DistanceVectorProblem,
        }[self.task]
        problem = cls(config)
        raw = problem.simulate(self.menu.seed, overrides=overrides)
        spent = process_time() - started
        if raw.get("status", "completed") != "completed":
            raise ValueError(
                f"Incomplete execution: {raw.get('error', raw.get('status'))}"
            )
        started = process_time()
        if not problem.validate(raw)["valid"]:
            raise ValueError("Native trace validation failed")
        decisions = {
            (d["kind"], d["entity"], d["ordinal"]): d["value"]
            for row in raw["trace"]
            for d in row["decisions"]
        }
        if any(decisions.get(key) != value for key, value in overrides.items()):
            raise ValueError("An intervention was not applied")
        if self.task == "distance-vector":
            label = raw["outcome"]["signature"]
            features = observation.route(
                raw["states"], config, raw["outcome"]["optimal"]
            )
            fingerprint = distance_vector.fingerprint(raw)
        else:
            checked = monitor.derive(self.task, raw)
            if monitor.discrepancies(checked, raw["outcome"]):
                raise ValueError("Independent numerical checker disagrees")
            label = checked["signature"]
            features = (
                observation.local(raw)
                if self.task == "local"
                else observation.maxsum(raw)
            )
            fingerprint = digest(raw["trace"])
        if action == "ROOT":
            self.menu.anchor(raw["trace"])
        return dict(
            task=self.task,
            family=self.family,
            block=self.block,
            action=action,
            status="ok",
            label=label,
            bin=response_bin(self.task, raw),
            raw_hash=fingerprint,
            seed=self.menu.seed,
            configuration=config,
            overrides=[[*k, v] for k, v in sorted(overrides.items())],
            events=raw.get("processed_events", raw.get("summary", {}).get("tick")),
            execution_cpu_s=spent,
            validation_cpu_s=process_time() - started,
            validation_replays=int(self.task == "distance-vector"),
            **features,
        )


TIMING = (
    (1000, 80),
    (1200, 360),
    (1700, 680),
    (2200, 900),
    (2800, 1500),
    (3300, 2200),
    (4300, 4100),
    (5200, 6300),
)
RAPS_ACTIONS = ("ROOT", *(f"timing-{i}" for i in range(1, len(TIMING))))


class RapsSubject:
    """Eight timing actions from the RAPS onboarding experiment."""

    def __init__(self, configuration, block):
        self.config = deepcopy(configuration)
        self.block = block
        if self.config["horizon_ms"] != 60000:
            raise ValueError("The observation windows require a 60 s horizon")
        self.config["algorithm"] = "raps"
        rng = Random(salt("I13-raps", block))
        for node in self.config["nodes"]:
            node["initial"] = rng.randrange(-3, 10)
        self.seed = salt("I13-raps-schedule", block)

    def run(self, action):
        config = deepcopy(self.config)
        interval, delay = TIMING[RAPS_ACTIONS.index(action)]
        config["defaults"].update(
            interval_ms=interval,
            interval_jitter_ms=50,
            delay_ms=delay,
            delay_jitter_ms=30,
        )
        start = process_time()
        raw = _run_core(
            execute_events(EventConfiguration.model_validate(config), self.seed)
        )
        spent = process_time() - start
        start = process_time()
        if not validate_event_trace(raw)["valid"]:
            raise ValueError("RAPS trace validation failed")
        checked = monitor.local_trajectory(
            config, ((r["time_ms"], r["z"]) for r in raw["trace"])
        )
        # Match the RAPS cold-start experiment's directed edge observation.
        nodes = [n["id"] for n in config["nodes"]]
        indices = {n: i for i, n in enumerate(nodes)}
        layers = {row["time_ms"]: [row["z"][n] for n in nodes] for row in raw["trace"]}
        edges = [[indices[e["source"]], indices[e["target"]]] for e in config["edges"]]
        features = observation.describe(list(layers), list(layers.values()), edges)
        return dict(
            task="raps",
            family="ring",
            block=self.block,
            action=action,
            status="ok",
            label=checked["signature"],
            bin="NA",
            raw_hash=digest(raw["trace"]),
            seed=self.seed,
            configuration=config,
            overrides=[],
            events=len(raw["trace"]) - 1,
            execution_cpu_s=spent,
            validation_cpu_s=process_time() - start,
            validation_replays=0,
            **features,
        )
