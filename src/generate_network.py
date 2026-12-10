"""
Generate a synthetic multi-layer LTE network for the audit toolkit.

Real operator data is confidential, so this script builds a network that behaves
like a real one: a dense urban core, suburbs and rural sites, 3 sectors per site,
2 or 3 LTE layers, a PCI plan and neighbor relations. It then injects known
errors (missing neighbors, PCI collisions and confusions) so that the audits
can be checked against a hidden answer key.

Outputs (data/):
    sites.csv, cells.csv, neighbors.csv   -> what an engineer exports from the OSS
    truth_injected_errors.csv             -> answer key, used only for validation
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

LAYERS = {          # layer code: (band name, EARFCN)
    "A": ("L800", 6200),
    "B": ("L1800", 1300),
    "C": ("L2600", 3050),
}
ZONES = [           # name, inner radius km, outer radius km, number of sites, min spacing km
    ("urban", 0.0, 6.0, 260, 0.45),
    ("suburban", 6.0, 20.0, 330, 1.3),
    ("rural", 20.0, 70.0, 380, 3.8),
]
CENTER = np.array([0.0, 0.0])


def place_sites(rng, scale=1.0):
    """Place sites zone by zone with a minimum spacing (simple rejection sampling)."""
    pts, zone_of = [], []
    for name, r_in, r_out, n, min_d in ZONES:
        n = int(n * scale)
        min_d = min_d / np.sqrt(scale)
        placed, tries = 0, 0
        while placed < n and tries < n * 400:
            tries += 1
            r = np.sqrt(rng.uniform(r_in ** 2, r_out ** 2))
            t = rng.uniform(0, 2 * np.pi)
            p = CENTER + r * np.array([np.cos(t), np.sin(t)])
            if pts and np.min(np.hypot(*(np.array(pts) - p).T)) < min_d:
                continue
            pts.append(p)
            zone_of.append(name)
            placed += 1
    sites = pd.DataFrame(pts, columns=["x_km", "y_km"])
    sites.insert(0, "site_id", [f"S{i:05d}" for i in range(len(sites))])
    sites["zone_truth"] = zone_of
    return sites


def bearing_deg(dx, dy):
    """Compass bearing (0 = north, clockwise) of a vector."""
    return (np.degrees(np.arctan2(dx, dy)) + 360) % 360


def angle_diff(a, b):
    """Smallest absolute difference between two angles in degrees."""
    d = np.abs((a - b + 180) % 360 - 180)
    return d


def build_cells(sites, rng):
    rows = []
    for s in sites.itertuples():
        base_az = rng.uniform(0, 120)
        layers = ["A", "B", "C"] if s.zone_truth != "rural" else ["A", "B"]
        for sector in (1, 2, 3):
            az = (base_az + 120 * (sector - 1) + rng.normal(0, 8)) % 360
            for lay in layers:
                band, earfcn = LAYERS[lay]
                rows.append({
                    "cell_id": f"{s.site_id}_{sector}{lay}",
                    "site_id": s.site_id, "sector": sector, "layer": band,
                    "earfcn": earfcn, "azimuth": round(az, 1),
                    "x_km": s.x_km, "y_km": s.y_km,
                })
    return pd.DataFrame(rows)


def plan_pci(sites, cells, rng):
    """Greedy PCI plan: each site gets one PCI group (0-167), sector k uses 3*group + k-1.
    The group chosen is the one whose closest previous user is the farthest away."""
    xy = sites[["x_km", "y_km"]].to_numpy()
    group = np.full(len(sites), -1)
    order = rng.permutation(len(sites))
    for i in order:
        used = group >= 0
        best = np.full(168, np.inf)
        if used.any():
            d = np.hypot(*(xy[used] - xy[i]).T)
            np.minimum.at(best, group[used], d)
        cand = np.flatnonzero(best == best.max())
        group[i] = rng.choice(cand)
    g = dict(zip(sites.site_id, group))
    cells["pci"] = [3 * g[s] + k - 1 for s, k in zip(cells.site_id, cells.sector)]
    return cells


def build_neighbors(sites, cells, n_sites=8, beam=70):
    """Neighbor relations, the way a planning tool proposes them:
    - every cell to the other cells of its site on the same layer (co-site)
    - every cell to the cells of the same sector on the other layers (inter-frequency)
    - for each of the nearest sites in the cell's beam, the best-facing cell on the same layer."""
    xy = sites[["x_km", "y_km"]].to_numpy()
    tree = cKDTree(xy)
    site_idx = {s: i for i, s in enumerate(sites.site_id)}
    by_site_layer = {k: g for k, g in cells.groupby(["site_id", "layer"])}
    by_site = {k: g for k, g in cells.groupby("site_id")}
    rel = []
    for c in cells.itertuples():
        same_site = by_site[c.site_id]
        for o in same_site.itertuples():
            if o.cell_id == c.cell_id:
                continue
            if o.layer == c.layer or o.sector == c.sector:
                rel.append((c.cell_id, o.cell_id))
        i = site_idx[c.site_id]
        _, nn = tree.query(xy[i], k=min(16, len(xy)))
        added = 0
        for j in nn[1:]:
            dx, dy = xy[j] - xy[i]
            if angle_diff(bearing_deg(dx, dy), c.azimuth) > beam:
                continue
            target = by_site_layer.get((sites.site_id.iat[j], c.layer))
            if target is None:
                continue
            back = bearing_deg(-dx, -dy)
            best = target.iloc[np.argmin(angle_diff(target.azimuth.to_numpy(), back))]
            rel.append((c.cell_id, best.cell_id))
            added += 1
            if added >= n_sites:
                break
    nbr = pd.DataFrame(rel, columns=["source_cell", "target_cell"]).drop_duplicates()
    return nbr.reset_index(drop=True)


