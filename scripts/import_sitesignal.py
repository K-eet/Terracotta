import argparse
from pathlib import Path
from sqlite3 import Error as SQLiteError

from terracotta.sitesignal import import_handoff


def ledger_path(value: str) -> Path:
    if not value:
        raise argparse.ArgumentTypeError("ledger path must not be empty")
    return Path(value)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Track SiteSignal accounts and unsent outreach in a local SQLite ledger"
    )
    parser.add_argument("export", type=Path, help="SiteSignal handoff JSON file")
    parser.add_argument(
        "--db",
        type=ledger_path,
        default=Path(".data/sitesignal.sqlite3"),
        help="local intake ledger (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    try:
        added = import_handoff(args.export, args.db)
    except (ValueError, OSError, SQLiteError) as error:
        parser.exit(1, f"Import failed: {error}\n")
    print(f"Imported {added} new account(s) and {added} unsent draft(s) into {args.db}")


if __name__ == "__main__":
    main()
