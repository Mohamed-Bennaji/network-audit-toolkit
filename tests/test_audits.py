"""Small hand-built cases: each audit must flag exactly the problem planted in it."""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import audits  # noqa: E402


def tiny_network():
    # Site A at the origin, site B 1 km north, site C 1 km east. One layer, 3 sectors.
    sites = pd.DataFrame({"site_id": ["A", "B", "C"], "x_km": [0, 0, 1], "y_km": [0, 1, 0]})
    rows = []
    for s in ["A", "B", "C"]:
        for k, az in zip((1, 2, 3), (0, 120, 240)):
            rows.append({"cell_id": f"{s}{k}", "site_id": s, "sector": k, "layer": "L1800",
                         "earfcn": 1300, "azimuth": az, "pci": {"A": 0, "B": 3, "C": 6}[s] + k - 1})
    cells = pd.DataFrame(rows)
    nbr = []
    for s in ["A", "B", "C"]:
        for i in (1, 2, 3):
            for j in (1, 2, 3):
                if i != j:
                    nbr.append((f"{s}{i}", f"{s}{j}"))
    # A1 points north -> first tier is B2 or B3; B's sector facing south (180) is B2 (120) or B3 (240):
    # both are 60 deg away, argmin picks the first one, B2.
    nbr += [("A1", "B2"), ("A1", "C3")]
    return sites, cells, pd.DataFrame(nbr, columns=["source_cell", "target_cell"])


def test_cosite_clean_then_missing():
    sites, cells, nbr = tiny_network()
    assert audits.audit_cosite(cells, nbr).empty
    nbr2 = nbr[~((nbr.source_cell == "A1") & (nbr.target_cell == "A2"))]
    miss = audits.audit_cosite(cells, nbr2)
    assert list(zip(miss.source_cell, miss.target_cell)) == [("A1", "A2")]


def test_pci_collision():
    sites, cells, nbr = tiny_network()
    assert audits.audit_pci_collision(cells, nbr).empty
    cells.loc[cells.cell_id == "B2", "pci"] = int(cells.loc[cells.cell_id == "A1", "pci"].iloc[0])
    hit = audits.audit_pci_collision(cells, nbr)
    assert len(hit) == 1 and {hit.source_cell[0], hit.target_cell[0]} == {"A1", "B2"}


def test_pci_confusion():
    sites, cells, nbr = tiny_network()
    cells.loc[cells.cell_id == "C3", "pci"] = int(cells.loc[cells.cell_id == "B2", "pci"].iloc[0])
    conf = audits.audit_pci_confusion(cells, nbr)
    assert list(conf.source_cell) == ["A1"] and conf.targets[0] == "B2|C3"


def test_first_tier_missing():
    sites, cells, nbr = tiny_network()
    assert "A1" not in set(audits.audit_first_tier(sites, cells, nbr).source_cell)
    nbr2 = nbr[~((nbr.source_cell == "A1") & (nbr.target_cell == "B2"))]
    miss = audits.audit_first_tier(sites, cells, nbr2)
    row = miss[miss.source_cell == "A1"].iloc[0]
    assert row.missing_target == "B2" and abs(row.distance_km - 1.0) < 1e-9


def test_nearest_sites_area_type():
    sites, _, _ = tiny_network()
    out = audits.nearest_sites(sites, k=2)
    # mean distance to the 2 nearest sites is 1.0 km for A and ~1.2 km for B and C
    assert out.set_index("site_id").area_type.to_dict() == {"A": "urban", "B": "suburban", "C": "suburban"}
    assert out.loc[out.site_id == "A", "dist_1_km"].iloc[0] == 1.0
