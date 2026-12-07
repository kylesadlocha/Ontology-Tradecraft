"""Export class IRIs and labels from the two Project 6 source ontologies."""

from pathlib import Path

from openpyxl import Workbook, load_workbook
from rdflib import Graph, Literal

ROOT = Path(__file__).resolve().parents[1]
QUERY = """
PREFIX owl:  <http://www.w3.org/2002/07/owl#>
PREFIX rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

SELECT DISTINCT ?iri ?label
WHERE {
    VALUES ?type { owl:Class rdfs:Class }
    ?iri rdf:type ?type .
    ?iri rdfs:label ?label .
    FILTER(isIRI(?iri) && STRSTARTS(STR(?iri), ?namespace))
}
ORDER BY ?iri ?label
"""

SOURCES = [
    ("bfo-core.ttl", "turtle", "http://purl.obolibrary.org/obo/BFO_", "bfo-class.xlsx"),
    ("prov-o.owl", "xml", "http://www.w3.org/ns/prov#", "prov-class.xlsx"),
]


def main():
    data = ROOT / "src" / "data"
    data.mkdir(exist_ok=True)
    for filename, fmt, namespace, output in SOURCES:
        graph = Graph().parse(ROOT / "src" / filename, format=fmt)
        result = graph.query(QUERY, initBindings={"namespace": Literal(namespace)})
        rows = sorted({(str(iri), str(label)) for iri, label in result})
        if not rows or any(not label.strip() for _, label in rows):
            raise ValueError(f"No valid class export for {filename}")
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Classes"
        sheet.append(["iri", "label"])
        for iri, label in rows:
            sheet.append([iri, label])
            sheet.cell(sheet.max_row, 2).data_type = "s"
        sheet.column_dimensions["A"].width = 58
        sheet.column_dimensions["B"].width = 39
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        target = data / output
        workbook.save(target)
        check = load_workbook(target, read_only=True)
        try:
            reread = list(check["Classes"].values)
            if reread != [("iri", "label"), *rows]:
                raise ValueError(f"Workbook verification failed: {target}")
        finally:
            check.close()
        print(f"{output}: {len(rows)} IRI-label rows, {len({iri for iri, _ in rows})} distinct classes")


if __name__ == "__main__":
    main()

