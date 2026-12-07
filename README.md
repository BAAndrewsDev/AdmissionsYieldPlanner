# Enrollment Projection Planner

Standalone Track B classroom application using Python, Gurobi, and Streamlit.

## Start the app

On this computer, double-click `run_app.bat`, then open
http://127.0.0.1:8501. This uses the local `.venv` created during setup.

For a new computer, open a terminal in this folder and run:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Use Python 3.14 (tested locally) and your own working Gurobi license. No API
key or online data access is needed to run the app. Dependencies are pinned
direct versions, not a full transitive lockfile. The development environment
here reuses existing system packages; a completely clean installation on
another device has not yet been tested. Other operating systems use their
equivalent virtual-environment Python path.

## Data and the real versus assumed distinction

`data/tuition_sources.json` records the official source, verification date,
scope, and four published 2026–27 annual tuition-and-mandatory-fee amounts:

| Residency | Base rate | Business Tier 4 |
|---|---:|---:|
| In-state | $15,014 | $21,254 |
| Out-of-state | $46,058 | $50,166 |

Source: https://www.colorado.edu/bursar/costs/undergraduate
Accessed November 14, 2026. These are incoming full-time fall/spring rates.
Resident figures are the student share after COF. One-time new student
fees, housing, books, and aid are excluded. The objective is a proxy for
annual student tuition-and-fee receipts, not total institutional revenue,
net revenue, or profit; it excludes COF receipts and operating expenses.

Mapping GA to Base and DA to Business is an assumption, not a verified
CU admissions rule. The interface supports using Base for both tiers.
All applicant counts, yield rates, capacities, composition targets, and
the assumption that every enrollee needs a bed are hypothetical. This is
not an individual admissions system or a statement of university policy.

`data/applicant_pools.csv` stores each group's original `total_applicants`
once (four rows). `data/tier_inputs.csv` stores yields and tuition for the
eight group-tier combinations, without repeated applicant counts.
The older `data/admissions_inputs.csv` is retained as a legacy snapshot and
is no longer read by the app. The waitlist target uses half-up rounding of
each group's pool once; a 10% target allows up to 1,500 waitlisted applicants. All rates and shares use fractions, not percentages
in the data files; the app shows yields as percentages.

Restored illustrative baseline: 3,000 in-state male, 3,750 in-state female,
3,750 out-of-state male, and 4,500 out-of-state female applicants (15,000
total). GA yields are 35%, 26%, 8%, and 6%, respectively; DA yields are
1.5 times those rates. Settings are 1,000 beds, 700 Direct Admit seats,
a 10% waitlist target, at least 55% in-state per tier, a 45-55% female band
per tier, and no minimum share per group (0%, off by default). The app reads
the original pools from `data/applicant_pools.csv`, rates from
`data/tier_inputs.csv`, and settings from `data/scenario_settings.json`.
These are the original small baseline inputs, not yields calculated from
the large synthetic dataset. The previously described 12,000-applicant
"even baseline" is not the default supplied in this branch.
This app's data folder contains the completed dataset used by the model.

## Model

Integer admits a[g,t] are chosen DA-first, then to maximize sum(tuition[g,t] * yield[g,t] * a[g,t]).
All applicants initially enter one pool per group. Define a nonnegative
integer GA consideration count q[g] = total_applicants[g] - DA_offers[g].
The optimization requires GA_offers[g] <= q[g]; nothing is reserved for the
waitlist. After solving, the waitlist is filled only from applicants not
offered: waitlisted[g] = min(target[g], q[g] - GA_offers[g]), and denied[g]
is the remainder. The waitlist therefore never holds applicants back from GA,
and GA_offers[g] + waitlisted[g] + denied[g] = q[g].
Consequently DA offers + GA offers + waitlisted + denied equals the original
pool. The GA consideration count is an output, not an independent input.
It includes everyone without a DA offer; GA offers, waitlist and denials
are the subsequent mutually exclusive outcomes. A DA offer that is declined
does not return to the GA pool in this single-round model.

DA-first priority: applicants move through Direct Admit consideration,
then General Admit consideration, then waitlist or denial, so the model
solves in two stages. Stage 1 maximizes expected DA enrollment,
sum(yield[g,DA] * a[g,DA]), subject to every constraint below. Stage 2
maximizes expected tuition-and-fee receipts while holding DA expected
enrollment at the Stage 1 level (constraint `da_priority`). GA therefore
receives only the overflow after DA is filled as far as the policies allow.
An independent check confirms the final plan keeps DA at that level. The
LP relaxation and the proportional benchmark use the same DA-first rule.

Stage 3 tie-break: within each residency, men and women pay the same tuition,
so many plans tie at the Stage 2 revenue and the solver would otherwise pick
an arbitrary extreme (for example, zeroing one gender in a tier). Stage 3
holds tuition revenue at the Stage 2 value (constraint `revenue_hold`) and
DA at the Stage 1 level, then minimizes, for each residency and tier, the
distance of the male/female expected enrollment split from the split of
their applicant pools. It never lowers revenue; an independent check confirms
the final plan keeps the Stage 2 tuition revenue. Other rules (female band,
in-state minimum, capacity, group minimum) are never relaxed by it.

