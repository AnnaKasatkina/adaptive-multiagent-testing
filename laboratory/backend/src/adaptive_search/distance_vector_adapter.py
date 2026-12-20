"""Distance-vector subject for the shared laboratory search contract."""

from cp1.recording import digest

from . import distance_vector as engine
from .distance_vector_monitor import assess


class DistanceVectorProblem:
    def __init__(self, config):
        self.config = config

    def simulate(self, seed, *, overrides=None, parent=None, cut=None):
        result = engine.simulate(
            self.config, seed, overrides=overrides, parent=parent, cut=cut
        )
        result["outcome"] = assess(result)
        return result

    def replay(self, run):
        overrides = {
            (kind, entity, ordinal): value
            for kind, entity, ordinal, value in run["overrides"]
        }
        return self.simulate(run["seed"], overrides=overrides, parent=run)

    def validate(self, run):
        replay = self.replay(run)
        pending = {}
        watermark = {}
        sent = delivered = 0
        for row in run["trace"]:
            event = row["event"]
            for sender, receiver, value, at, delay, due in row["sent"]:
                edge = sender, receiver
                if at != row["time_ms"] or due != max(
                    at + delay, watermark.get(edge, 0)
                ):
                    raise ValueError("Distance-vector FIFO mismatch")
                watermark[edge] = due
                pending.setdefault(edge, []).append((due, value))
                sent += 1
            if event["kind"] == "delivery":
                edge = event["sender"], event["agent"]
                if pending[edge].pop(0) != (row["time_ms"], event["estimate"]):
                    raise ValueError("Distance-vector delivery mismatch")
                delivered += 1
        return {
            "valid": (
                digest(replay) == digest(run)
                and sent == run["sent"]
                and delivered == run["delivered"]
            ),
            "sent": sent,
            "delivered": delivered,
            "pending": sent - delivered,
        }

    def pool(self, run):
        candidates = []
        for row in run["trace"]:
            for decision in row["decisions"]:
                if (
                    decision["kind"] != "delay"
                    or row["time_ms"] + decision["hi"] > self.config["horizon_ms"]
                ):
                    continue
                key = (decision["kind"], decision["entity"], decision["ordinal"])
                for bound in ("lo", "hi"):
                    candidate = decision[bound]
                    if candidate != decision["value"]:
                        candidates.append(
                            {
                                "key": key,
                                "value": candidate,
                                "feature": f"{decision['entity']}:{bound}",
                                "baseline_score": abs(candidate - decision["value"]),
                                "feedback_score": abs(candidate - decision["value"]),
                            }
                        )
        return candidates
