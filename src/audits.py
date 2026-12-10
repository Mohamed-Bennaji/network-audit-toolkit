"""
Network audits on OSS exports (sites, cells, neighbor relations).

Every function takes plain DataFrames and returns a DataFrame of findings,
so the results can go straight into Excel, SQL or Power BI.
"""
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree


# ---------- geometry helpers ----------

def bearing_deg(dx, dy):
    """Compass bearing (0 = north, clockwise)."""
    return (np.degrees(np.arctan2(dx, dy)) + 360) % 360


def angle_diff(a, b):
    """Smallest absolute difference between two angles in degrees."""
    return np.abs((np.asarray(a) - np.asarray(b) + 180) % 360 - 180)


# ---------- 1. nearest sites and area type ----------

def nearest_sites(sites, k=3):
    """For each site: its k nearest sites, the mean distance to them (local inter-site
    distance) and an area type derived from it."""
    xy = sites[["x_km", "y_km"]].to_numpy()
    k = min(k, len(xy) - 1)
    dist, idx = cKDTree(xy).query(xy, k=k + 1)
    out = sites[["site_id"]].copy()
    for n in range(1, k + 1):
        out[f"nearest_{n}"] = sites.site_id.to_numpy()[idx[:, n]]
        out[f"dist_{n}_km"] = dist[:, n].round(3)
    out["isd_km"] = dist[:, 1:].mean(axis=1).round(3)
    out["area_type"] = pd.cut(out.isd_km, [0, 1.0, 3.0, np.inf],
                              labels=["urban", "suburban", "rural"]).astype(str)
    return out


# ---------- 2. co-site neighbor audit ----------

def audit_cosite(cells, nbr):
    """Every cell must have a relation to (a) the other cells of its site on the same
    layer and (b) the cells of the same sector on the other layers."""
    c = cells[["cell_id", "site_id", "sector", "layer"]]
    pairs = c.merge(c, on="site_id", suffixes=("", "_t"))
    pairs = pairs[(pairs.cell_id != pairs.cell_id_t)
                  & ((pairs.layer == pairs.layer_t) | (pairs.sector == pairs.sector_t))]
    expected = pairs.rename(columns={"cell_id": "source_cell", "cell_id_t": "target_cell"})
    merged = expected.merge(nbr, on=["source_cell", "target_cell"], how="left", indicator=True)
    missing = merged[merged._merge == "left_only"]
    missing = missing.assign(
        relation_type=np.where(missing.layer == missing.layer_t, "intra-frequency", "inter-frequency"))
    return missing[["site_id", "source_cell", "target_cell", "relation_type"]].reset_index(drop=True)


# ---------- 3. PCI audits ----------

def audit_pci_collision(cells, nbr):
    """A cell and one of its same-layer neighbors use the same PCI (UE cannot tell them apart)."""
    k = cells.set_index("cell_id")[["earfcn", "pci"]]
    r = nbr.join(k, on="source_cell").join(k, on="target_cell", rsuffix="_t")
    hit = r[(r.earfcn == r.earfcn_t) & (r.pci == r.pci_t)]
    # report each pair once
    key = np.where(hit.source_cell < hit.target_cell,
                   hit.source_cell + "|" + hit.target_cell, hit.target_cell + "|" + hit.source_cell)
    hit = hit.assign(pair=key).drop_duplicates("pair")
    return hit[["source_cell", "target_cell", "earfcn", "pci"]].reset_index(drop=True)


def audit_pci_confusion(cells, nbr):
    """Two neighbors of the same cell, on the same layer, share a PCI
    (handover may go to the wrong cell)."""
    k = cells.set_index("cell_id")[["earfcn", "pci"]]
    r = nbr.join(k, on="target_cell")
    g = (r.groupby(["source_cell", "earfcn", "pci"])
          .target_cell.agg(list).reset_index())
    g = g[g.target_cell.str.len() > 1]
    g = g.assign(targets=g.target_cell.map(lambda t: "|".join(sorted(t))))
    return g[["source_cell", "earfcn", "pci", "targets"]].reset_index(drop=True)


def audit_pci_reuse(cells, sites_area, factor=3.0):
    """Same PCI on the same layer closer than `factor` x the local inter-site distance."""
    c = cells.merge(sites_area[["site_id", "x_km", "y_km", "isd_km"]], on="site_id")
    found = []
    # cells sharing a PCI on a layer are few, so compare them pair by pair
    for (earfcn, pci), g in c.groupby(["earfcn", "pci"]):
        if len(g) < 2:
            continue
        xy = g[["x_km", "y_km"]].to_numpy()
        ids, site, isd = g.cell_id.to_numpy(), g.site_id.to_numpy(), g.isd_km.to_numpy()
        for i in range(len(g)):
            for j in range(i + 1, len(g)):
                if site[i] == site[j]:
                    continue
                d = float(np.hypot(*(xy[i] - xy[j])))
                limit = factor * min(isd[i], isd[j])
                if d < limit:
                    found.append((ids[i], ids[j], earfcn, pci, round(d, 3), round(limit, 3)))
    return pd.DataFrame(found, columns=["cell_a", "cell_b", "earfcn", "pci",
                                        "distance_km", "min_allowed_km"])


# ---------- 4. missing first-tier neighbor ----------

def audit_first_tier(sites, cells, nbr, beam=60, k=6):
    """For each cell, find the closest site inside its beam (+/- `beam` degrees around the
    azimuth) among the k nearest sites, then the cell on that site that faces back.
    That cell is the first-tier neighbor and must be in the neighbor list."""
    xy = sites[["x_km", "y_km"]].to_numpy()
    site_ids = sites.site_id.to_numpy()
    pos = {s: i for i, s in enumerate(site_ids)}
    k = min(k, len(xy) - 1)
    dist, nn = cKDTree(xy).query(xy, k=k + 1)
    by_site_layer = {key: (g.cell_id.to_numpy(), g.azimuth.to_numpy())
                     for key, g in cells.groupby(["site_id", "layer"])}
    have = set(zip(nbr.source_cell, nbr.target_cell))
    out = []
    for c in cells.itertuples():
        i = pos[c.site_id]
        for j, d in zip(nn[i, 1:], dist[i, 1:]):
            dx, dy = xy[j] - xy[i]
            if angle_diff(bearing_deg(dx, dy), c.azimuth) > beam:
                continue
            tgt = by_site_layer.get((site_ids[j], c.layer))
            if tgt is None:
                continue
            ids, az = tgt
            t = ids[np.argmin(angle_diff(az, bearing_deg(-dx, -dy)))]
            if (c.cell_id, t) not in have:
                out.append((c.cell_id, t, c.layer, round(float(d), 3)))
            break
    return pd.DataFrame(out, columns=["source_cell", "missing_target", "layer", "distance_km"])


# ---------- 5. PCI root cause ----------

def pci_root_cause(collision, confusion, reuse):
    """One wrong PCI usually creates several conflicts. Count, for each cell, how many
    PCI findings it appears in: the cells at the top are the ones to re-plan first."""
    cells = (list(collision.source_cell) + list(collision.target_cell)
             + [t for ts in confusion.targets for t in ts.split("|")]
             + list(reuse.cell_a) + list(reuse.cell_b))
    s = pd.Series(cells).value_counts()
    return s.rename_axis("cell_id").reset_index(name="pci_findings")