Optional minimum group share (`minimum_group_share_per_tier`, default 0):
each group must make up at least this share of each tier's expected
enrollment, so expected[g,t] >= share * expected_total[t] for every group
in both DA and GA (constraints `group_min_{g}_{t}`). It scales with
capacity, ranges from 0 (off) to 0.25 (equal shares), and prevents a
group from being excluded from a tier. An empty tier still satisfies it.
All individual male/female admit variables already have lower bound zero.
Named non-negativity constraints additionally make these restrictions
explicit for every group/tier and male/female expected-enrollment total.
Independent result checks verify that GA consideration, GA allocations,
denials and male/female enrollment cannot be negative.
Expected total enrollment cannot exceed beds. Expected DA enrollment cannot
exceed program seats. Enforce in-state minimum and female lower/upper shares
on expected enrollment within each tier. Denied equals the remaining pool.
All rates are static. Actual enrollment may exceed capacity despite these
expected-value constraints. Scholarships, retention, and waitlist offers in
a second round are outside the model.

Zero enrollment satisfies share constraints. The optional minimum expected
enrollment setting permits meaningful infeasibility demonstrations and is
off by default. For an empty tier, shares are undefined and displayed blank.
IIS reports one conflicting subset, not necessarily a unique explanation.

LP capacity duals are continuous-model local sensitivities, not integer
shadow prices. Integer re-solves compare one-bed/one-seat changes and a
one-point in-state-target change. Expected Tuition Receipts per Offer reports
yield × annual tuition and fees, weighted by the current male/female applicant
mix. This is a per-offer receipt estimate before capacity and policy effects,
not a formal LP reduced cost or the optimized revenue change from adding an
applicant. It is separate from the integer re-solves. MIP objective-bound intervals
are shown for the re-solves.

The proportional benchmark uses common admission fractions across groups
within each tier, permits ±1 applicant rounding, and optimizes the DA/GA mix
subject to the same policies. This is a constrained reference policy, not
an empirical claim about current university practice. All reference results
come from live solves.

## Files and checks

- `admissions_model.py`: validation, integer optimization, independent
  feasibility checks, LP shadow prices for capacity and residency applicant
  pools, marginal re-solves, and benchmark.
- `app.py`: editable inputs, plan and exports, limits, saved scenario
  comparisons, capacity sweeps, model verification, and model explanations.
- `test_model.py`: independent enumeration, accounting, status, validation,
  monotonicity, and Streamlit interaction tests.

```powershell
.\.venv\Scripts\python.exe admissions_model.py
.\.venv\Scripts\python.exe -m unittest test_model -v
```

No admission plan is displayed when no feasible solution is available or
independent checks fail. Feasible time-limited results are labeled as
incumbents, not certified optima. Solves have a 20-second limit and request
0.01% relative MIP gap and use two threads. Comparisons of nonoptimal incumbents are not certified policy
effects; check the displayed statuses.

For the recorded demo, solve the default, reduce beds from 1,000 to 800,
raise the in-state minimum, and compare saved scenarios. Demonstrate a
minimum enrollment above bed capacity to show infeasibility handling.
Finalize the 3–5-page memo, 10–15-minute recording, and factual AI-use
statement separately before the Track B submission.

The Capacity sweep tab re-solves at 80%, 100%, and 120% of the selected
submitted bed or DA-seat capacity. Other inputs are fixed, and every solve
uses the same DA-first, revenue, and balancing stages as the main plan.
Statuses are shown for all scenarios; only certified results are plotted.
The separate Expected Tuition Receipts per Offer table is unchanged. A sweep
of DA seats need not increase revenue because DA enrollment has priority.

## Synthetic admissions dataset

[`data/synthetic_admissions_dataset_v2/`](data/synthetic_admissions_dataset_v2/README.md)
contains 75,000 explicitly synthetic applicants across five simulated cycles,
20 applicant-flow summaries, and yields for all eight group/tier combinations.
The original pool appears once per group; GA consideration is the remainder
after DA offers. The package includes assumptions and a seeded generator.
These are not historical CU admissions records or evidence of yield accuracy.

The app continues to use its baseline inputs by default. To solve a separate
synthetic scenario through the backend:

```python
import json
from pathlib import Path
import pandas as pd
from admissions_model import solve

folder = Path(__file__).resolve().parent / "data/synthetic_admissions_dataset_v2"
frame = pd.read_csv(folder / "synthetic_model_inputs.csv")
settings = json.loads((folder / "synthetic_scenario_settings.json").read_text())
result = solve(frame, settings)
```

Save this snippet as a Python file in the app folder. The four original
applicant pools are supplied through settings, not repeated on tier rows.
