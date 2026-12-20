"""Collect a reference bank or execute a budgeted finite-menu search."""

import argparse
import json
from itertools import product
from pathlib import Path

from . import automatic_session, pool_tail
from .menu import ACTIONS, DEMO_ACTIONS
from .scenarios import FAMILIES
from .subjects import RAPS_ACTIONS, RapsSubject, Subject

VERSION = 1
METHODS = (
    "random",
    "pool-tail",
    "pool-fixed",
    "automatic",
    "automatic-residual",
    "automatic-fixed",
)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(
        json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )
    temp.replace(path)


def make_subject(task, family, block, configuration):
    if task == "raps":
        if family != "ring" or configuration is None:
            raise ValueError("RAPS needs ring family and --configuration")
        return RapsSubject(configuration, block)
    return Subject(task, family, block)


def observation_only(record, with_error=False):
    """Strip the independent monitor's fields before passing a reply to search."""
    if record.get("status", "ok") != "ok":
        return {"status": record["status"]}
    result = {k: record[k] for k in ("family", "block", "action", "trace")}
    if with_error:
        result["residual"] = record["residual"]
    return result


def collect(args):
    configuration = load(args.configuration) if args.configuration else None
    families = args.families or (
        ["ring"] if args.algorithm == "raps" else list(FAMILIES)
    )
    actions = (
        RAPS_ACTIONS
        if args.algorithm == "raps"
        else DEMO_ACTIONS
        if args.demo
        else ACTIONS
    )
    if args.blocks < 4 or args.start_block < 0 or len(set(families)) != len(families):
        raise ValueError(
            "Use at least four independent reference blocks and distinct families"
        )
    records = []
    for block, family in product(
        range(args.start_block, args.start_block + args.blocks), families
    ):
        subject = make_subject(args.algorithm, family, block, configuration)
        for action in actions:
            records.append(subject.run(action))
    bank = {
        "version": VERSION,
        "algorithm": args.algorithm,
        "actions": actions,
        "configuration": configuration,
        "records": records,
    }
    save(args.output, bank)
    print(
        json.dumps(
            {
                "reference_executions": len(records),
                "actions": len(actions),
                "bank": str(args.output),
            },
            ensure_ascii=False,
        )
    )


def campaign(bank, family, block, seed, budget, method, *, progress=None):
    if bank["version"] != VERSION:
        raise ValueError("Unknown reference bank version")
    if method not in METHODS:
        raise ValueError("Unknown finite-menu policy")
    actions = tuple(bank["actions"])
    if not actions or actions[0] != "ROOT" or len(set(actions)) != len(actions):
        raise ValueError("Invalid reference menu")
    if not 1 <= budget <= len(actions):
        raise ValueError("Budget exceeds available actions")
    reference = bank["records"]
    if any(r["block"] == block for r in reference):
        raise ValueError("Select a target block outside the reference bank")
    if not any(r["family"] == family for r in reference):
        raise ValueError("Target family absent from bank")
    subject = make_subject(bank["algorithm"], family, block, bank.get("configuration"))
    rows = []
    with_error = method in ("automatic-residual", "automatic-fixed")

    def run(action):
        try:
            result = subject.run(action)
        except (ValueError, ArithmeticError) as exc:
            result = {
                "action": action,
                "status": "failed",
                "error": str(exc),
                "family": family,
                "block": block,
            }
        rows.append(result)
        if progress is not None:
            progress(rows)
        if action == "ROOT" and result["status"] != "ok":
            raise ValueError("ROOT failed; no valid campaign catalogue")
        return result

    if method == "random":
        timeline = []
        for action in pool_tail.uniform_order(actions, seed)[:budget]:
            result = run(action)
            timeline.append({"action": action, "status": result["status"]})
    elif method in ("pool-tail", "pool-fixed"):
        model = pool_tail.train(reference, actions)
        timeline = pool_tail.search(
            model, family, seed, budget, run, feedback=method == "pool-tail"
        )
    else:
        model = automatic_session.train(
            [observation_only(r, with_error) for r in reference],
            actions,
            with_error=with_error,
        )
        timeline = automatic_session.search(
            model,
            family,
            seed,
            budget,
            lambda action: observation_only(run(action), with_error),
            feedback=method != "automatic-fixed",
        )
    return {
        "version": VERSION,
        "algorithm": bank["algorithm"],
        "family": family,
        "block": block,
        "seed": seed,
        "method": method,
        "budget": budget,
        "actions": actions,
        "rows": rows,
        "decisions": timeline,
        "found": sorted(
            {r["label"] for r in rows if r["status"] == "ok" and r["label"] is not None}
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser(
        "collect", help="Run the reference menu on distinct blocks"
    )
    prepare.add_argument(
        "--algorithm",
        choices=("local", "maxsum", "distance-vector", "raps"),
        required=True,
    )
    prepare.add_argument("--families", nargs="+", choices=(*FAMILIES, "ring"))
    prepare.add_argument("--start-block", type=int, default=1000)
    prepare.add_argument("--blocks", type=int, default=4)
    prepare.add_argument(
        "--demo", action="store_true", help="Use eight actions instead of 169"
    )
    prepare.add_argument("--configuration", type=Path, help="RAPS ring configuration")
    prepare.add_argument("--output", type=Path, required=True)
    execute = commands.add_parser(
        "search", help="Run on a new block, with one physical evaluation per choice"
    )
    execute.add_argument("--bank", type=Path, required=True)
    execute.add_argument("--family", choices=(*FAMILIES, "ring"), required=True)
    execute.add_argument("--block", type=int, required=True)
    execute.add_argument("--seed", type=int, default=42)
    execute.add_argument("--trials", type=int, default=4)
    execute.add_argument("--method", choices=METHODS, default="automatic")
    execute.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "collect":
        collect(args)
    else:
        bank = load(args.bank)

        def progress(rows):
            save(
                args.output, {"status": "partial", "method": args.method, "rows": rows}
            )

        result = campaign(
            bank,
            args.family,
            args.block,
            args.seed,
            args.trials,
            args.method,
            progress=progress,
        )
        save(args.output, result)
        print(
            json.dumps(
                {
                    "trials": len(result["rows"]),
                    "found": result["found"],
                    "failed": sum(r["status"] != "ok" for r in result["rows"]),
                },
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()
