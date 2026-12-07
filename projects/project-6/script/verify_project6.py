"""Run the Project 6 QC and HermiT checks without overwriting saved evidence."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
INPUTS = (
    "src/bfo-core.ttl",
    "src/prov-o.owl",
    "src/data/prov-bfo-refined-bridge.ttl",
    "src/data/prov-bfo-refinement-decisions.xlsx",
    # The reasoner script checks that these separate variants are untouched.
    "src/data/prov-bfo-mapping.ttl",
    "src/data/prov-bfo-alternatives-bridge.ttl",
    "src/quality/mapping-shapes.ttl",
    "src/quality/mapping-qc.rq",
    "script/check_mappings.py",
    "script/reason_refined.py",
)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--robot", type=Path, default=Path("C:/Windows/robot.jar"))
    args = parser.parse_args()
    robot = args.robot.resolve()
    if not robot.is_file():
        parser.error(f"ROBOT jar not found: {robot}. Pass --robot PATH.")
    with TemporaryDirectory(prefix="project6-verify-") as tmp:
        sandbox = Path(tmp)
        for name in INPUTS:
            target = sandbox / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, target)
        for name, extra in (
            ("check_mappings.py", []),
            ("reason_refined.py", ["--robot", str(robot)]),
        ):
            print(f"\nRunning {name}", flush=True)
            result = subprocess.run([sys.executable, "-X", "utf8", str(sandbox/"script"/name), *extra],
                                    cwd=sandbox, check=False)
            if result.returncode:
                return result.returncode
    print("\nProject 6 verification passed. Saved evidence was not changed.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

