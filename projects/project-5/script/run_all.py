import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
PROJECT = SCRIPTS.parent
REPO = PROJECT.parents[1]
SRC = PROJECT / "src"
GENERATED = PROJECT / "generated"
REPORTS = PROJECT / "reports"

MOWL_PYTHON = REPO / ".venv-mowl" / "Scripts" / "python.exe"
ROBOT_JAR = Path(os.environ.get("ROBOT_JAR", r"C:\Windows\robot.jar"))

ACCEPTED = GENERATED / "accepted_el_provisional.ttl"
AUGMENTED = SRC / "module_augmented_provisional.ttl"


def run(label, *command, check=True):
    print(f"\n{label}", flush=True)
    return subprocess.run(
        [str(part) for part in command],
        cwd=PROJECT,
        check=check,
    ).returncode


def read_report(name):
    return json.loads((REPORTS / name).read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--reuse",
        action="store_true",
        help="Use the existing filter and training outputs to test the final stages.",
    )
    args = parser.parse_args()

    if not ROBOT_JAR.is_file():
        parser.error(f"ROBOT JAR missing: {ROBOT_JAR}")

    if not args.reuse:
        if not MOWL_PYTHON.is_file():
            parser.error(f"mOWL Python missing: {MOWL_PYTHON}")

        stages = [
            ("Extract definitions", sys.executable, "extract_definitions.py"),
            ("Normalize definitions", sys.executable, "preprocess_definitions_llm.py"),
            ("Generate candidates", sys.executable, "generate_candidates_llm.py"),
            ("Split axioms", sys.executable, "split_axioms.py"),
            ("Train mOWL", MOWL_PYTHON, "train_mowl.py"),
            ("Filter candidates", sys.executable, "filter_candidates_hybrid.py"),
        ]
        for label, python, script in stages:
            run(label, python, SCRIPTS / script)

    metrics = read_report("mowl_metrics.json")
    hybrid = read_report("hybrid_filter_provisional.json")
    if not ACCEPTED.is_file():
        parser.error(f"Accepted axioms file missing: {ACCEPTED}")

    robot = ("java", "-jar", ROBOT_JAR)
    reason_code = run(
        "Merge and reason with ELK",
        *robot,
        "merge",
        "--input", SRC / "ArtifactOntology.ttl",
        "--input", ACCEPTED,
        "reason",
        "--reasoner", "ELK",
        "--output", AUGMENTED,
        check=False,
    )

    profile_status = "Skipped because reasoning failed"
    if reason_code == 0:
        profile_report = REPORTS / "el_profile_provisional.txt"
        profile_code = run(
            "Check OWL 2 EL profile",
            *robot,
            "validate-profile",
            "--profile", "EL",
            "--input", AUGMENTED,
            "--output", profile_report,
            check=False,
        )
        profile_status = "Passed" if profile_code == 0 else (
            f"Did not pass (ROBOT exit code {profile_code})"
        )

    learned = metrics["threshold"]
    contribution = hybrid["llm_contribution_rate"]
    contribution_text = "n/a" if contribution is None else f"{contribution:.1%}"
    consistency = (
        "ELK reasoning completed successfully"
        if reason_code == 0
        else f"Unknown (ROBOT reasoning exited with code {reason_code})"
    )

    print("\nProject 5 summary")
    print(f"Mean validation cosine: {metrics['mean_cos']:.4f}")
    print(f"Learned threshold: {learned if learned is not None else 'None qualified'}")
    print(f"Cutoff used by filter: {hybrid['threshold']:.2f} (provisional)")
    print(f"Accepted axioms: {hybrid['accepted_count']}/{hybrid['candidate_count']}")
    print(f"LLM contribution rate: {contribution_text}")
    print(f"Consistency check: {consistency}")
    print(f"OWL 2 EL profile check: {profile_status}")

    if reason_code != 0:
        raise SystemExit(reason_code)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"Pipeline stage failed with exit code {error.returncode}.")