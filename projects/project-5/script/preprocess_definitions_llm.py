import argparse
import csv
import json
import os
import time
from pathlib import Path

from openai import APIConnectionError, APIStatusError, OpenAI

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data" / "definitions.csv"
OUTPUT = ROOT / "data" / "definitions_enriched.csv"
COLUMNS = ["IRI", "label", "definition", "normalized_definition"]
BATCH_SIZE = 10

INSTRUCTIONS = """
Normalize the supplied CCO Artifact Ontology class definitions.
Use a concise singular noun phrase, following the pattern
"A [broader class] that [distinguishing characteristic]" where appropriate.
Preserve the original meaning, including qualifiers, alternatives, and
conditions. Keep established CCO terminology. Expand abbreviations only
when their meaning is clear. Preserve ambiguous wording when resolving it
would require guessing. Add no new facts.

Return one result per input row. Copy each IRI exactly and provide a
nonempty normalized_definition.
"""

RESULT_FORMAT = {
    "type": "json_schema",
    "name": "normalized_definitions",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "definitions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "IRI": {"type": "string"},
                        "normalized_definition": {"type": "string"},
                    },
                    "required": ["IRI", "normalized_definition"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["definitions"],
        "additionalProperties": False,
    },
}


def normalize_batch(client, model, batch):
    response = client.responses.create(
        model=model,
        instructions=INSTRUCTIONS,
        input=json.dumps(batch, ensure_ascii=False),
        reasoning={"effort": "none"},
        text={"format": RESULT_FORMAT},
        store=False,
    )
    if response.status != "completed" or not response.output_text:
        raise ValueError(f"OpenAI returned no usable output (status: {response.status}).")

    results = json.loads(response.output_text)["definitions"]
    expected = {row["IRI"] for row in batch}
    normalized = {}

    for item in results:
        iri = item["IRI"]
        definition = item["normalized_definition"].strip()
        if iri not in expected or iri in normalized:
            raise ValueError(f"OpenAI returned an unknown or repeated IRI: {iri}")
        if not definition:
            raise ValueError(f"OpenAI returned an empty definition for {iri}.")
        normalized[iri] = definition

    if normalized.keys() != expected:
        raise ValueError("OpenAI omitted one or more input IRIs.")

    return normalized


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="Process only the first N rows.")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")

    with SOURCE.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))[:args.limit]

    output = OUTPUT
    if args.limit is not None:
        output = OUTPUT.with_name("definitions_enriched_preview.csv")

    completed = set()
    if output.exists():
        with output.open(encoding="utf-8", newline="") as file:
            completed = {row["IRI"] for row in csv.DictReader(file)}

    pending = [row for row in rows if row["IRI"] not in completed]
    if not pending:
        print(f"No pending definitions for {output.name}.")
        return

    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        parser.exit(1, "Set OPENAI_API_KEY in your terminal first.\n")

    model = os.environ.get("OPENAI_MODEL", "gpt-6.1-terra")
    client = OpenAI(api_key=api_key, max_retries=0, timeout=60.0)
    print(f"Using OpenAI model {model} for {len(pending)} pending definitions.", flush=True)

    write_header = not output.exists() or output.stat().st_size == 0
    with output.open("a", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=COLUMNS)
        if write_header:
            writer.writeheader()

        for start in range(0, len(pending), BATCH_SIZE):
            batch = pending[start:start + BATCH_SIZE]

            for delay in (5, 10, 20, 40, None):
                try:
                    normalized = normalize_batch(client, model, batch)
                    break
                except (APIConnectionError, APIStatusError) as error:
                    if delay is None:
                        raise
                    status = getattr(error, "status_code", None)
                    if status is not None and status not in (429, 500, 502, 503, 504):
                        raise
                    if status == 429 and getattr(error, "code", None) == "insufficient_quota":
                        raise
                    wait = max(delay, 60) if status == 429 else delay
                    problem = f"HTTP {status}" if status else "a connection error"
                    print(f"OpenAI returned {problem}. Retrying in {wait} seconds.", flush=True)
                    time.sleep(wait)

            for row in batch:
                writer.writerow({
                    **row,
                    "normalized_definition": normalized[row["IRI"]],
                })

            file.flush()
            print(f"Saved {start + len(batch)}/{len(pending)} pending definitions.", flush=True)

    print(f"Output: {output}")


if __name__ == "__main__":
    main()