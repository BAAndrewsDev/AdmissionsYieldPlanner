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
These small baseline inputs define the default 15,000-applicant scenario;
the applicant counts and yields are illustrative assumptions, not estimates
from historical applicant records. All inputs needed to run this scenario
are included in the repository. No large applicant-level dataset is required.

## Model

### Why these assumed inputs are used

The proposal's counts and yield rates are classroom scenario inputs. They
have not been calibrated to CU admissions records. Their usefulness is in
creating a constrained planning problem and testing how decisions respond,
rather than predicting a university's actual admissions outcomes.

| Input | Basis and experimental purpose |
|---|---|
| 15,000 applicants split 3,000 / 3,750 / 3,750 / 4,500 | Illustrative proposal mix with unequal group sizes. Counting each pool once avoids double counting DA-to-GA consideration. The larger pool gives the model choices under limited capacity. |
| GA yields 35%, 26%, 8%, 6% | Proposal assumptions representing different enrollment responses. The lower out-of-state yields create an illustrative tradeoff between offers needed and higher tuition per enrollee. The ordering and gender differences are unverified, not claims about real applicants. |
| DA yields 1.5 times GA yields | Assumed stronger response to a DA offer. This is a hypothesis to test by comparing equal DA/GA yields and alternative multipliers; all yields must remain between 0 and 1. |
| 1,000 beds and 700 DA seats | Agreed team defaults creating shared enrollment capacity and a smaller DA capacity. Beds apply to all expected enrollees in this simplified model. |
| 55% minimum in-state and 45–55% female share in each tier | Illustrative policy targets that constrain the revenue-maximizing mix; they are not verified institutional requirements. |
| 10% waitlist target | Illustrative post-solve classification of remaining applicants. It does not reserve applicants or protect against over-enrollment. |
| Optional group minimum, default 0% | Allows experiments on representation versus revenue without imposing an additional group requirement in the baseline. |
| Tuition and fees | Published amounts documented in `data/tuition_sources.json`; the DA-to-Business and GA-to-Base mapping is an assumption. |

All yields lie within valid probability bounds, and the defaults produce
feasible, binding capacity constraints. This establishes a useful numerical
example, not empirical evidence that the assumptions describe CU.

For the numerical experiments, compare the baseline with 800 and 1,200
beds, a 65% in-state minimum, and DA yields equal to GA yields. Change one
input at a time; save each scenario and report offers, expected enrollment,
DA enrollment, revenue, and solver status. Use the proportional benchmark
to examine the effect of allowing group-specific offer rates. Interpret
results as conditional on the assumed yields and tuition mapping. Larger
input files would not make these assumptions more accurate.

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
uses two priority stages followed by a balancing stage. Stage 1 maximizes expected DA enrollment,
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
their applicant pools. An independent check confirms the final revenue is
at least the Stage 2 value within a numerical allowance of max($0.000001,
0.000000001 × Stage 2 revenue). Revenue can improve within Stage 2's
optimization gap; the balancing stage does not establish a new revenue optimum.
Other rules (female band,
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
are shown for the re-solves only when both runs certify their DA-first
stage and return independently checked feasible plans. Otherwise the interval
is unavailable. These intervals bound the revenue difference at the certified
DA targets; they do not account for yield uncertainty or actual enrollment risk.

The proportional benchmark uses common admission fractions across groups
within each tier, permits ±1 applicant rounding, and optimizes the DA/GA mix
subject to the same policies. This is a constrained reference policy, not
an empirical claim about current university practice. All reference results
come from live solves.

## Files and checks

- `admissions_model.py`: validation, integer optimization, independent
  feasibility checks, LP capacity duals, marginal re-solves, and benchmark.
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
two threads. Stage 1 (including the benchmark's DA stage) requests zero
relative MIP gap and an absolute gap of 0.0000001 expected students.
Stages 2 and 3 request a 0.01% relative gap. Numerical feasibility tolerances
still apply; DA preservation allows 0.000001 expected students. If Stage 1
times out, its DA target is explicitly labeled uncertified and revenue-change
intervals are withheld. Comparisons of nonoptimal incumbents are not certified
policy effects; check the displayed statuses.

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

## Included data files

| File | Purpose |
|---|---|
| `data/applicant_pools.csv` | Four original group counts totaling 15,000 applicants. |
| `data/tier_inputs.csv` | Eight group-tier rows with assumed yields and annual tuition-and-fee amounts. |
| `data/scenario_settings.json` | Default capacities, policy targets, and assumption metadata. |
| `data/tuition_sources.json` | Published tuition source and scope; documentation rather than a live data feed. |
| `data/admissions_inputs.csv` | Legacy snapshot; not loaded by the app. |

The previously proposed 75,000-record synthetic dataset is not included in
this branch or used by the application. Experiments use the included
aggregate inputs, with scenario changes entered through the app's controls.
