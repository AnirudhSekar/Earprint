"""Compatibility entry point for the original checkout commands."""

from earprint.cli.catalog import batch as batch
from earprint.cli.catalog import benchmark as benchmark
from earprint.cli.catalog import main as main
from earprint.cli.catalog import spectrogram as spectrogram

if __name__ == "__main__":
    raise SystemExit(main())
