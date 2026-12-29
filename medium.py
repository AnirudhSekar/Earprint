"""Compatibility entry point for the original checkout commands."""

from earprint.audio import RATE as RATE
from earprint.audio import decode as decode
from earprint.benchmarking.catalog import STAGES as STAGES
from earprint.benchmarking.catalog import THRESHOLDS as THRESHOLDS
from earprint.benchmarking.catalog import benchmark as benchmark
from earprint.benchmarking.catalog import holdout as holdout
from earprint.benchmarking.catalog import query_audio as query_audio
from earprint.benchmarking.catalog import write_report as write_report
from earprint.cli.medium import main as main
from earprint.fingerprinting import HOP as HOP
from earprint.fingerprinting import TAPER as TAPER
from earprint.fingerprinting import landmarks as landmarks
from earprint.indexing import ingest as ingest
from earprint.indexing import members as members
from earprint.indexing import prepare as prepare
from earprint.matching import Search as Search
from earprint.matching import aligned_match as aligned_match
from earprint.profiling import profile as profile

if __name__ == "__main__":
    raise SystemExit(main())
