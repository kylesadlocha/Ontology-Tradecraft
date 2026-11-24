import argparse
import csv
import json
import re
from pathlib import Path

from openai import OpenAI
from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF, RDFS

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "ArtifactOntology.ttl"
DEFINITIONS = ROOT / "data" / "definitions_enriched.csv"
MODEL = "gpt-6.1-terra"
BATCH_SIZE = 10
SHORTLIST_SIZE = 12

INSTRUCTIONS = """
Propose OWL subclass axioms for the supplied CCO Artifact Ontology classes.
For each subject, consider only its listed possible superclasses.
Use the definitions to decide whether EVERY instance of the subject
is necessarily an instance of the proposed superclass.
Shared words, similar purposes, and part-whole relationships are insufficient.
Return at most one superclass per subject. Omit subjects with no supported
superclass. Copy the subject and superclass IRIs exactly.
"""

RESULT_FORMAT = {
    "type": "json_schema",
    "name": "subclass_candidates",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "axioms": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "sub": {"type": "string"},
                        "super": {"type": "string"},
                    },
                    "required": ["sub", "super"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["axioms"],
        "additionalProperties": False,
    },
}


def words(text):
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="Preview the first N classes.")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")

    ontology = Graph()
    with SOURCE.open("rb") as file:
        ontology.parse(file=file, publicID=SOURCE.as_uri(), format="turtle")

    named_classes = {
        str(term)
        for term in ontology.subjects(RDF.type, OWL.Class)
        if isinstance(term, URIRef)
    }

    with DEFINITIONS.open(encoding="utf-8-sig", newline="") as file:
        classes = {
            row["IRI"]: {
                "iri": row["IRI"],
                "label": row["label"],
                "definition": row["normalized_definition"].strip(),
            }
            for row in csv.DictReader(file)
            if row["IRI"] in named_classes and row["normalized_definition"].strip()
        }

    if not classes:
        parser.error("No matching class IRIs with normalized definitions were found.")

    label_words = {iri: words(row["label"]) for iri, row in classes.items()}
    subjects = list(classes)[:args.limit]
    requests = []
    allowed = {}

    for sub in subjects:
        known_supers = {
            str(term)
            for term in ontology.transitive_objects(URIRef(sub), RDFS.subClassOf)
            if isinstance(term, URIRef)
        }
        known_supers.add(sub)
        definition_words = words(classes[sub]["definition"])
        scores = {
            sup: len(definition_words & tokens) / len(tokens)
            for sup, tokens in label_words.items()
            if tokens and sup not in known_supers
        }
        ranked = sorted(scores, key=lambda sup: (-scores[sup], sup))
        shortlist = [sup for sup in ranked if scores[sup] > 0][:SHORTLIST_SIZE]

        if shortlist:
            allowed[sub] = set(shortlist)
            requests.append({
                "subject": classes[sub],
                "possible_superclasses": [classes[sup] for sup in shortlist],
            })

    output_dir = ROOT / "generated"
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = "candidate_el_preview.ttl" if args.limit is not None else "candidate_el.ttl"
    output = output_dir / filename
    candidates = Graph()

    client = OpenAI(timeout=60.0)
    for start in range(0, len(requests), BATCH_SIZE):
        batch = requests[start:start + BATCH_SIZE]
        batch_subjects = {item["subject"]["iri"] for item in batch}
        response = client.responses.create(
            model=MODEL,
            instructions=INSTRUCTIONS,
            input=json.dumps(batch, ensure_ascii=False),
            reasoning={"effort": "none"},
            text={"format": RESULT_FORMAT},
            store=False,
        )
        if response.status != "completed" or not response.output_text:
            raise RuntimeError(f"OpenAI returned no usable output: {response.status}")

        proposed = json.loads(response.output_text)["axioms"]
        emitted = set()
        for axiom in proposed:
            sub, sup = axiom["sub"], axiom["super"]
            if sub in batch_subjects and sub not in emitted and sup in allowed[sub]:
                candidates.add((URIRef(sub), RDFS.subClassOf, URIRef(sup)))
                emitted.add(sub)

        print(
            f"Checked {start + len(batch)}/{len(requests)} shortlisted classes. "
            f"Candidates so far: {len(candidates)}",
            flush=True,
        )

    candidates.serialize(destination=str(output), format="turtle")
    print(f"Wrote {len(candidates)} candidate axioms to {output}")


if __name__ == "__main__":
    main()