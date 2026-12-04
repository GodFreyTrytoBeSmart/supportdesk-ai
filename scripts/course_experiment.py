"""Reproduce the coursework tables offline with the original and current code."""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]


def run_cases(project):
    result = subprocess.run(
        [sys.executable, "scripts/check_routes.py", "--uk"],
        cwd=project,
        stdout=subprocess.PIPE,
        text=True,
    )
    # The original CLI returns 1 when any prediction differs from the reference.
    report = json.loads(result.stdout)
    all_correct = report["correct_actions"] == report["correct_intents"] == report["cases"]
    if result.returncode != int(not all_correct):
        raise RuntimeError(f"Unexpected evaluation exit code: {result.returncode}")
    return report


def main():
    with TemporaryDirectory() as directory:
        original = Path(directory)
        with ZipFile(ROOT / "docs/experiments/193b04b.zip") as archive:
            archive.extractall(original)
        standard = run_cases(original)
        shutil.copyfile(ROOT / "data/diagnostic_cases_uk.json", original / "data/route_cases_uk.json")
        diagnostic = run_cases(original)
    reports = {
        "193b04b_standard": standard,
        "193b04b_diagnostic": diagnostic,
        "current_standard": run_cases(ROOT),
    }
    print(json.dumps(reports, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
