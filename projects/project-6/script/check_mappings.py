"""Quality-check the refined OWL bridge against the independent Step 7 decisions."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from openpyxl import load_workbook
from pyshacl import validate
from rdflib import BNode, Graph, Namespace, URIRef
from rdflib.collection import Collection
from rdflib.namespace import OWL, RDF, RDFS, SH

ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/"src"
DATA=SRC/"data"
Q=Namespace("https://example.org/ontology-tradecraft/project6/qc#")
PROV=Namespace("http://www.w3.org/ns/prov#")
BRIDGE=DATA/"prov-bfo-refined-bridge.ttl"
POLICY=DATA/"prov-bfo-refinement-decisions.xlsx"

def context(bridge):
    records=Graph()
    for filename,cls in [("prov-o.owl",Q.ProvClass),("bfo-core.ttl",Q.BfoClass)]:
        source=Graph().parse(SRC/filename)
        for term in source.subjects(RDF.type,OWL.Class):
            if isinstance(term,URIRef):
                records.add((term,RDF.type,cls))
    for term in bridge.subjects(RDF.type,OWL.Class):
        if isinstance(term,URIRef) and str(term).startswith("https://example.org/ontology-tradecraft/project6/mapping#"):
            records.add((term,RDF.type,Q.LocalGuard))
    book=load_workbook(POLICY,read_only=True)
    try:
        rows=list(book["Refinement decisions"].values)
    finally:
        book.close()
    assert rows[0][1:6]==("PROV-O IRI","Step 7 decision","BFO target","BFO IRI","OWL condition")
    approved=0
    for i,(_,source,decision,_,target,guard,_) in enumerate(rows[1:],1):
        if decision=="Withheld":
            continue
        approved+=1
        assert decision in ("Kept from initial bridge","Added with condition")
        node=Q[f"approved-{i}"]
        records.add((node,RDF.type,Q.ApprovedMapping))
        records.add((node,Q.source,URIRef(source)))
        records.add((node,Q.target,URIRef(target)))
        if guard!="No local guard":
            records.add((node,Q.guard,URIRef(guard)))
    assert approved==10 and len(rows)==31
    return records

def extract(bridge,reference):
    records=Graph()
    records+=reference
    for i,(expr,target) in enumerate(bridge.subject_objects(RDFS.subClassOf),1):
        row=Q[f"mapping-{i}"]
        records.add((row,RDF.type,Q.Mapping))
        records.add((row,Q.target,target))
        if isinstance(expr,BNode):
            head=bridge.value(expr,OWL.intersectionOf)
            if head is None:
                raise ValueError("Only direct or guarded intersection subclass mappings are supported")
            parts=list(Collection(bridge,head))
            sources=[node for node in parts if str(node).startswith(str(PROV))]
            if len(parts)!=2 or len(sources)!=1:
                raise ValueError("A guarded mapping must have one PROV-O class and one guard")
            records.add((row,Q.source,sources[0]))
            records.add((row,Q.guard,next(x for x in parts if x!=sources[0])))
        else:
            records.add((row,Q.source,expr))
    return records

def check(records):
    shapes=Graph().parse(SRC/"quality/mapping-shapes.ttl")
    conforms,report,_=validate(records,shacl_graph=shapes,inference="none")
    violations=sorted({str(path) for path in report.objects(None,SH.resultPath)})
    findings=[{"code":str(code),"source":str(source),"value":str(value) if value else None}
              for code,source,value in records.query((SRC/"quality/mapping-qc.rq").read_text(encoding="utf-8"))]
    return {"shacl_conforms":bool(conforms),"shacl_violation_paths":violations,"sparql_findings":findings}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=DATA/"prov-bfo-mapping-qc.json")
    args=parser.parse_args()
    original=sha256(BRIDGE.read_bytes()).hexdigest()
    bridge=Graph().parse(BRIDGE)
    reference=context(bridge)
    clean=extract(bridge,reference)
    good=check(clean)
    assert good["shacl_conforms"] and not good["sparql_findings"]
    assert sum(1 for _ in clean.subjects(RDF.type,Q.Mapping))==10

    incomplete=Graph()
    incomplete+=clean
    record=next(row for row in incomplete.subjects(Q.source,PROV.Person) if (row,RDF.type,Q.Mapping) in incomplete)
    incomplete.remove((record,Q.target,None))
    bad_record=check(incomplete)
    assert not bad_record["shacl_conforms"] and str(Q.target) in bad_record["shacl_violation_paths"]

    stripped=Graph()
    stripped+=bridge
    expr,target=next((expr,target) for expr,target in stripped.subject_objects(RDFS.subClassOf)
                     if isinstance(expr,BNode)
                     and PROV.Start in Collection(stripped,stripped.value(expr,OWL.intersectionOf)))
    stripped.remove((expr,RDFS.subClassOf,target))
    stripped.add((PROV.Start,RDFS.subClassOf,target))
    without_guard=check(extract(stripped,reference))
    assert without_guard["shacl_conforms"] and any(
        row["code"]=="missing_required_guard" and row["source"]==str(PROV.Start)
        for row in without_guard["sparql_findings"])

    assert sha256(BRIDGE.read_bytes()).hexdigest()==original
    report={"result":"PASS","mappings":10,"bridge_sha256":original,
            "clean":good,"missing_target_record_control":bad_record,
            "start_guard_removed_control":without_guard}
    args.out.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print("Clean bridge: SHACL conforms; SPARQL reports 0 findings.")
    print("SHACL control: missing target was detected.")
    print("SPARQL control: missing_required_guard was reported for prov:Start.")
    print(f"Verified bridge unchanged; report: {args.out.name}")

if __name__=="__main__":
    main()

