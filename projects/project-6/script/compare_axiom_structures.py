from pathlib import Path
import subprocess,sys,tempfile,shutil,runpy
from openpyxl import load_workbook

root=Path(__file__).resolve().parents[1]
src=root/"src"
data=src/"data"
course=root.parent/"project-3/assignment/src/compare_structures.py"
out=data/"bfo-prov-structural-matches.xlsx"

def allowed(name):
    book=load_workbook(data/name,read_only=True)
    try:
        return {row[0] for row in list(book.active.values)[1:]}
    finally:
        book.close()

def main():
    left=allowed("bfo-axioms.xlsx")
    right=allowed("prov-axioms.xlsx")
    with tempfile.TemporaryDirectory(prefix="p6-compare-") as temp:
        subprocess.run([sys.executable,"-X","utf8",str(course),"--left",str(src/"bfo-core.ttl"),
                        "--right",str(src/"prov-o.owl"),"--outdir",temp,
                        "--shape","coarse","--presence-only","--normalize","families"],check=True)
        raw=Path(temp)/"bfo-core-prov-o-structural-matches.xlsx"
        book=load_workbook(raw)
        try:
            sheet=book.active
            records=list(sheet.values)[1:]
            excluded=0
            for index in range(len(records)-1,-1,-1):
                row=records[index]
                if row[0] not in left or row[4] not in right:
                    sheet.delete_rows(index+2)
                    excluded+=1
            rows=list(sheet.values)[1:]
            if len({(r[0],r[4]) for r in rows})!=len(rows):
                raise ValueError("Expected unique pairs from the class inventories")
            sheet.freeze_panes="A2"
            sheet.auto_filter.ref=sheet.dimensions
            for col,width in zip("ABCDEFGH",(55,27,29,57,46,27,29,57)):
                sheet.column_dimensions[col].width=width
            details=book.create_sheet("Summary")
            details.append(("Metric","Result"))
            details.append(("Algorithm","Project 3 unchanged: coarse, presence-only, normalized families"))
            details.append(("Exact structural candidates",len(rows)))
            details.append(("Excluded out-of-scope pairs",excluded))
            compare=runpy.run_path(str(course))
            for label, path, scope in (("BFO",src/"bfo-core.ttl",left),("PROV-O",src/"prov-o.owl",right)):
                graph=compare["parse_graph"](path,False,0)
                signatures=compare["classes_with_shape"](graph,"coarse")
                in_scope=[sig for iri,sig in signatures.items() if str(iri) in scope]
                names={"F:U":"universal restriction","F:MAX":"maximum cardinality"}
                families=sorted({names.get(k,k) for sig in in_scope for k in compare["normalize_families"](sig)})
                details.append((label+" classes with recognized patterns",len(in_scope)))
                details.append((label+" recognized restriction families",", ".join(families) or "None"))
                print(f"{label}: {len(in_scope)} classes with recognized patterns: {', '.join(families)}")
            details.append(("Interpretation","A zero pattern match does not rule out semantic correspondence."))
            details.column_dimensions["A"].width=49
            details.column_dimensions["B"].width=86
            checked=Path(temp)/"checked.xlsx"
            book.save(checked)
            again=load_workbook(checked,read_only=True)
            try:
                assert list(again.active.values)[1:]==rows
            finally:
                again.close()
            shutil.copyfile(checked,out)
        finally:
            book.close()
    print(f"{out.name}: {len(rows)} unique pairs; {len({r[0] for r in rows})} BFO / "
          f"{len({r[4] for r in rows})} PROV-O classes; {excluded} out-of-scope pairs removed")
    for r in rows[:3]:
        print(f"Example, not a mapping: {r[1]} | {r[5]}")

if __name__=="__main__":
    main()

