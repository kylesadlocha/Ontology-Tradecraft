"""Run ROBOT/HermiT on the separate experimental alternatives bridge."""
import argparse
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from rdflib import Graph, Namespace
from rdflib.namespace import OWL, RDF, RDFS

ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/"src"
DATA=SRC/"data"
BRIDGE=DATA/"prov-bfo-alternatives-bridge.ttl"
LOG=DATA/"prov-bfo-alternatives-reasoner.txt"
P=Namespace("http://www.w3.org/ns/prov#")
B=Namespace("http://purl.obolibrary.org/obo/")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--robot",type=Path,default=Path("C:/Windows/robot.jar"))
    args=parser.parse_args()
    robot=["java","-jar",str(args.robot.resolve(strict=True))]
    version=subprocess.run(robot+["--version"],check=True,capture_output=True,
                           text=True,encoding="utf-8",errors="replace").stdout.strip()
    paths=(SRC/"bfo-core.ttl",SRC/"prov-o.owl",BRIDGE)
    hashes={str(path.relative_to(ROOT)):sha256(path.read_bytes()).hexdigest() for path in paths}
    reviewed=DATA/"prov-bfo-mapping.ttl"
    reviewed_hash=sha256(reviewed.read_bytes()).hexdigest()
    out=[f"{version} / HermiT: experimental alternatives bridge",
         "Source: unmodified course BFO OWL + W3C PROV-O + experimental bridge and two synthetic witnesses.",
         "Reviewed three-axiom bridge is not merged. ELK not used: this bridge includes owl:unionOf.",
         "", *[f"SHA256  {name}: {h}" for name,h in hashes.items()],""]
    examples=Namespace("https://example.org/ontology-tradecraft/project6/reasoner-witness#")
    queries=[("Person sample -> Material Entity",examples.person,P.Person,B.BFO_0000040),
             ("EmptyCollection sample -> Generically Dependent Continuant",examples.empty,P.EmptyCollection,B.BFO_0000031)]
    asserted=Graph()
    for path in paths:
        asserted.parse(path,format="xml" if path.suffix==".owl" else "turtle")
    with TemporaryDirectory(prefix="p6-hermit-") as temp:
        work=Path(temp)
        mod=work/"unsatisfiable.owl"
        inferred=work/"inferred.ttl"
        run=robot+["merge"]
        for path in paths:
            run.extend(("--input",str(path)))
        facts=Graph()
        facts.add((examples.ontology,RDF.type,OWL.Ontology))
        for _,witness,source,_ in queries:
            facts.add((witness,RDF.type,OWL.NamedIndividual))
            facts.add((witness,RDF.type,source))
        input_examples=work/"examples.ttl"
        facts.serialize(input_examples,format="turtle")
        run += ["--input",str(input_examples),"reason","--reasoner","HermiT","--axiom-generators","SubClass ClassAssertion",
                "--include-indirect","true","--dump-unsatisfiable",str(mod),"--output",str(inferred)]
        result=subprocess.run(run,cwd=ROOT,text=True,encoding="utf-8",errors="replace",
                              capture_output=True,timeout=120)
        output=result.stdout+"\n"+result.stderr
        lowercase=output.lower()
        if result.returncode==0 and inferred.is_file():
            outcome="PASS — consistent and coherent"
            reasoned=Graph().parse(inferred,format="turtle")
            for name,witness,_,target in queries:
                triple=(witness,RDF.type,target)
                out.append(f"{name}: "
                           +("new inferred type" if triple in reasoned and triple not in asserted and triple not in facts
                             else "already asserted" if triple in asserted or triple in facts else "not materialized"))
        elif mod.is_file() or "unsatisfiable classes" in lowercase or "incoherent" in lowercase:
            outcome="FAIL — named class unsatisfiability reported"
        elif "inconsistent" in lowercase:
            outcome="FAIL — ontology inconsistency reported"
        else:
            outcome="ERROR — reasoner did not produce a verified classification"
        if mod.is_file():
            dest=DATA/"prov-bfo-alternatives-unsatisfiable.owl"
            shutil.copyfile(mod,dest)
            out.append(f"Unsatisfiable-class module: {dest.name}")
        out.extend(["",f"Result: {outcome}",f"ROBOT exit code: {result.returncode}","",
                    "ROBOT stdout and stderr:",output.strip(),"",
                    "Scope: logical coherence is not evidence that the proposed unions cover every intended referent."])
    assert all(sha256(p.read_bytes()).hexdigest()==hashes[str(p.relative_to(ROOT))] for p in paths)
    assert sha256(reviewed.read_bytes()).hexdigest()==reviewed_hash
    LOG.write_text("\n".join(out)+"\n",encoding="utf-8")
    print("\n".join(out[:17]))
    print("Verified log:",LOG.name)

if __name__=="__main__":
    main()

