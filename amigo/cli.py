"""`amigo` command-line entry point. Subcommands arrive in M2 and M3."""

import argparse

from amigo import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="amigo", description=__doc__)
    parser.add_argument("--version", action="version", version=f"amigo {__version__}")
    parser.parse_args(argv)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
