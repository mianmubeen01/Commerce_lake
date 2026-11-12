"""Command line:  python -m commercelake.generator [options]

Writes one CSV per table plus _manifest.json into the output folder.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from datetime import date
from pathlib import Path

from commercelake.generator.bad_rows import add_bad_rows
from commercelake.generator.core import Dataset, GeneratorConfig, generate


def write_dataset(ds: Dataset, manifest: list[dict], config: GeneratorConfig, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for table, rows in ds.tables.items():
        # Use the column order of the first GOOD row (bad rows have the same keys).
        columns = list(rows[0].keys())
        # newline="" is required by the csv module to avoid blank lines on Windows.
        with open(out / f"{table}.csv", "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

    summary = {
        "config": {k: str(v) for k, v in vars(config).items()},
        "row_counts": {t: len(r) for t, r in ds.tables.items()},
        "bad_row_counts": dict(Counter(f"{m['table']}.{m['issue']}" for m in manifest)),
        "bad_rows": manifest,
    }
    (out / "_manifest.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    defaults = GeneratorConfig()
    p = argparse.ArgumentParser(description="Generate synthetic e-commerce CSV data.")
    p.add_argument("--out", type=Path, default=Path("data/source/csv"))
    p.add_argument("--seed", type=int, default=defaults.seed)
    p.add_argument("--customers", type=int, default=defaults.n_customers)
    p.add_argument("--products", type=int, default=defaults.n_products)
    p.add_argument("--orders", type=int, default=defaults.n_orders)
    p.add_argument("--end-date", type=date.fromisoformat, default=defaults.end_date)
    p.add_argument("--bad-rate", type=float, default=defaults.bad_row_rate,
                   help="extra bad rows as a share of each table (0 = clean data)")
    args = p.parse_args(argv)

    config = GeneratorConfig(
        seed=args.seed, n_customers=args.customers, n_products=args.products,
        n_orders=args.orders, end_date=args.end_date, bad_row_rate=args.bad_rate,
    )
    ds = generate(config)
    manifest = add_bad_rows(ds, config) if config.bad_row_rate > 0 else []
    write_dataset(ds, manifest, config, args.out)

    print(f"Wrote {args.out}/")
    for table, rows in ds.tables.items():
        print(f"  {table:<12} {len(rows):>6} rows")
    print(f"  bad rows added: {len(manifest)} (see _manifest.json)")


if __name__ == "__main__":
    main()
