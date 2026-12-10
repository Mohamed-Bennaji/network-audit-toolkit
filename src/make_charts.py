"""Charts for the README (images/)."""
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.patches import Wedge

import audits

DATA, OUT, IMG = Path("data"), Path("outputs"), Path("images")
IMG.mkdir(exist_ok=True)
INK, MUTED, GRID = "#1f2933", "#6b7785", "#e3e7ec"
AREA_COL = {"urban": "#1f5fbf", "suburban": "#6f9fe0", "rural": "#b7cbe6"}
ISSUE = "#d9480f"

plt.rcParams.update({"font.size": 11, "axes.edgecolor": GRID, "axes.labelcolor": INK,
                     "xtick.color": MUTED, "ytick.color": MUTED, "axes.titlecolor": INK,
                     "axes.spines.top": False, "axes.spines.right": False})

sites = pd.read_csv(DATA / "sites.csv")
cells = pd.read_csv(DATA / "cells.csv")
nbr = pd.read_csv(DATA / "neighbors.csv")
area = pd.read_csv(OUT / "nearest_sites.csv")
summary = pd.read_csv(OUT / "summary.csv")
ft = pd.read_csv(OUT / "missing_first_tier.csv")
s = sites.merge(area[["site_id", "area_type", "isd_km"]], on="site_id")

# 1) network map with findings
pci_cells = set(pd.read_csv(OUT / "pci_root_cause.csv").cell_id)
bad_sites_pci = set(cells[cells.cell_id.isin(pci_cells)].site_id)
bad_sites_ft = set(cells[cells.cell_id.isin(ft.source_cell)].site_id)
fig, ax = plt.subplots(figsize=(9, 8))
for at in ["rural", "suburban", "urban"]:
    g = s[s.area_type == at]
    ax.scatter(g.x_km, g.y_km, s=9, color=AREA_COL[at], label=f"{at} site ({len(g)})", zorder=2)
g = s[s.site_id.isin(bad_sites_ft)]
ax.scatter(g.x_km, g.y_km, s=34, facecolors="none", edgecolors=INK, linewidths=0.9,
           label=f"site with a missing first-tier neighbor ({len(g)})", zorder=3)
g = s[s.site_id.isin(bad_sites_pci)]
ax.scatter(g.x_km, g.y_km, s=30, marker="x", color=ISSUE, linewidths=1.4,
           label=f"site with a PCI conflict ({len(g)})", zorder=4)
ax.set_aspect("equal")
ax.set_xlabel("km")
ax.set_ylabel("km")
ax.set_title("970 sites, 7,590 cells: where the audits found problems", loc="left", pad=12)
ax.legend(frameon=False, loc="upper left", fontsize=9.5, bbox_to_anchor=(0, -0.08), ncol=2)
ax.grid(color=GRID, linewidth=0.6, zorder=0)
fig.tight_layout()
fig.savefig(IMG / "1_network_map.png", dpi=150)
plt.close(fig)

# 2) findings by audit and area
sm = summary.set_index("audit")[["urban", "suburban", "rural"]].iloc[::-1]
fig, ax = plt.subplots(figsize=(9, 4.2))
y = np.arange(len(sm))
h = 0.26
for k, at in enumerate(["urban", "suburban", "rural"]):
    bars = ax.barh(y + (1 - k) * h, sm[at], height=h - 0.03, color=AREA_COL[at], label=at)
    for b, v in zip(bars, sm[at]):
        ax.text(b.get_width() + 1, b.get_y() + b.get_height() / 2, str(v),
                va="center", fontsize=9, color=MUTED)
ax.set_yticks(y)
ax.set_yticklabels([f"{a}  ({t})" for a, t in zip(sm.index, sm.sum(axis=1))], color=INK)
ax.set_xlabel("findings")
ax.set_title("Findings by audit and area type", loc="left", pad=10)
ax.legend(frameon=False, loc="lower right")
ax.grid(axis="x", color=GRID, linewidth=0.6)
ax.set_axisbelow(True)
fig.tight_layout()
fig.savefig(IMG / "2_findings_by_audit.png", dpi=150)
plt.close(fig)

# 3) how the first-tier audit works, on one real finding
row = ft.merge(cells[["cell_id", "site_id", "azimuth"]], left_on="source_cell", right_on="cell_id")
row = row.merge(s[["site_id", "area_type"]], on="site_id")
row = row[row.area_type == "suburban"].iloc[0]
src = s.set_index("site_id").loc[row.site_id]
tgt_cell = cells.set_index("cell_id").loc[row.missing_target]
tgt = s.set_index("site_id").loc[tgt_cell.site_id]
r = 2.6 * src.isd_km
near = s[np.hypot(s.x_km - src.x_km, s.y_km - src.y_km) < r]
have = nbr[nbr.source_cell == row.source_cell].target_cell
have_sites = set(cells[cells.cell_id.isin(have)].site_id) - {row.site_id}

fig, ax = plt.subplots(figsize=(8, 7))
ax.add_patch(Wedge((src.x_km, src.y_km), r * 0.95, 90 - row.azimuth - 60, 90 - row.azimuth + 60,
                   color="#e8f0fb", zorder=0, label="cell beam (azimuth ± 60°)"))
ax.scatter(near.x_km, near.y_km, s=40, color="#c3cfdc", zorder=2, label="other sites")
hs = near[near.site_id.isin(have_sites)]
ax.scatter(hs.x_km, hs.y_km, s=55, color=AREA_COL["urban"], zorder=3,
           label="site with a declared neighbor")
for _, p in hs.iterrows():
    ax.plot([src.x_km, p.x_km], [src.y_km, p.y_km], color=AREA_COL["suburban"], lw=1, zorder=1)
ax.scatter([src.x_km], [src.y_km], s=120, marker="*", color=INK, zorder=5,
           label=f"source cell {row.source_cell}")
ax.scatter([tgt.x_km], [tgt.y_km], s=130, facecolors="none", edgecolors=ISSUE, linewidths=2.2,
           zorder=6, label=f"missing first-tier: {row.missing_target} ({row.distance_km:.2f} km)")
ax.plot([src.x_km, tgt.x_km], [src.y_km, tgt.y_km], color=ISSUE, lw=1.8, ls="--", zorder=4)
ax.set_aspect("equal")
ax.set_xlim(src.x_km - r, src.x_km + r)
ax.set_ylim(src.y_km - r, src.y_km + r)
ax.set_xlabel("km")
ax.set_ylabel("km")
ax.set_title("Missing first-tier neighbor: the closest site in the beam is not declared",
             loc="left", pad=10, fontsize=11.5)
ax.legend(frameon=False, loc="upper left", fontsize=9, bbox_to_anchor=(0, -0.09), ncol=2)
ax.grid(color=GRID, linewidth=0.6, zorder=0)
fig.tight_layout()
fig.savefig(IMG / "3_first_tier_example.png", dpi=150)
plt.close(fig)
print("charts saved")
