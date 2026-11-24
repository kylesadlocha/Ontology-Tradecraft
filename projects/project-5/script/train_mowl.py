import argparse
import json
import random
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

import mowl
import numpy as np
import torch
from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDFS
from torch.nn import functional as F

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
REPORTS = ROOT / "reports"

SEED = 42
BASE_EPOCHS = 2000
ALIGNMENT_EPOCHS = 600
ALIGNMENT_LR = 0.003
POSITIVE_TARGET = 0.85
COMPARISON_TARGET = 0.25
NATIVE_WEIGHT = 0.25
ANCHOR_WEIGHT = 0.10


def read_turtle(path):
    with path.open("rb") as file:
        return Graph().parse(file=file, publicID=path.as_uri(), format="turtle")


def named_pairs(graph):
    return sorted(
        (str(sub), str(sup))
        for sub, sup in graph.subject_objects(RDFS.subClassOf)
        if isinstance(sub, URIRef) and isinstance(sup, URIRef)
    )


def comparison_options(train, training_pairs, class_indices):
    # Only sample classes that occur in named training subclass axioms.
    known_classes = sorted({iri for pair in training_pairs for iri in pair})
    options = {}

    for sub in sorted({sub for sub, _ in training_pairs}):
        term = URIRef(sub)
        related = {str(value) for value in train.transitive_objects(term, RDFS.subClassOf)}
        related.update(
            str(value) for value in train.transitive_subjects(RDFS.subClassOf, term)
        )
        related.add(sub)

        options[sub] = [
            class_indices[iri] for iri in known_classes if iri not in related
        ]

    return options


def fine_tune(model, training_pairs, options, class_indices):
    module = model.module
    module.train()
    centers = module.class_embed.weight
    initial_centers = centers.detach().clone()

    examples = [(sub, sup) for sub, sup in training_pairs if options[sub]]
    if not examples:
        raise RuntimeError("No training pairs have eligible comparison classes.")

    positive = torch.tensor(
        [(class_indices[sub], class_indices[sup]) for sub, sup in examples],
        dtype=torch.long,
    )
    optimizer = torch.optim.Adam(module.parameters(), lr=ALIGNMENT_LR)
    rng = random.Random(SEED)

    for epoch in range(1, ALIGNMENT_EPOCHS + 1):
        comparison_ids = torch.tensor(
            [rng.choice(options[sub]) for sub, _ in examples],
            dtype=torch.long,
        )

        sub_centers = centers[positive[:, 0]]
        positive_cosine = F.cosine_similarity(sub_centers, centers[positive[:, 1]])
        comparison_cosine = F.cosine_similarity(sub_centers, centers[comparison_ids])

        positive_loss = F.relu(POSITIVE_TARGET - positive_cosine).square().mean()
        comparison_loss = F.relu(comparison_cosine - COMPARISON_TARGET).square().mean()
        native_loss = module.gci0_loss(positive).mean()
        anchor_loss = (centers - initial_centers).square().mean()

        loss = (
            positive_loss
            + comparison_loss
            + NATIVE_WEIGHT * native_loss
            + ANCHOR_WEIGHT * anchor_loss
        )

        optimizer.zero_grad()
        loss.backward()
        optimizer.step()

        if epoch == 1 or epoch % 100 == 0:
            print(
                f"Alignment epoch {epoch}/{ALIGNMENT_EPOCHS} | "
                f"training cosine {positive_cosine.mean().item():.4f} | "
                f"comparison cosine {comparison_cosine.mean().item():.4f}",
                flush=True,
            )


def evaluate(model, training_pairs, validation_pairs, options, class_indices):
    centers = model.module.class_embed.weight.detach()
    normalized = F.normalize(centers, dim=1).cpu().numpy()

    def score_pairs(pairs):
        scores = []
        missing = []

        for sub, sup in pairs:
            left, right = class_indices.get(sub), class_indices.get(sup)
            if left is None or right is None:
                missing.append([sub, sup])
                continue
            if not normalized[left].any() or not normalized[right].any():
                missing.append([sub, sup])
                continue

            cosine = float(np.clip(np.dot(normalized[left], normalized[right]), -1, 1))
            scores.append({"sub": sub, "super": sup, "cosine": cosine})

        return scores, missing

    training_scores, _ = score_pairs(training_pairs)
    scores, missing = score_pairs(validation_pairs)
    if not scores:
        raise RuntimeError("No validation pairs could be scored.")

    rng = random.Random(SEED)
    comparison_scores = [
        float(np.dot(normalized[class_indices[sub]], normalized[rng.choice(options[sub])]))
        for sub, _ in training_pairs
        if options[sub]
    ]

    overall_mean = mean(row["cosine"] for row in scores)
    threshold = None
    threshold_scan = []

    for step in range(60, 81):
        cutoff = step / 100
        retained = [row["cosine"] for row in scores if row["cosine"] >= cutoff]
        retained_mean = mean(retained) if retained else None
        threshold_scan.append({
            "threshold": cutoff,
            "retained_pairs": len(retained),
            "retained_mean_cos": retained_mean,
        })
        if threshold is None and retained_mean is not None and retained_mean >= 0.70:
            threshold = cutoff

    metrics = {
        "epochs": BASE_EPOCHS,
        "seed": SEED,
        "imports_used_for_training": False,
        "training_pairs": len(training_pairs),
        "training_mean_cos": mean(row["cosine"] for row in training_scores),
        "training_comparison_mean_cos": mean(comparison_scores) if comparison_scores else None,
        "held_out_pairs": len(validation_pairs),
        "scored_pairs": len(scores),
        "unscored_pairs": missing,
        "mean_cos": overall_mean,
        "meets_mean_cos_target": not missing and overall_mean >= 0.70,
        "threshold": threshold,
        "threshold_scan": threshold_scan,
        "validation_scores": scores,
    }
    vectors = {
        iri: centers[index].cpu().tolist() for iri, index in class_indices.items()
    }
    return metrics, vectors


