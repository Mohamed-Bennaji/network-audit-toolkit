"""
Run every audit on the OSS exports in data/ and write:
    outputs/audit_report.xlsx   one sheet per audit + a summary (for engineers and managers)
    outputs/*.csv               same findings, for SQL / Power BI
    outputs/validation.csv      detection rate against the injected errors (answer key)
"""
import sys
import time
from pathlib import Path

import pandas as pd

import audits

DATA = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data")
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("outputs")


def format_workbook(path):
    """Readable column widths and a frozen header row on every sheet."""
    from openpyxl import load_workbook
    wb = load_workbook(path)
    for ws in wb.worksheets:
        for col in ws.columns:
            width = max(len(str(c.value or "")) for c in list(col)[:200])
            ws.column_dimensions[col[0].column_letter].width = min(width + 2, 45)
        if ws.title != "Summary":
            ws.freeze_panes = "A2"
    wb.save(path)


def main():
    OUT.mkdir(exist_ok=True)
    sites = pd.read_csv(DATA / "sites.csv")
    cells = pd.read_csv(DATA / "cells.csv")
    nbr = pd.read_csv(DATA / "neighbors.csv")

    timings, t0 = {}, time.perf_counter()

    def timed(name, fn, *a, **kw):
        s = time.perf_counter()
        res = fn(*a, **kw)
        timings[name] = time.perf_counter() - s
        return res

    area = timed("nearest_sites", audits.nearest_sites, sites)
    sites_area = sites.merge(area[["site_id", "isd_km", "area_type"]], on="site_id")
    cosite = timed("cosite", audits.audit_cosite, cells, nbr)
    collision = timed("pci_collision", audits.audit_pci_collision, cells, nbr)
    confusion = timed("pci_confusion", audits.audit_pci_confusion, cells, nbr)
    reuse = timed("pci_reuse", audits.audit_pci_reuse, cells, sites_area)
    first_tier = timed("first_tier", audits.audit_first_tier, sites, cells, nbr)
    root = timed("pci_root_cause", audits.pci_root_cause, collision, confusion, reuse)
    total = time.perf_counter() - t0

    # area type of each finding, for the summary
    cell_area = cells[["cell_id", "site_id"]].merge(sites_area[["site_id", "area_type"]], on="site_id")
    a_of = cell_area.set_index("cell_id").area_type

    summary = pd.DataFrame([
        ("Missing co-site relations", len(cosite), cosite.source_cell.map(a_of)),
        ("Missing first-tier neighbors", len(first_tier), first_tier.source_cell.map(a_of)),
        ("PCI collisions", len(collision), collision.source_cell.map(a_of)),
        ("PCI confusions", len(confusion), confusion.source_cell.map(a_of)),
        ("PCI reuse too close", len(reuse), reuse.cell_a.map(a_of)),
    ], columns=["audit", "findings", "areas"])
    for at in ["urban", "suburban", "rural"]:
        summary[at] = summary.areas.map(lambda s: int((s == at).sum()))
    summary = summary.drop(columns="areas")

    # validation against the answer key
    truth = pd.read_csv(DATA / "truth_injected_errors.csv")
    found = {
        "missing_cosite": set(zip(cosite.source_cell, cosite.target_cell)),
        "missing_first_tier": set(zip(first_tier.source_cell, first_tier.missing_target)),
        "pci_collision": {frozenset(p) for p in zip(collision.source_cell, collision.target_cell)},
        "pci_confusion": {(s, t) for s, t in zip(confusion.source_cell, confusion.targets)},
    }
    rows = []
    for et, g in truth.groupby("error_type"):
        if et == "pci_collision":
            keys = [frozenset((c, d)) for c, d in zip(g.cell, g.detail)]
        elif et == "pci_confusion":
            keys = [(c, "|".join(sorted(d.split("|")))) for c, d in zip(g.cell, g.detail)]
        else:
            keys = list(zip(g.cell, g.detail))
        hit = sum(k in found[et] for k in keys)
        rows.append((et, len(g), hit, len(found[et]) - hit))
    validation = pd.DataFrame(rows, columns=["error_type", "injected", "detected", "other_findings"])
    validation["detection_rate"] = (validation.detected / validation.injected).round(3)

    # PCI findings that were not injected: are they side effects of an injected PCI change?
    changed = set(truth[truth.error_type == "pci_collision"].detail) | {
        d.split("|")[1] for d in truth[truth.error_type == "pci_confusion"].detail}
    extra_col = [not (a in changed or b in changed) for a, b in zip(collision.source_cell, collision.target_cell)]
    extra_conf = [not any(t in changed for t in ts.split("|")) for ts in confusion.targets]
    extra_reuse = [not (a in changed or b in changed) for a, b in zip(reuse.cell_a, reuse.cell_b)]
    validation["findings_unrelated_to_injected_changes"] = validation.error_type.map({
        "pci_collision": sum(extra_col), "pci_confusion": sum(extra_conf)}).fillna(0).astype(int)
    reuse_unrelated = sum(extra_reuse)

    zones = pd.read_csv(DATA / "truth_zones.csv").merge(area[["site_id", "area_type"]], on="site_id")
    zone_acc = (zones.zone_truth == zones.area_type).mean()

    stats = pd.DataFrame({
        "metric": ["sites", "cells", "neighbor relations", "total runtime (s)",
                   "area type agreement with planning zones",
                   "PCI reuse findings unrelated to injected changes"],
        "value": [len(sites), len(cells), len(nbr), round(total, 2), f"{zone_acc:.1%}",
                  reuse_unrelated],
    })
    timing = pd.DataFrame(timings.items(), columns=["step", "seconds"]).round(3)

    with pd.ExcelWriter(OUT / "audit_report.xlsx") as xw:
        summary.to_excel(xw, sheet_name="Summary", index=False)
        stats.to_excel(xw, sheet_name="Summary", index=False, startrow=len(summary) + 3)
        cosite.to_excel(xw, sheet_name="Missing co-site", index=False)
        first_tier.to_excel(xw, sheet_name="Missing first-tier", index=False)
        collision.to_excel(xw, sheet_name="PCI collision", index=False)
        confusion.to_excel(xw, sheet_name="PCI confusion", index=False)
        reuse.to_excel(xw, sheet_name="PCI reuse", index=False)
        root.to_excel(xw, sheet_name="PCI root cause", index=False)
        area.to_excel(xw, sheet_name="Nearest sites", index=False)
        pass
    format_workbook(OUT / "audit_report.xlsx")

    for name, df in [("summary", summary), ("missing_cosite", cosite),
                     ("missing_first_tier", first_tier), ("pci_collision", collision),
                     ("pci_confusion", confusion), ("pci_reuse", reuse), ("pci_root_cause", root),
                     ("nearest_sites", area), ("validation", validation), ("timings", timing),
                     ("stats", stats)]:
        df.to_csv(OUT / f"{name}.csv", index=False)

    print(summary.to_string(index=False))
    print()
    print(stats.to_string(index=False))
    print()
    print(validation.to_string(index=False))
    print()
    print(timing.to_string(index=False))


if __name__ == "__main__":
    main()
