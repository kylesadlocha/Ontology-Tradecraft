import csv
from pathlib import Path

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import OWL, RDF, RDFS, SKOS

root = Path(__file__).resolve().parents[1]
source = root / "src" / "ArtifactOntology.ttl"
output = root / "data" / "definitions.csv"

with source.open("rb") as ontology_file:
    graph = Graph().parse(
        file=ontology_file,
        publicID=source.as_uri(),
        format="turtle",
    )

output.parent.mkdir(parents=True, exist_ok=True)


def english_text(term, predicate):
    values = sorted(
        (
            value for value in graph.objects(term, predicate)
            if isinstance(value, Literal) and value.language in ("en", None)
        ),
        key=lambda value: (value.language != "en", str(value)),
    )
    return str(values[0]).strip() if values else ""


count = 0
with output.open("w", encoding="utf-8", newline="") as file:
    writer = csv.writer(file)
    writer.writerow(["IRI", "label", "definition"])

    for term in sorted(set(graph.subjects(RDF.type, OWL.Class)), key=str):
        if not isinstance(term, URIRef):
            continue
        definition = english_text(term, SKOS.definition)
        if definition:
            writer.writerow([str(term), english_text(term, RDFS.label), definition])
            count += 1

print(f"Extracted {count} class definitions to {output}")