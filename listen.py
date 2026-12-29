"""Compatibility entry point for the original checkout commands."""

import subprocess as subprocess

from earprint.audio import RATE as RATE
from earprint.audio import capture as capture
from earprint.audio import devices as devices
from earprint.cache import load_index as load_index
from earprint.cache import stamp as stamp
from earprint.cli.listen import main as main
from earprint.recognition import metadata as metadata
from earprint.recognition import recognize as recognize

if __name__ == "__main__":
    raise SystemExit(main())
