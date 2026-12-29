"""Compatibility entry point for the original checkout commands."""

from earprint.benchmarking.room import conditions as conditions
from earprint.benchmarking.room import evaluate as evaluate
from earprint.cli.room import main as main

if __name__ == "__main__":
    raise SystemExit(main())
