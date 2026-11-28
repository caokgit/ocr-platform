"""The gold set's picks and the page renders their candidates need, rebuilt on the laptop from the copy's CSVs.

    python3 -I pipelines/rerank/gold_renders.py data/snapshots/<copy id> <out.json outside the repo>

Spec: docs/specs/serving.md#decisions (row 9) and #acceptance (F0 a). The join is gold.py's V6 rule
(pipelines/lake/jobs/gold.py), so the picks equal gold.human_picks (B10: 200, 50 excluded, 172 kept the service's
first pick); each pick's candidates come from match_candidate for its run and element, each candidate's render key
from document_page.annots_render_key. Read-only; standard library only."""
import csv, json, re, sys, collections
csv.field_size_limit(10**9)
def build(D):
    """The picks, each with its candidates; the renders they need. Also used by prepare_renders.py."""
    def rows(env, table):
        with open(f"{D}/{env}/{table}.csv", newline="") as f:
            yield from csv.DictReader(f)
    results, names, codes, units, first, pages, cands = [], {}, {}, collections.defaultdict(list), {}, {}, collections.defaultdict(list)
    for e in ("dev", "stg"):
        for r in rows(f"{e}_odoo", "request_ticket_result"): results.append((e, r))
        for r in rows(f"{e}_odoo", "ir_attachment"): names[(e, int(r["id"]))] = r["name"]
        for r in rows(f"{e}_odoo", "ocr_element"): codes[(e, r["id"])] = r["code"]
        for u in rows(f"{e}_svc", "document_unit"): u["env"] = e; units[(u["run_id"], int(u["page_index"]))].append(u)
        for c in rows(f"{e}_svc", "match_candidate"):
            cands[(c["run_id"], c["element_code"])].append((e, c["unit_id"]))
            if c["rank"] == "1": first[(c["run_id"], c["element_code"])] = c["unit_id"]
        for p in rows(f"{e}_svc", "document_page"):
            pages[(p["run_id"], int(p["page_index"]))] = (e, p["annots_render_key"], p["clean_render_key"], p["dpi"])
    def rel_unit(u, render):
        raw = {"annot": u["bbox_annot"], "clean": u["bbox_clean"]}.get(render) or u["bbox"]
        b, z = json.loads(raw), json.loads(u["pdf_to_image"])[0]
        w, h = float(u["render_width"]), float(u["render_height"])
        return (b["x0"]*z/w, b["y0"]*z/h, b["x1"]*z/w, b["y1"]*z/h)
    def iou(a, b):
        ix, iy = max(0, min(a[2], b[2]) - max(a[0], b[0])), max(0, min(a[3], b[3]) - max(a[1], b[1]))
        un = (a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - ix*iy
        return ix*iy/un if un > 0 else 0.0
    picks, excl = [], collections.Counter()
    for e, r in results:
        for p in (json.loads(r["result"]) if r["result"] else {}).get("pages", []):
            slots = (p.get("customPageDef") or {}).get("elements") or []
            for i, crop in enumerate(p.get("imageCropSources") or []):
                if not crop or not crop.get("bbox") or not crop.get("pageImageUrl"): continue
                slot = slots[i] if i < len(slots) else {}
                ids = slot.get("ocrClassifications") or []
                code = codes.get((e, ids[0])) if ids else None
                m = re.search(r"/web/content/(\d+)", crop["pageImageUrl"])
                name = names.get((e, int(m.group(1)))) if m else None
                pi = re.match(r"ocr-page-([0-9a-f]+)-p(\d+)(?:-(annot|clean))?", name or "")
                if not pi: excl["page image gone" if not name else "not a page image"] += 1; continue
                run, page, render = pi.group(1), int(pi.group(2)), pi.group(3) or "plain"
                bb = crop["bbox"]
                c = (bb["x_min"]/crop["pageWidth"], bb["y_min"]/crop["pageHeight"], bb["x_max"]/crop["pageWidth"], bb["y_max"]/crop["pageHeight"])
                cs = units.get((run, page), [])
                if not cs: excl["run or page not in either service copy"] += 1; continue
                score, best = max(((iou(c, rel_unit(u, render)), u) for u in cs), key=lambda t: t[0])
                if score < 0.9: excl["no unit at IoU 0.9"] += 1; continue
                picks.append(dict(env=e, result_id=int(r["id"]), run_id=run, page_index=page, element_code=code,
                                  unit_id=best["unit_id"], picked_first=first.get((run, code)) == best["unit_id"]))
    uid = {(u["run_id"], u["unit_id"]): u for us in units.values() for u in us}
    need, per_pick, ncand = {}, [], []
    for p in picks:
        cl = cands.get((p["run_id"], p["element_code"]), [])
        ncand.append(len(cl)); keys = set()
        for e, unit_id in cl:
            u = uid.get((p["run_id"], unit_id))
            if not u: continue
            pg = pages.get((p["run_id"], int(u["page_index"])))
            if pg: need[pg[1]] = pg[0]; keys.add(pg[1])
        per_pick.append(sorted(keys))
    return dict(picks=picks, excl=excl, need=need, per_pick=per_pick, ncand=ncand, cands=cands, uid=uid, pages=pages, rel_unit=rel_unit)


def main():
    D, OUT = sys.argv[1], sys.argv[2]
    g = build(D)
    picks, excl, need, per_pick, ncand = g["picks"], g["excl"], g["need"], g["per_pick"], g["ncand"]
    envs = collections.Counter(p["env"] for p in picks)
    print(f"picks {len(picks)} {dict(envs)}; excluded {sum(excl.values())} {dict(excl)}; kept service first {sum(p['picked_first'] for p in picks)}")
    print(f"candidates per pick: median {sorted(ncand)[len(ncand)//2]}, max {max(ncand)}, with none {sum(n==0 for n in ncand)}")
    print(f"distinct annotated renders needed {len(need)} by service env {dict(collections.Counter(need.values()))}; runs {len({p['run_id'] for p in picks})}")
    print("sample keys:", list(need)[:2])
    json.dump({"need": need, "per_pick": per_pick, "picks": picks}, open(OUT, "w"))


if __name__ == "__main__":
    main()
