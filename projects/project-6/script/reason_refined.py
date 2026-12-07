"""Step 8: validate the refined bridge, with and without each guard."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from rdflib import BNode, Graph, Namespace
from rdflib.collection import Collection
from rdflib.namespace import OWL, RDF, RDFS

ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/"src"
DATA=SRC/"data"
P=Namespace("http://www.w3.org/ns/prov#")
B=Namespace("http://purl.obolibrary.org/obo/")
TEST=Namespace("https://example.org/ontology-tradecraft/project6/refined-witness#")
LOG=DATA/"prov-bfo-refined-reasoner.txt"

def main():
    ap=ArgumentParser(description=__doc__)
    ap.add_argument("--robot",type=Path,default=Path("C:/Windows/robot.jar"))
    args=ap.parse_args()
    robot=["java","-jar",str(args.robot.resolve(strict=True))]
    version=subprocess.run(robot+["--version"],check=True,capture_output=True,
                           text=True,encoding="utf-8",errors="replace").stdout.strip()
    bfo,prov,bridge=SRC/"bfo-core.ttl",SRC/"prov-o.owl",DATA/"prov-bfo-refined-bridge.ttl"
    paths=(bfo,prov,bridge)
    untouched=paths+(DATA/"prov-bfo-mapping.ttl",DATA/"prov-bfo-alternatives-bridge.ttl")
    hashes={f:sha256(f.read_bytes()).hexdigest() for f in untouched}
    bfo_graph=Graph().parse(bfo)
    sources=Graph().parse(prov,format="xml")
    mapping=Graph().parse(bridge)
    triples=[]
    for expression,target in mapping.subject_objects(RDFS.subClassOf):
        if isinstance(expression,BNode):
            parts=list(Collection(mapping,mapping.value(expression,OWL.intersectionOf)))
            match=[x for x in parts if str(x).startswith(str(P))]
            assert len(parts)==2 and len(match)==1,parts
            source=match[0]
            guard=next(x for x in parts if x!=source)
        else:
            source,guard=expression,None
        assert (source,RDF.type,OWL.Class) in sources and (target,RDF.type,OWL.Class) in bfo_graph
        triples.append((source,target,guard))
    triples.sort(key=lambda r: str(r[0]))
    assert len(triples)==10 and sum(guard is not None for _,_,guard in triples)==9
    facts=Graph()
    facts.add((TEST.ontology,RDF.type,OWL.Ontology))
    positives=[]
    negatives=[]
    for index,(source,target,guard) in enumerate(triples,1):
        name=str(source).split("#")[-1]
        positive=TEST[f"positive{index}"]
        facts.add((positive,RDF.type,OWL.NamedIndividual))
        facts.add((positive,RDF.type,source))
        assert (positive,RDF.type,target) not in facts
        if guard is not None:
            facts.add((positive,RDF.type,guard))
            neg=TEST[f"negative{index}"]
            non_target=BNode()
            facts.add((neg,RDF.type,OWL.NamedIndividual))
            facts.add((neg,RDF.type,source))
            facts.add((neg,RDF.type,non_target))
            facts.add((non_target,RDF.type,OWL.Class))
            facts.add((non_target,OWL.complementOf,target))
            assert (neg,RDF.type,guard) not in facts
            negatives.append(name)
        positives.append((name,positive,target,guard))
    results=[]
    with TemporaryDirectory(prefix="p6-refined-") as t:
        work=Path(t)
        example_file=work/"examples.ttl"
        facts.serialize(example_file,format="turtle")
        for label,inputs in [("Source-only control",(bfo,prov,example_file)),("Refined bridge",(bfo,prov,bridge,example_file))]:
            inferred=work/(label.split()[0]+".ttl")
            cmd=robot+["merge"]
            for path in inputs:
                cmd.extend(["--input",str(path)])
            cmd+=["reason","--reasoner","HermiT","--axiom-generators","SubClass ClassAssertion",
                  "--include-indirect","true","--output",str(inferred)]
            r=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=120)
            result=Graph().parse(inferred) if r.returncode==0 and inferred.is_file() else None
            results.append((label,r,result))
    log=[f"{version} / HermiT", "Step 8: refined PROV-O to BFO OWL bridge",
         "Both runs use the original PROV-O and course BFO source files. Neither uses the experimental union bridge.",
         "ELK is not treated as an equivalent check for the full OWL source graphs.",""]
    for path in paths: log.append(f"SHA256 {path.relative_to(ROOT).as_posix()}: {hashes[path]}")
    log.append("")
    checks={}
    for label,r,graph in results:
        supported=[] if graph is None else [name for name,w,target,_ in positives if (w,RDF.type,target) in graph]
        checks[label]=(graph is not None,supported)
        log.append(f"{label}: "+("consistent and coherent" if graph is not None else f"failed (exit {r.returncode})"))
        log.append(f"Positive classifications: {len(supported)}/{len(positives)}")
        if r.stdout.strip(): log.append(r.stdout.strip())
        if r.stderr.strip(): log.append(r.stderr.strip())
        log.append("")
    clean,control=checks["Source-only control"]
    passed,inferred=checks["Refined bridge"]
    log.append("Cross-ontology classifications (inferred, not asserted):")
    for name,_,target,guard in positives:
        label=str(bfo_graph.value(target,RDFS.label))
        log.append(f"- {name} -> {label}: "+("inferred" if name in inferred else "not inferred"))
    if passed:
        log.append(f"Guard-omission checks: {len(negatives)}/{len(negatives)} explicit non-target witnesses jointly satisfiable.")
        log.append("These witnesses do not assert the guards; consistency demonstrates that the target is not forced from the remaining facts.")
        log.extend(f"- {name}: source type and explicit complement of target remained consistent." for name in negatives)
    else:
        log.append("Guard-omission checks: not established because classification did not complete.")
    ok=clean and passed and not control and len(inferred)==10
    log.extend(["", "Result: "+("PASS" if ok else "NOT PASSED"),
                "Logical validation does not prove that real-world evidence supports any individual guard assertion."])
    assert all(sha256(f.read_bytes()).hexdigest()==h for f,h in hashes.items())
    LOG.write_text("\n".join(log)+"\n",encoding="utf-8")
    print("\n".join(log))
    return 0 if ok else 1

if __name__=="__main__":
    raise SystemExit(main())

