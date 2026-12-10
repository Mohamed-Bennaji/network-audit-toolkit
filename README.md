# Network Data Automation Toolkit: Neighbor & PCI Audits in Python

> Automate the checks a radio team does by hand in Excel: missing neighbors, PCI conflicts and nearest-site searches. One script reads the OSS exports, runs every audit and writes an Excel report that engineers can act on and a summary managers can read.

![Network map](images/1_network_map.png)

## The business question

A mobile network has thousands of cells, and each one has a neighbor list and a PCI (Physical Cell ID). When a neighbor is missing, calls drop at handover. When two nearby cells share a PCI, phones cannot tell them apart. Engineers usually check this by hand, cluster by cluster, in Excel. That is slow, so audits happen rarely and errors pile up between them.

**Can the whole network be audited in seconds, with results ready to fix?**

This project rebuilds a set of tools I wrote as a RAN expert to audit a live network of about 81,000 LTE cells on 5 frequency layers. The data here is **synthetic** (operator data is confidential), but it has the same structure as real OSS exports: sites, cells and neighbor relations.

## Key results

| | |
|---|---|
| Network audited | **970 sites, 7,590 cells, 70,960 neighbor relations** (3 LTE layers) |
| Runtime, full audit | **~2 seconds** |
| Runtime at real-network scale | **75,900 cells and 716,681 relations in ~17 seconds** |
| Errors planted in the data | 310 (missing neighbors, PCI collisions and confusions) |
| Errors detected | **310 of 310**, and no false alarm on a clean relation |
| PCI review list | narrows 7,590 cells to **80 cells to check**, which contain all 40 wrong PCIs |
| Area type from site density | matches the planning zones for **99.9%** of sites |

## The audits

| Audit | What it checks | Why it matters |
|---|---|---|
| **Nearest sites & area type** | The 3 nearest sites of every site, the local inter-site distance (ISD), and an urban / suburban / rural label from it | Thresholds must adapt: 1 km is far in a city and close in the countryside |
| **Co-site neighbors** | Every cell has a relation to the other cells of its site on the same layer, and to the same sector on the other layers | These relations should always exist; a missing one is a clear drop risk |
| **Missing first-tier neighbor** | For each cell, the closest site inside its beam (azimuth ± 60°); on that site, the cell facing back. Is it declared? | The first site a user meets when leaving the cell must be a neighbor |
| **PCI collision** | A cell and one of its neighbors on the same layer use the same PCI | The phone cannot distinguish the two cells |
| **PCI confusion** | Two neighbors of the same cell share a PCI | Handover can go to the wrong cell |
| **PCI reuse distance** | Same PCI on the same layer closer than 3 × the local ISD | Interference and future confusions |
| **PCI root cause** | Counts how many PCI findings each cell appears in | One wrong PCI creates several conflicts: fix the cells at the top first |

![Findings by audit](images/2_findings_by_audit.png)

PCI problems concentrate in the urban core, where sites are close and every PCI is reused more often. Missing neighbors are spread across all areas.

### How the first-tier audit works

![First-tier example](images/3_first_tier_example.png)

The source cell (star) points south-east. Three sites in its beam are declared as neighbors, but the **closest** one, 1.44 km away, is not. This is the relation a user needs first when leaving the cell.

## How I checked the audits

The generator plants **310 errors** and saves them in an answer key (`data/truth_injected_errors.csv`). The audits never read that file; only the validation step does.

| Error type | Planted | Detected | Other findings |
|---|---|---|---|
| Missing co-site relation | 120 | 120 | 0 |
| Missing first-tier neighbor | 150 | 150 | 0 |
| PCI collision | 20 | 20 | 5 |
| PCI confusion | 20 | 20 | 50 |

The "other findings" are not false alarms. I traced each one: **all of them involve a cell whose PCI was changed**. A cell with a wrong PCI conflicts with all its neighbors, not only the one I targeted. That is exactly what happens on a real network, and it is why the **PCI root cause** sheet ranks cells by number of findings. The clean PCI plan, before errors were added, has no conflict at all.

Unit tests in `tests/` build a 3-site network by hand and check that each audit flags exactly the problem planted in it.

## The Excel report

`outputs/audit_report.xlsx` has one sheet per audit, so the results go straight to the people who fix them:

- **Summary**: findings per audit and area type, network size, runtime
- **Missing co-site / Missing first-tier**: source cell, target cell, layer, distance: ready to turn into a change request
- **PCI collision / confusion / reuse**: the cells involved, layer, PCI and distance
- **PCI root cause**: cells ranked by number of PCI findings
- **Nearest sites**: the 3 nearest sites of every site, ISD and area type

The same tables are saved as CSV files, ready for SQL or Power BI.

## Project structure

```
src/generate_network.py   synthetic network + planted errors (answer key)
src/audits.py             the audit functions (pandas + SciPy KD-tree)
src/run_audits.py         runs all audits, writes the Excel report, validates
src/make_charts.py        charts for this README
tests/test_audits.py      hand-built test cases (pytest)
data/                     sites, cells, neighbors (OSS-style exports) + answer key
outputs/                  audit_report.xlsx and CSV results
```

## Run it

```bash
pip install -r requirements.txt
python src/generate_network.py           # creates data/ (seed 7)
python src/run_audits.py                 # creates outputs/
python src/make_charts.py                # creates images/
python -m pytest tests                   # 5 tests

# real-network scale (about 76,000 cells)
python src/generate_network.py --scale 10 --out data_scale
python src/run_audits.py data_scale outputs_scale
```

## Methods

- **Nearest-site search**: SciPy `cKDTree` on site coordinates, so finding the neighbors of 9,700 sites takes milliseconds instead of a 9,700 × 9,700 distance table.
- **Co-site audit**: a self-join of the cell table on `site_id` gives every expected relation; a left join on the neighbor table with `indicator=True` returns the missing ones, without any loop.
- **Angles**: bearings and azimuths are compared with the smallest angle difference, so 350° and 10° are 20° apart, not 340°.
- **Adaptive thresholds**: the PCI reuse limit and the area type both come from the local inter-site distance, so one rule works in the city and in the countryside.

## What I would do on a live network

- Read the exports directly from the OSS (or a SQL database) on a schedule, and keep the history to see whether the backlog goes down.
- Add the vendor-specific relation attributes (handover allowed, blacklist) and check them.
- Feed the PCI root-cause list to a re-planning tool, then re-run the audit to confirm the fix.

---

**Tools:** Python (pandas, NumPy, SciPy), openpyxl, Matplotlib, pytest
**Author:** Mohamed Bennaji · [LinkedIn](https://www.linkedin.com/in/mohamed-bennaji) · [Portfolio](https://mohamed-bennaji.github.io)
