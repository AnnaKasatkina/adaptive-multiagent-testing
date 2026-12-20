"""Build and apply an outcome-label-free catalog to JSON execution observations."""

import argparse
import json
from pathlib import Path

import numpy as np

from .observation import ERROR_NAMES, WINDOW_NAMES, columns, describe
from .typing_model import Codebook, fit

VERSION = 1


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    with path.open("w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, allow_nan=False, indent=2)


def vector(record, with_error):
    # Physical observations can be stored compactly after feature extraction.
    # The full temporal trace is also accepted at the public onboarding API.
    key = "residual" if with_error else "trace"
    if "times_ms" not in record:
        values = np.asarray(record.get(key), dtype=float)
        if values.shape != (len(columns(with_error)),) or not np.isfinite(values).all():
            raise ValueError(f"Expected a finite {key} feature vector")
        return values.tolist()
    if with_error and record.get("residual") is None:
        raise ValueError(
            "This catalog needs scalar or vector numerical residual observations"
        )
    result = describe(
        record["times_ms"],
        record["states"],
        record.get("edges", []),
        categorical=record.get("categorical", False),
        error=record.get("residual") if with_error else None,
    )
    return result["residual" if with_error else "trace"]


def serialize(book, with_error):
    return {
        "version": VERSION,
        "with_error": with_error,
        "center": book.center.tolist(),
        "width": book.width.tolist(),
        "centers": book.centers.tolist(),
        "emphasize_end": book.emphasize_end,
        "regimes": book.regimes.tolist() if book.regimes is not None else None,
        "count_error": book.count_error,
        "reference": {k: x.tolist() for k, x in book.reference.items()},
        "groups": {k: x.tolist() for k, x in book.groups.items()},
        "cuts": book.cuts,
        "rarity": {k: x.tolist() for k, x in book.rarity.items()},
        "typical_error": book.typical_error,
        "catalog": book.catalog(columns(with_error)),
    }


def deserialize(data):
    if data["version"] != VERSION:
        raise ValueError("Unknown catalog version")
    return Codebook(
        np.array(data["center"]),
        np.array(data["width"]),
        np.array(data["centers"]),
        data["count_error"],
        {k: np.array(v) for k, v in data["reference"].items()},
        {k: np.array(v) for k, v in data["groups"].items()},
        data["cuts"],
        {k: np.array(v) for k, v in data["rarity"].items()},
        data["typical_error"],
        data.get("emphasize_end", False),
        np.array(data["regimes"]) if data.get("regimes") is not None else None,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    train = sub.add_parser("fit")
    train.add_argument("reference", type=Path)
    train.add_argument("catalog", type=Path)
    train.add_argument("--with-error", action="store_true")
    train.add_argument(
        "--variant", choices=("initial", "tail", "stratified"), default="initial"
    )
    query = sub.add_parser("classify")
    query.add_argument("catalog", type=Path)
    query.add_argument("observations", type=Path)
    query.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "fit":
        records = load(args.reference)["records"]
        book = fit(
            [vector(r, args.with_error) for r in records],
            [r["family"] for r in records],
            [r["block"] for r in records],
            count_error=len(ERROR_NAMES) * len(WINDOW_NAMES) if args.with_error else 0,
            variant=args.variant,
        )
        save(args.catalog, serialize(book, args.with_error))
    else:
        model = load(args.catalog)
        book = deserialize(model)
        rows = []
        for record in load(args.observations)["records"]:
            family = record["family"]
            if family not in book.reference:
                raise ValueError(f"No reference runs for family {family!r}")
            labels, flags, _, scores, risk = book.classify(
                [vector(record, model["with_error"])], family
            )
            rows.append(
                {
                    "id": record["id"],
                    "category": int(labels[0]),
                    "unusual": bool(flags[0]),
                    "novelty": float(scores[0]),
                    "numeric_risk": float(risk[0]),
                }
            )
        save(
            args.output,
            {"version": VERSION, "assignments": rows, "catalog": model["catalog"]},
        )


if __name__ == "__main__":
    main()
