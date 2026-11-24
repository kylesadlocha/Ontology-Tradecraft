import json
from collections import Counter, defaultdict
from pathlib import Path
from random import Random

from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF, RDFS

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
REPORTS = ROOT / "reports"

VALIDATION_FRACTION = 0.20
TRIALS = 80
SEED = 42

DECLARATION_TYPES = {
    OWL.Class,
    RDFS.Class,
    RDF.Property,
    OWL.ObjectProperty,
    OWL.DatatypeProperty,
    OWL.AnnotationProperty,
}


def load_turtle(path):
    with path.open("rb") as file:
        return Graph().parse(file=file, publicID=path.as_uri(), format="turtle")


def named_pairs(graph):
    return {
        (sub, sup)
        for sub, sup in graph.subject_objects(RDFS.subClassOf)
        if isinstance(sub, URIRef) and isinstance(sup, URIRef)
    }


def adjacency(pairs):
    parents = defaultdict(set)
    for sub, sup in pairs:
        parents[sub].add(sup)
    return parents


def ancestors(start, parents, omitted=None):
    seen = {start}
    stack = [start]

    while stack:
        current = stack.pop()
        for parent in parents.get(current, ()):
            if (current, parent) != omitted and parent not in seen:
                seen.add(parent)
                stack.append(parent)

    seen.remove(start)
    return seen


def named_closure(pairs):
    parents = adjacency(pairs)
    return {
        (sub, sup)
        for sub in parents
        for sup in ancestors(sub, parents)
    }


def endpoint_degree(pairs):
    return Counter(iri for pair in pairs for iri in pair)


def describe_split(training_pairs, held_out, closure):
    degree = endpoint_degree(training_pairs)
    return {
        "training_pairs": len(training_pairs),
        "validation_pairs": len(held_out),
        "training_closure": len(closure),
        "held_out_still_reachable_by_named_links": len(held_out & closure),
        "held_out_with_both_endpoints_in_named_training_links": sum(
            degree[sub] > 0 and degree[sup] > 0 for sub, sup in held_out
        ),
    }


