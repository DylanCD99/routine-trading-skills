#!/usr/bin/env python3
"""Copy local-patches/_free_fallbacks.py into every skill that uses it.

LOCAL PATCH (fork-only, see LOCAL-PATCHES.md). Skills are packaged one by one,
so each needs its own copy; this keeps the copies byte-identical.

    python3 local-patches/vendor_free_fallbacks.py          # write the copies
    python3 local-patches/vendor_free_fallbacks.py --check  # exit 1 on drift
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CANONICAL = REPO_ROOT / "local-patches" / "_free_fallbacks.py"

SKILLS = (
    # Yahoo company screener
    "dividend-growth-pullback-screener",
    "downtrend-duration-analyzer",
    "pair-trade-screener",
    "stockbee-20pct-study",
    "stockbee-exhaustion-hammer-screener",
    "stockbee-momentum-burst-screener",
    "value-dividend-screener",
    # Yahoo economic calendar
    "economic-calendar-fetcher",
    # Wikipedia S&P 500 constituents
    "parabolic-short-trade-planner",
    "vcp-screener",
)


def targets() -> list[Path]:
    return [REPO_ROOT / "skills" / s / "scripts" / "_free_fallbacks.py" for s in SKILLS]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Exit 1 if any copy drifts.")
    args = parser.parse_args()

    source = CANONICAL.read_text(encoding="utf-8")
    drift = False
    for path in targets():
        rel = path.relative_to(REPO_ROOT)
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current == source:
            print(f"OK: {rel}", file=sys.stderr)
        elif args.check:
            print(f"DRIFT: {rel} differs from {CANONICAL.relative_to(REPO_ROOT)}", file=sys.stderr)
            drift = True
        else:
            path.write_text(source, encoding="utf-8")
            print(f"Wrote {rel}", file=sys.stderr)
    return 1 if drift else 0


if __name__ == "__main__":
    sys.exit(main())
