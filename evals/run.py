"""Measures the accuracy: python evals/run.py test   (needs ANTHROPIC_API_KEY, or ENV_FILE with the key)
Reads every document with the real Claude and compares each value with the right answer."""

import json
import os
import pathlib
import re
import statistics
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
if path := os.environ.get("ENV_FILE"):
    for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        if line.startswith("ANTHROPIC_API_KEY="):
            os.environ["ANTHROPIC_API_KEY"] = line.split("=", 1)[1].strip()

from office import checks, config, reader  # noqa: E402
from office.files import tight  # noqa: E402
from office.templates import KINDS  # noqa: E402


def right(kind: str, f, got: str, want: str) -> bool:
    if f.type in ("money", "number"):
        # An empty field and zero mean the same
        return (checks.money(got) or 0) == (checks.money(want) or 0)
    if f.name == "payment":
        return want in got.lower() if want == "cash" else want in got
    if f.type == "list":
        a, b = ({tight(p) for p in re.split(r"[,;()]", v) if tight(p)} for v in (got, want))
        return a == b
    if f.name == "tax_id":
        return tight(got).removeprefix("ein") == tight(want)
    if f.name == "currency" or f.type == "choice":
        return got == want
    if f.name == "description" and " gal" in want:  # 12.418 gal may stand in the quantity only
        want = want if "gal" in got else want.rsplit(" ", 2)[0]
    return tight(got) == tight(want)


def one(folder: pathlib.Path, name: str, want: dict) -> dict:
    for wait in (5, 20, 60, None):
        try:
            got = reader.read((folder / name).read_bytes())
            break
        except reader.Later:
            if wait is None:
                raise
            time.sleep(wait)
    kind, out = want["kind"], {"file": name, "look": want["look"], "kind": want["kind"], "seconds": round(got["seconds"], 2), "usd": got["usd"], "fields": [], "got_kind": got["kind"]}
    issues = dict(checks.check(got["kind"], got["fields"])) if got["kind"] in KINDS else {}
    for k, v in got["issues"].items():
        issues[k] = [*issues.get(k, []), *v]
    if got["kind"] != kind:
        out["fields"] = [{"field": "kind", "ok": False, "flagged": got["kind"] == "other" or "kind" in issues, "got": got["kind"], "want": kind}]
        return {**out, "flagged": True, "issues": issues}
    doc = got["fields"]
    for f in KINDS[kind].fields:
        if not f.hidden and f.name in want:
            ok = right(kind, f, doc[f.name], want[f.name])
            out["fields"].append({"field": f.name, "ok": ok, "flagged": f.name in issues, **({} if ok else {"got": doc[f.name], "want": want[f.name]})})
    rows, rows_flagged = want["lines"], any(k == "lines" or k.startswith("lines.") for k in issues)
    for i in range(max(len(rows), len(doc["lines"]))):
        a, b = doc["lines"][i] if i < len(doc["lines"]) else {}, rows[i] if i < len(rows) else {}
        for f in KINDS[kind].lines:
            if f.name in (b or a):
                ok = (bool(a and b) and right(kind, f, a.get(f.name, ""), b.get(f.name, ""))) or (f.name == "quantity" and {a.get("quantity"), b.get("quantity")} == {"", "1"})
                out["fields"].append({"field": f"lines.{f.name}", "row": i, "ok": ok, "flagged": rows_flagged, **({} if ok else {"got": a.get(f.name), "want": b.get(f.name)})})
    return {**out, "flagged": bool(issues), "issues": issues}


def main() -> None:
    split = sys.argv[1] if len(sys.argv) > 1 else "dev"
    folder = ROOT / "testset" / split
    answers = json.loads((folder / "answers.json").read_text(encoding="utf-8"))
    if len(sys.argv) > 2:
        answers = {k: v for k, v in answers.items() if sys.argv[2] in k}
    with ThreadPoolExecutor(3) as pool:
        docs = list(pool.map(lambda x: one(folder, *x), answers.items()))
    for d in docs:
        for f in d["fields"]:
            if not f["ok"]:
                print(f"{d['file']:20} {d['look']:8} {f['field']:18} {'caught ' if f['flagged'] else 'MISSED '} got {f['got']!r} want {f['want']!r}")
        for k, v in d["issues"].items():
            print(f"    {d['file']:20} {k}: {' '.join(v)[:150]}")
    fields = [f for d in docs for f in d["fields"]]
    wrong = [f for f in fields if not f["ok"]]
    per = {}
    for key in ("kind", "look"):
        for value in sorted({d[key] for d in docs}):
            fs = [f for d in docs if d[key] == value for f in d["fields"]]
            per[value] = {"documents": sum(d[key] == value for d in docs), "values": len(fs), "right": sum(f["ok"] for f in fs)}
    sure_docs = [d for d in docs if not d["flagged"]]
    secs = sorted(d["seconds"] for d in docs)
    result = {
        "set": split, "model": config.MODEL, "effort": config.EFFORT, "documents": len(docs), "values": len(fields), "right": len(fields) - len(wrong),
        "type_right": sum(d["kind"] == d["got_kind"] for d in docs),
        "wrong_and_marked": sum(f["flagged"] for f in wrong), "wrong_and_not_marked": sum(not f["flagged"] for f in wrong),
        "documents_without_marks": len(sure_docs), "of_these_fully_right": sum(all(f["ok"] for f in d["fields"]) for d in sure_docs),
        "documents_fully_right": sum(all(f["ok"] for f in d["fields"]) for d in docs),
        "seconds_median": round(statistics.median(secs), 1), "seconds_95": secs[int(len(secs) * 0.95)], "usd_per_document": round(sum(d["usd"] for d in docs) / len(docs), 5),
        "groups": per, "wrong_fields": dict(Counter(f["field"] for f in wrong)),
    }
    print(json.dumps(result, indent=1))
    if len(sys.argv) <= 2:
        out = ROOT / "evals" / "results"
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{split}.json").write_text(json.dumps({**result, "docs": docs}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
