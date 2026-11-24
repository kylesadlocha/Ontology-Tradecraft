import csv
import json
from math import isfinite, sqrt
from pathlib import Path

from openai import OpenAI
from rdflib import Graph, URIRef
from rdflib.namespace import RDFS

ROOT = Path(__file__).resolve().parents[1]
MODEL = "gpt-6.1-terra"
CUTOFF = 0.60
BATCH_SIZE = 8

SCORE_FORMAT = {
    "type": "json_schema",
    "name": "subclass_plausibility",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "scores": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer"},
                        "plausibility": {"type": "number"},
                    },
                    "required": ["id", "plausibility"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["scores"],
        "additionalProperties": False,
    },
}

INSTRUCTIONS = """
Rate each proposed subclass axiom from 0 to 1 using the supplied class definitions.
Judge whether every instance of the subclass must be an instance of the
superclass. Score clear entailment near 1, cases with important unstated
assumptions in the middle, and implausible or reversed relationships near 0.
Shared purpose or a part-whole relationship alone does not imply subclasshood.
Return one score per input ID.
"""


def cosine(left, right):
    if not left or not right or len(left) != len(right):
        return None
    denominator = sqrt(sum(x * x for x in left)) * sqrt(sum(y * y for y in right))
    if denominator == 0 or not isfinite(denominator):
        return None
    score = sum(x * y for x, y in zip(left, right)) / denominator
    return max(-1.0, min(1.0, score))


def main():
    reports = ROOT / "reports"
    generated = ROOT / "generated"
    vectors = json.loads(
        (reports / "mowl_class_embeddings.json").read_text(encoding="utf-8")
    )

    with (ROOT / "data" / "definitions_enriched.csv").open(
        encoding="utf-8-sig", newline=""
    ) as file:
        definitions = {
            row["IRI"]: {
                "label": row["label"],
                "definition": row["normalized_definition"],
            }
            for row in csv.DictReader(file)
        }

    source = generated / "candidate_el.ttl"
    with source.open("rb") as file:
        candidates = Graph().parse(
            file=file, format="turtle", publicID=source.as_uri()
        )

    results = []
    pending = []

    for sub, sup in sorted(candidates.subject_objects(RDFS.subClassOf)):
        sub, sup = str(sub), str(sup)
        similarity = cosine(vectors.get(sub), vectors.get(sup))
        row = {
            "id": len(results) + 1,
            "sub": sub,
            "super": sup,
            "cosine": similarity,
            "llm_plausibility": None,
            "hybrid_score": None,
            "accepted": False,
        }
        results.append(row)

        if similarity is None:
            row["status"] = "missing_embedding"
        elif 0.7 * similarity + 0.3 < CUTOFF:
            row["status"] = "below_cutoff_even_with_perfect_llm_score"
        else:
            pending.append(row)

    if pending:
        client = OpenAI(timeout=60.0)

    for start in range(0, len(pending), BATCH_SIZE):
        batch = pending[start:start + BATCH_SIZE]
        payload = [
            {
                "id": row["id"],
                "subclass": definitions[row["sub"]],
                "superclass": definitions[row["super"]],
            }
            for row in batch
        ]
        response = client.responses.create(
            model=MODEL,
            instructions=INSTRUCTIONS,
            input=json.dumps(payload, ensure_ascii=False),
            reasoning={"effort": "none"},
            text={"format": SCORE_FORMAT},
            store=False,
        )
        if response.status != "completed" or not response.output_text:
            raise RuntimeError(f"OpenAI returned no usable scores: {response.status}")

        scores = json.loads(response.output_text)["scores"]
        by_id = {item["id"]: item["plausibility"] for item in scores}
        expected = {row["id"] for row in batch}
        if len(scores) != len(expected) or by_id.keys() != expected:
            raise ValueError("GPT returned missing, duplicate, or unexpected IDs.")
        if any(not 0 <= score <= 1 for score in by_id.values()):
            raise ValueError("GPT returned a plausibility score outside [0, 1].")

        for row in batch:
            plausibility = by_id[row["id"]]
            hybrid = 0.7 * row["cosine"] + 0.3 * plausibility
            row["llm_plausibility"] = plausibility
            row["hybrid_score"] = hybrid
            row["accepted"] = hybrid >= CUTOFF
            row["status"] = "scored"

        print(f"GPT scored {start + len(batch)}/{len(pending)} candidates.", flush=True)

    accepted_rows = [row for row in results if row["accepted"]]
    accepted = Graph()
    for row in accepted_rows:
        accepted.add((URIRef(row["sub"]), RDFS.subClassOf, URIRef(row["super"])))

    llm_promoted = sum(row["cosine"] < CUTOFF for row in accepted_rows)
    report = {
        "threshold_status": "provisional",
        "threshold": CUTOFF,
        "cosine_weight": 0.7,
        "llm_weight": 0.3,
        "llm_model": MODEL,
        "candidate_count": len(results),
        "llm_scored_count": len(pending),
        "accepted_count": len(accepted_rows),
        "llm_contribution_rate": (
            llm_promoted / len(accepted_rows) if accepted_rows else None
        ),
        "results": results,
    }

    accepted.serialize(
        destination=str(generated / "accepted_el_provisional.ttl"),
        format="turtle",
    )
    (reports / "hybrid_filter_provisional.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Provisionally accepted {len(accepted_rows)}/{len(results)} candidates.")
    print(f"Accepted with help from the LLM score: {llm_promoted}")


if __name__ == "__main__":
    main()