def main():
    source = SRC / "ArtifactOntology.ttl"
    train = load_turtle(source)
    all_pairs = named_pairs(train)

    if len(all_pairs) < 2:
        raise RuntimeError("At least two named subclass pairs are required.")

    target = max(1, round(len(all_pairs) * VALIDATION_FRACTION))
    full_closure = named_closure(all_pairs)
    if not full_closure:
        raise RuntimeError("The source has no reachable named subclass pairs.")

    parents = adjacency(all_pairs)
    ancestor_count = Counter(sub for sub, _ in full_closure)
    descendant_count = Counter(sup for _, sup in full_closure)
    original_degree = endpoint_degree(all_pairs)

    # Conservative eligibility checks. Holding back a directly asserted edge
    # can leave the same relationship available via an equivalent definition
    # or a second path through the named subclass hierarchy.
    equivalence_terms = {
        term
        for left, right in train.subject_objects(OWL.equivalentClass)
        for term in (left, right)
        if isinstance(term, URIRef)
    }
    eligible = [
        (sub, sup)
        for sub, sup in sorted(all_pairs)
        if sub != sup
        and sub not in equivalence_terms
        and sup not in ancestors(sub, parents, omitted=(sub, sup))
    ]

    if len(eligible) < target:
        raise RuntimeError(
            f"Only {len(eligible)} eligible pairs for {target} validation slots. "
            "The existing split files were not changed."
        )

    # Approximate the impact of removing each edge. Edges deep in a branch
    # can disconnect many descendant-to-ancestor relationships.
    impact = {
        (sub, sup): (1 + descendant_count[sub]) * (1 + ancestor_count[sup])
        for sub, sup in eligible
    }

    rng = Random(SEED)
    best = None

    for trial in range(TRIALS):
        # Try a range of priorities. Score every completed split using the
        # actual closure and coverage rather than this approximate ordering.
        noise_scale = (0, 1, 3, 10, 30)[trial % 5]
        orphan_penalty = (0, 2, 8, 24)[(trial // 5) % 4]

        def removal_priority(pair):
            sub, sup = pair
            orphan_risk = int(original_degree[sub] == 1) + int(original_degree[sup] == 1)
            return impact[pair] + orphan_penalty * orphan_risk + rng.random() * noise_scale

        ranked = sorted(eligible, key=removal_priority)
        remaining_degree = original_degree.copy()
        held_out = set()

        for sub, sup in ranked:
            if remaining_degree[sub] <= 1 or remaining_degree[sup] <= 1:
                continue

            held_out.add((sub, sup))
            remaining_degree[sub] -= 1
            remaining_degree[sup] -= 1

            if len(held_out) == target:
                break

        if len(held_out) != target:
            continue
        training_pairs = all_pairs - held_out
        closure = named_closure(training_pairs)

        if held_out & closure:
            continue

        stats = describe_split(training_pairs, held_out, closure)
        score = (
            stats["training_closure"],
            stats["held_out_with_both_endpoints_in_named_training_links"],
        )
        if best is None or score > best[0]:
            best = (score, held_out, stats)

    if best is None:
        raise RuntimeError(
            "No split passed the named-hierarchy leakage check. "
            "The existing split files were not changed."
        )

    _, held_out, stats = best
    stats["closure_retention"] = stats["training_closure"] / len(full_closure)

    # Report the previous split for comparison if it exists and still
    # partitions the same source. It is optional and never affects selection.
    train_path = SRC / "train.ttl"
    valid_path = SRC / "valid.ttl"
    previous = None

    if train_path.is_file() and valid_path.is_file():
        old_train = named_pairs(load_turtle(train_path))
        old_valid = named_pairs(load_turtle(valid_path))
        if not (old_train & old_valid) and (old_train | old_valid) == all_pairs:
            old_closure = named_closure(old_train)
            previous = describe_split(old_train, old_valid, old_closure)
            previous["closure_retention"] = len(old_closure) / len(full_closure)

    valid = Graph()
    for prefix, namespace in train.namespaces():
        valid.bind(prefix, namespace)

    for entity, entity_type in train.subject_objects(RDF.type):
        if isinstance(entity, URIRef) and entity_type in DECLARATION_TYPES:
            valid.add((entity, RDF.type, entity_type))

    for sub, sup in sorted(held_out):
        axiom = (sub, RDFS.subClassOf, sup)
        train.remove(axiom)
        valid.add(axiom)
        valid.add((sub, RDF.type, OWL.Class))
        valid.add((sup, RDF.type, OWL.Class))

    train.serialize(destination=str(train_path), format="turtle")
    valid.serialize(destination=str(valid_path), format="turtle")

    report = {
        "seed": SEED,
        "trials": TRIALS,
        "original_named_subclass_pairs": len(all_pairs),
        "eligible_validation_pairs": len(eligible),
        "original_named_closure": len(full_closure),
        "previous_split": previous,
        "selected_split": stats,
    }

    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "split_metrics.json").write_text(
        json.dumps(report, indent=2) + "\n",
        encoding="utf-8",
    )

    print(f"Original named subclass pairs: {len(all_pairs)}")
    print(f"Eligible validation pairs: {len(eligible)}")
    print(f"Training / validation: {stats['training_pairs']} / {stats['validation_pairs']}")
    if previous is not None:
        print(f"Previous closure retention: {previous['closure_retention']:.1%}")
    print(f"Selected closure retention: {stats['closure_retention']:.1%}")
    print(
        "Validation pairs with both endpoints in named training links: "
        f"{stats['held_out_with_both_endpoints_in_named_training_links']}/{target}"
    )
    print(
        "Validation pairs reachable through named training links: "
        f"{stats['held_out_still_reachable_by_named_links']}"
    )
    print("Wrote src/train.ttl, src/valid.ttl, and reports/split_metrics.json")


if __name__ == "__main__":
    main()