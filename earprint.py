"""Compatibility entry point for the original checkout commands."""

from pathlib import Path

# When imported from the checkout this file shadows the installed package.
__path__ = [str(Path(__file__).resolve().parent / "src" / "earprint")]

from earprint.audio import RATE as RATE
from earprint.audio import read_audio as read_audio
from earprint.cli.local import main as main
from earprint.legacy import HOP as HOP
from earprint.legacy import WINDOW as WINDOW
from earprint.legacy import fingerprints as fingerprints
from earprint.legacy import identify as identify
from earprint.legacy import index as index
from earprint.legacy import initialize as initialize
from earprint.legacy import match_samples as match_samples
from earprint.legacy import prepare as prepare
from earprint.legacy import save as save
from earprint.legacy import signature as signature

if __name__ == "__main__":
    raise SystemExit(main())
