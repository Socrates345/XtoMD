"""Counts for a saved run: what each chunk produced, without reading any of it.

Numbers only, so the output is safe to paste (the counting itself is xmd/summary/stats.py).
Kept but optional: not on the daily path (see extras/README.md).

    python extras\\run_stats.py                      # the newest run in digests/.runs
    python extras\\run_stats.py --run qwen-qwen3.5-9b__c0.30__20260920-134443
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run from a checkout, installed or not

from xmd.summary.stats import report  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Print counts for a saved run.")
    ap.add_argument("--run", default="", help="run label (default: the newest in DIGESTS/.runs)")
    ap.add_argument("--digests-dir", default="digests")
    ap.add_argument("--show-unsupported", action="store_true",
                    help="also list the items with a figure no cited post contains: prints post-derived text, for your eyes only")
    args = ap.parse_args(argv)

    runs = Path(args.digests_dir) / ".runs"
    if args.run:
        run = runs / args.run
    else:
        found = sorted((p for p in runs.glob("*") if (p / "run.json").exists()), key=lambda p: p.stat().st_mtime)
        if not found:
            print(f"no runs in {runs}")
            return 1
        run = found[-1]
    report(run, show_unsupported=args.show_unsupported)
    return 0



if __name__ == "__main__":
    sys.exit(main())