def save_results(metrics, vectors, aligned):
    REPORTS.mkdir(parents=True, exist_ok=True)
    suffix = "_cosine_aligned" if aligned else ""
    metrics_path = REPORTS / f"mowl_metrics{suffix}.json"
    embeddings_path = REPORTS / f"mowl_class_embeddings{suffix}.json"

    metrics_path.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    embeddings_path.write_text(json.dumps(vectors) + "\n", encoding="utf-8")

    print(f"Training mean cosine: {metrics['training_mean_cos']:.4f}")
    print(f"Scored validation pairs: {metrics['scored_pairs']}/{metrics['held_out_pairs']}")
    print(f"Mean validation cosine: {metrics['mean_cos']:.4f}")
    print(f"Meets 0.70 target: {metrics['meets_mean_cos_target']}")
    print(f"Selected threshold: {metrics['threshold']}")
    print(f"Wrote {metrics_path.name} and {embeddings_path.name}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--cosine-align",
        action="store_true",
        help="Run experimental cosine fine-tuning and write separate reports.",
    )
    args = parser.parse_args()

    mowl.init_jvm("2g")
    from mowl.datasets import PathDataset
    from mowl.models import ELEmbeddings

    random.seed(SEED)
    np.random.seed(SEED)
    torch.manual_seed(SEED)

    train = read_turtle(SRC / "train.ttl")
    validation_pairs = named_pairs(read_turtle(SRC / "valid.ttl"))
    train.remove((None, OWL.imports, None))
    local_training_pairs = named_pairs(train)

    overlap = set(local_training_pairs) & set(validation_pairs)
    if overlap:
        raise RuntimeError(f"{len(overlap)} validation pairs also occur in training.")

    with TemporaryDirectory() as directory:
        training_file = Path(directory) / "training_module.ttl"
        train.serialize(destination=str(training_file), format="turtle")

        dataset = PathDataset(str(training_file))
        model = ELEmbeddings(dataset, embed_dim=50, device="cpu")
        model.train(epochs=BASE_EPOCHS)

        class_indices = {str(iri): index for iri, index in model.class_index_dict.items()}
        training_pairs = [
            (sub, sup) for sub, sup in local_training_pairs
            if sub in class_indices and sup in class_indices
        ]
        if not training_pairs:
            raise RuntimeError("No indexed training subclass pairs were found.")

        options = comparison_options(train, training_pairs, class_indices)
        stock_metrics, stock_vectors = evaluate(
            model, training_pairs, validation_pairs, options, class_indices
        )
        stock_metrics["model"] = "stock ELEmbeddings"

        if not args.cosine_align:
            save_results(stock_metrics, stock_vectors, aligned=False)
            return

        print(f"Stock training mean cosine: {stock_metrics['training_mean_cos']:.4f}")
        print(f"Stock validation mean cosine: {stock_metrics['mean_cos']:.4f}")
        print("Starting cosine-alignment experiment.", flush=True)

        fine_tune(model, training_pairs, options, class_indices)
        aligned_metrics, aligned_vectors = evaluate(
            model, training_pairs, validation_pairs, options, class_indices
        )
        aligned_metrics["model"] = "ELEmbeddings with cosine fine-tuning"
        aligned_metrics["stock_mean_cos"] = stock_metrics["mean_cos"]
        aligned_metrics["stock_training_mean_cos"] = stock_metrics["training_mean_cos"]
        aligned_metrics["alignment"] = {
            "epochs": ALIGNMENT_EPOCHS,
            "learning_rate": ALIGNMENT_LR,
            "positive_target": POSITIVE_TARGET,
            "comparison_target": COMPARISON_TARGET,
            "native_weight": NATIVE_WEIGHT,
            "anchor_weight": ANCHOR_WEIGHT,
        }
        save_results(aligned_metrics, aligned_vectors, aligned=True)


if __name__ == "__main__":
    main()