#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rebuild and byte-compare a combined artifact + timed Dark Energy EXE."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from build_combined import CombinedError, HERE, load_inputs, verify_candidate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Confirmed original H5_Game.exe")
    parser.add_argument("--candidate", type=Path, required=True, help="Combined EXE to verify")
    parser.add_argument("--target", type=Path, default=HERE / "target.json")
    args = parser.parse_args(argv)
    try:
        report = verify_candidate(args.source, args.candidate, load_inputs(args.target))
    except (OSError, ValueError, CombinedError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("\nStatic verification passed. Combined Windows/Pioneer gameplay remains UNVALIDATED; NOT READY.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