def first_tier_target(c, sites_xy, site_ids, tree, by_site_layer, beam=60, k=6):
    """Same rule the audit uses: closest site within +/-beam of the azimuth among the
    k nearest sites, and on it the cell facing back to the source."""
    i = site_ids.index(c.site_id)
    _, nn = tree.query(sites_xy[i], k=k + 1)
    for j in nn[1:]:
        dx, dy = sites_xy[j] - sites_xy[i]
        if angle_diff(bearing_deg(dx, dy), c.azimuth) > beam:
            continue
        target = by_site_layer.get((site_ids[j], c.layer))
        if target is None:
            continue
        back = bearing_deg(-dx, -dy)
        return target.iloc[np.argmin(angle_diff(target.azimuth.to_numpy(), back))].cell_id
    return None


def inject_errors(sites, cells, nbr, rng, scale=1.0):
    truth = []
    cells = cells.set_index("cell_id")
    site_of = cells.site_id
    layer_of = cells.layer

    # 1) Missing co-site relations (same site, same layer)
    cos = nbr[(site_of.loc[nbr.source_cell].to_numpy() == site_of.loc[nbr.target_cell].to_numpy())
              & (layer_of.loc[nbr.source_cell].to_numpy() == layer_of.loc[nbr.target_cell].to_numpy())]
    drop = rng.choice(cos.index, size=int(120 * scale), replace=False)
    for r in nbr.loc[drop].itertuples():
        truth.append(("missing_cosite", r.source_cell, r.target_cell))
    nbr = nbr.drop(drop)

    # 2) Missing first-tier neighbors (the best-facing cell of the closest site in the beam)
    xy = sites[["x_km", "y_km"]].to_numpy()
    tree = cKDTree(xy)
    site_ids = list(sites.site_id)
    by_site_layer = {k: g for k, g in cells.reset_index().groupby(["site_id", "layer"])}
    nbr_set = set(zip(nbr.source_cell, nbr.target_cell))
    pick = rng.choice(len(cells), size=int(400 * scale), replace=False)
    n_ft = 0
    for c in cells.reset_index().iloc[pick].itertuples():
        t = first_tier_target(c, xy, site_ids, tree, by_site_layer)
        if t and (c.cell_id, t) in nbr_set:
            nbr_set.discard((c.cell_id, t))
            truth.append(("missing_first_tier", c.cell_id, t))
            n_ft += 1
        if n_ft >= int(150 * scale):
            break
    nbr = pd.DataFrame(sorted(nbr_set), columns=["source_cell", "target_cell"])

    # 3) PCI collisions: a neighbor on the same layer gets the source's PCI
    intra = nbr[(layer_of.loc[nbr.source_cell].to_numpy() == layer_of.loc[nbr.target_cell].to_numpy())
                & (site_of.loc[nbr.source_cell].to_numpy() != site_of.loc[nbr.target_cell].to_numpy())]
    touched = set()
    for r in intra.sample(frac=1, random_state=int(rng.integers(1e9))).itertuples():
        if len([t for t in truth if t[0] == "pci_collision"]) >= int(20 * scale):
            break
        if r.source_cell in touched or r.target_cell in touched:
            continue
        cells.at[r.target_cell, "pci"] = cells.at[r.source_cell, "pci"]
        touched |= {r.source_cell, r.target_cell}
        truth.append(("pci_collision", r.source_cell, r.target_cell))

    # 4) PCI confusions: two neighbors of the same cell end up with the same PCI
    n_conf = 0
    for src, g in intra.groupby("source_cell"):
        if n_conf >= int(20 * scale):
            break
        if len(g) < 3 or src in touched or rng.random() > 0.05:
            continue
        a, b = g.target_cell.iloc[0], g.target_cell.iloc[-1]
        if a in touched or b in touched:
            continue
        cells.at[b, "pci"] = cells.at[a, "pci"]
        touched |= {src, a, b}
        truth.append(("pci_confusion", src, f"{a}|{b}"))
        n_conf += 1

    truth = pd.DataFrame(truth, columns=["error_type", "cell", "detail"])
    return cells.reset_index(), nbr, truth


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", type=float, default=1.0, help="multiply the number of sites")
    ap.add_argument("--out", default="data")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    rng = np.random.default_rng(args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    sites = place_sites(rng, args.scale)
    cells = build_cells(sites, rng)
    cells = plan_pci(sites, cells, rng)
    nbr = build_neighbors(sites, cells)
    cells, nbr, truth = inject_errors(sites, cells, nbr, rng, args.scale)

    sites.drop(columns="zone_truth").to_csv(out / "sites.csv", index=False)
    cells.drop(columns=["x_km", "y_km"]).to_csv(out / "cells.csv", index=False)
    nbr.to_csv(out / "neighbors.csv", index=False)
    truth.to_csv(out / "truth_injected_errors.csv", index=False)
    sites[["site_id", "zone_truth"]].to_csv(out / "truth_zones.csv", index=False)
    print(f"{len(sites)} sites, {len(cells)} cells, {len(nbr)} neighbor relations, "
          f"{len(truth)} injected errors")


if __name__ == "__main__":
    main()
