"""Full warm-cache recognition with an excluded set of FMA tracks."""

import json
import subprocess
import zipfile
from pathlib import Path

import numpy as np

from earprint.audio import decode


def main():
    catalog = Path("web/dist/catalog")
    cases = Path("reports/p12/cases.json")
    plan = json.loads(cases.read_text())
    manifest = json.loads((catalog / "manifest.json").read_text())
    assert manifest["tracks"]["sha256"] == plan["tracks"]
    tracks = json.loads((catalog / manifest["tracks"]["file"]).read_text())
    target = "web/node_modules/.cache/held.cjs"
    subprocess.run(
        [
            "web/node_modules/.bin/esbuild",
            "web/tests/transfer.ts",
            "--bundle",
            "--platform=node",
            f"--outfile={target}",
        ],
        check=True,
    )
    with (
        zipfile.ZipFile("data/fma_medium.zip") as archive,
        subprocess.Popen(["node", target, str(catalog), str(cases)], stdin=subprocess.PIPE) as proc,
    ):
        for i in plan["held"]:
            code = tracks[i][0]
            x = decode(archive.read(f"fma_medium/{code[:3]}/{code}.mp3"))
            start = np.random.default_rng(12000 + i).integers(max(1, len(x) - 39999))
            clip = x[start : start + 40000]
            proc.stdin.write(np.pad(clip, (0, 40000 - len(clip))).astype("<f").tobytes())
        proc.stdin.close()
        if proc.wait():
            raise SystemExit(proc.returncode)


if __name__ == "__main__":
    main()
