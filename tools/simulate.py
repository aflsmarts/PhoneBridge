"""Run PhoneBridge's end-to-end simulations and print (or save) the report.

Usage:
    python tools/simulate.py                 # print the report
    python tools/simulate.py --out report.md # also save it
Exit code is 1 if any scenario fails.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from phonebridge.simulator.scenarios import as_markdown, run_all


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path)
    parser.add_argument("scenarios", nargs="*", help="Run only these (function names)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    results = run_all(args.scenarios or None)
    report = as_markdown(results)
    sys.stdout.reconfigure(encoding="utf-8")
    print(report)
    if args.out:
        args.out.write_text(report, encoding="utf-8")
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
