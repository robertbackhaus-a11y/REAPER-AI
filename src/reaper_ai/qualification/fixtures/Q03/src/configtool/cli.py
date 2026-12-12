"""Command-line entry point."""

from __future__ import annotations

import argparse

from .config import load_config
from .validation import describe_config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="configtool")
    commands = parser.add_subparsers(dest="command", required=True)
    show = commands.add_parser("show", help="show a configuration summary")
    show.add_argument("path")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "show":
        print(describe_config(load_config(args.path)))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
