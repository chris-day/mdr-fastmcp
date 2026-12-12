"""Local maintenance commands; no administrative MCP capability is advertised."""

from __future__ import annotations

import argparse
import json

from .config import load_config
from .indexer import sync_directory


def main() -> int:
    parser = argparse.ArgumentParser(description="Maintain the local MDR index")
    parser.add_argument("--config", default=None)
    args = parser.parse_args()
    print(json.dumps(sync_directory(load_config(args.config)), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
