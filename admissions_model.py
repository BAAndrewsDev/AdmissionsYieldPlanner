"""Educational admissions allocation model; no individual admissions decisions."""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import json
import math

import gurobipy as gp
from gurobipy import GRB
import pandas as pd

ROOT = Path(__file__).resolve().parent
GROUPS = ("IM", "IF", "OM", "OF")
TIERS = ("GA", "DA")


def defaults():
    settings = json.loads((ROOT / "data/scenario_settings.json").read_text())
    pools = pd.read_csv(ROOT / "data/applicant_pools.csv")
    if len(pools) != 4 or set(pools.group) != set(GROUPS):
        raise ValueError("Applicant pools must contain each group exactly once.")
    settings["applicant_pools"] = dict(zip(pools.group, pools.total_applicants))
    return pd.read_csv(ROOT / "data/tier_inputs.csv"), settings


def validate(frame, settings):
    """Validate tier inputs and one original applicant pool per group."""
    data = frame.copy()
    needed = {"group", "tier", "yield_rate", "annual_tuition"}
    if not needed.issubset(data.columns):
        raise ValueError("Input table must contain " + ", ".join(sorted(needed)))
    if len(data) != 8 or set(zip(data.group, data.tier)) != {
            (g, t) for g in GROUPS for t in TIERS}:
        raise ValueError("Invalid request: Group and Tiers cannot be altered")
    if "applicants" in data.columns:
        raise ValueError("Use applicant_pools for original counts; tier rows must not repeat applicants.")
    for column in ("yield_rate", "annual_tuition"):
        data[column] = pd.to_numeric(data[column], errors="coerce")
        if not all(math.isfinite(float(v)) for v in data[column]):
            raise ValueError(f"{column} contains a missing or nonnumeric value.")
    if any((data.yield_rate < 0) | (data.yield_rate > 1)):
        raise ValueError("Yields must be fractions between 0 and 1.")
    if any(data.annual_tuition <= 0):
        raise ValueError("Annual tuition and fees must be positive.")
    p = deepcopy(settings)
    supplied_pools = p.get("applicant_pools", {})
    if not isinstance(supplied_pools, dict) or set(supplied_pools) != set(GROUPS):
        raise ValueError("applicant_pools must give one original count for IM, IF, OM, and OF.")
    pools = {}
    for g, raw in supplied_pools.items():
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{g} total_applicants must be a nonnegative whole number.") from None
        if not math.isfinite(value) or value < 0 or value % 1:
            raise ValueError(f"{g} total_applicants must be a nonnegative whole number.")
        pools[g] = int(value)
    p["applicant_pools"] = pools
    for key in ("beds", "program_seats"):
        value = float(p[key])
        if not math.isfinite(value) or value < 0 or value % 1:
            raise ValueError(f"{key} must be a nonnegative whole number.")
        p[key] = int(value)
    for key in ("waitlist_share", "minimum_in_state_share_per_tier",
                "female_share_lower_per_tier", "female_share_upper_per_tier"):
        value = float(p[key])
        if not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError(f"{key} must be a fraction between 0 and 1.")
        p[key] = value
    value = float(p.get("minimum_group_share_per_tier", 0))
    if not math.isfinite(value) or not 0 <= value <= 0.25:
        raise ValueError("minimum_group_share_per_tier must be a fraction between 0 and 0.25.")
    p["minimum_group_share_per_tier"] = value
    if p["female_share_lower_per_tier"] > p["female_share_upper_per_tier"]:
        raise ValueError("Female share lower bound exceeds the upper bound.")
    for key in ("minimum_expected_enrollment",):
        value = float(p.get(key, 0))
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{key} must be nonnegative.")
        p[key] = value
    indexed = data.set_index(["group", "tier"])
    wait = {g: int((Decimal(str(pools[g])) * Decimal(str(p["waitlist_share"])))
                   .quantize(Decimal("1"), rounding=ROUND_HALF_UP)) for g in GROUPS}
    return indexed, p, pools, wait


DA_PRIORITY_TOL = 1e-6


def revenue_tolerance(value):
    """Floating-point allowance when holding tuition revenue at its Stage 2 value."""
    return max(1e-6, 1e-9 * abs(value))


BALANCE_PAIRS = (("IM", "IF"), ("OM", "OF"))


def build(data, p, pools, wait, env, continuous=False, proportional=False,
          stage="revenue", da_target=None, revenue_floor=None):
    """Build one stage of the DA-first lexicographic model.

    stage="da": maximize expected Direct Admit enrollment (Stage 1).
    stage="revenue": maximize expected tuition-and-fee receipts (Stage 2);
    when da_target is given, DA expected enrollment must stay at that level.
    stage="balance": tie-break (Stage 3). With revenue held at revenue_floor and DA
    at da_target, split each residency's expected enrollment between men and women
    in proportion to their applicant pools, in each tier, as closely as the rules allow.
    """
    m = gp.Model("admissions", env=env)
    m.Params.TimeLimit = 20
    m.Params.MIPGap = 1e-4
    if stage == "da":
        # A loose first-stage gap can change the feasible set of every later stage.
        m.Params.MIPGap = 0
        m.Params.MIPGapAbs = 1e-7
    m.Params.Threads = 2
    m.Params.DualReductions = 0
    a = m.addVars(GROUPS, TIERS, lb=0, vtype=GRB.CONTINUOUS if continuous else GRB.INTEGER,
                  name="admit")
    kind = GRB.CONTINUOUS if continuous else GRB.INTEGER
    ga_pool = m.addVars(GROUPS, lb=0, vtype=kind, name="ga_consideration_pool")
    denied = m.addVars(GROUPS, lb=0, vtype=kind, name="denied")
    for g in GROUPS:
        m.addConstr(ga_pool[g] == pools[g] - a[g,"DA"], name=f"ga_pool_after_da_{g}")
        m.addConstr(a[g,"GA"] + wait[g] + denied[g] == ga_pool[g], name=f"ga_allocation_{g}")
        gender = "male" if g in ("IM", "OM") else "female"
        for t in TIERS:
            # Redundant with lb=0, but named explicitly for formulation review.
            m.addConstr(a[g,t] >= 0, name=f"nonnegative_{gender}_{g}_{t}")
    enrolled = {(g,t): float(data.loc[(g,t), "yield_rate"]) * a[g,t]
                for g in GROUPS for t in TIERS}
    total = gp.quicksum(enrolled.values())
    m.addConstr(total <= p["beds"], name="beds")
    m.addConstr(gp.quicksum(enrolled[g,"DA"] for g in GROUPS) <= p["program_seats"],
                name="program_seats")
    if p["minimum_expected_enrollment"] > 0:
        m.addConstr(total >= p["minimum_expected_enrollment"], name="enrollment_minimum")
    for t in TIERS:
        n = gp.quicksum(enrolled[g,t] for g in GROUPS)
        m.addConstr(enrolled["IM",t] + enrolled["IF",t] >=
                    p["minimum_in_state_share_per_tier"] * n, name=f"in_state_{t}")
        female = enrolled["IF",t] + enrolled["OF",t]
        male = enrolled["IM",t] + enrolled["OM",t]
        m.addConstr(male >= 0, name=f"nonnegative_male_enrollment_{t}")
        m.addConstr(female >= 0, name=f"nonnegative_female_enrollment_{t}")
        m.addConstr(female >= p["female_share_lower_per_tier"] * n, name=f"female_min_{t}")
        m.addConstr(female <= p["female_share_upper_per_tier"] * n, name=f"female_max_{t}")
        if p["minimum_group_share_per_tier"] > 0:
            # Every group must hold at least this share of the tier's expected enrollment.
            for g in GROUPS:
                m.addConstr(enrolled[g,t] >= p["minimum_group_share_per_tier"] * n,
                            name=f"group_min_{g}_{t}")
    da_enrolled = gp.quicksum(enrolled[g,"DA"] for g in GROUPS)
    if da_target is not None:
        m.addConstr(da_enrolled >= da_target - DA_PRIORITY_TOL, name="da_priority")
    if proportional:
        # Same admission fraction per tier across all available group pools,
        # allowing one applicant of rounding either way; DA/GA mix is optimized.
        frac = m.addVars(TIERS, lb=0, ub=1, name="common_admit_fraction")
        m.addConstr(frac.sum() <= 1)
        for g in GROUPS:
            for t in TIERS:
                target = (pools[g] - wait[g]) * frac[t]
                m.addConstr(a[g,t] >= target - 1)
                m.addConstr(a[g,t] <= target + 1)
    revenue = gp.quicksum(float(data.loc[(g,t),"annual_tuition"]) * enrolled[g,t]
                          for g in GROUPS for t in TIERS)
    if revenue_floor is not None:
        m.addConstr(revenue >= revenue_floor - revenue_tolerance(revenue_floor), name="revenue_hold")
    if stage == "da":
        m.setObjective(da_enrolled, GRB.MAXIMIZE)
    elif stage == "balance":
        deviation = []
        for male, female in BALANCE_PAIRS:
            total = pools[male] + pools[female]
            if total == 0:
                continue
            for t in TIERS:
                # Distance (in expected enrollees) from a pool-proportional male/female split.
                gap = (enrolled[male,t] * pools[female] - enrolled[female,t] * pools[male]) / total
                d = m.addVar(lb=0, name=f"balance_gap[{male},{female},{t}]")
                m.addConstr(d >= gap, name=f"balance_pos_{male}_{female}_{t}")
                m.addConstr(d >= -gap, name=f"balance_neg_{male}_{female}_{t}")
                deviation.append(d)
        m.setObjective(gp.quicksum(deviation), GRB.MINIMIZE)
    else:
        m.setObjective(revenue, GRB.MAXIMIZE)
    return m, a


def audit(data, p, pools, wait, counts, da_target=None):
    """Independent business-rule checks, using returned counts rather than solver slacks."""
    rows = []
    def check(name, actual, relation, bound, tol=1e-6):
        passed = actual <= bound + tol if relation == "<=" else actual >= bound - tol
        rows.append(dict(rule=name, actual=actual, relation=relation, bound=bound,
                         passed=bool(passed)))
    e = {(g,t): counts[g,t]*float(data.loc[(g,t),"yield_rate"])
         for g in GROUPS for t in TIERS}
    for g in GROUPS:
        check(f"{g} offers fit applicant pool", sum(counts[g,t] for t in TIERS), "<=", pools[g]-wait[g])
        ga_pool = pools[g] - counts[g,"DA"]
        check(f"{g} GA consideration pool nonnegative", ga_pool, ">=", 0)
        check(f"{g} GA offers fit GA consideration pool", counts[g,"GA"]+wait[g], "<=", ga_pool)
        check(f"{g} applicants not offered nonnegative", ga_pool-counts[g,"GA"]-wait[g], ">=", 0)
        for t in TIERS:
            check(f"{g}/{t} nonnegative", counts[g,t], ">=", 0)
            check(f"{g}/{t} integer error", abs(counts[g,t]-round(counts[g,t])), "<=", 1e-6)
    check("Beds", sum(e.values()), "<=", p["beds"])
    check("Program seats", sum(e[g,"DA"] for g in GROUPS), "<=", p["program_seats"])
    check("Minimum expected enrollment", sum(e.values()), ">=", p["minimum_expected_enrollment"])
    if da_target is not None:
        check("DA-first: DA expected enrollment at Stage 1 maximum",
              sum(e[g,"DA"] for g in GROUPS), ">=", da_target, tol=1e-5)
    for t in TIERS:
        n = sum(e[g,t] for g in GROUPS)
        check(f"{t} male expected enrollment nonnegative", e["IM",t]+e["OM",t], ">=", 0)
        check(f"{t} female expected enrollment nonnegative", e["IF",t]+e["OF",t], ">=", 0)
        check(f"{t} in-state", e["IM",t]+e["IF",t], ">=", p["minimum_in_state_share_per_tier"]*n)
        check(f"{t} female lower", e["IF",t]+e["OF",t], ">=", p["female_share_lower_per_tier"]*n)
        check(f"{t} female upper", e["IF",t]+e["OF",t], "<=", p["female_share_upper_per_tier"]*n)
        if p["minimum_group_share_per_tier"] > 0:
            for g in GROUPS:
                check(f"{g}/{t} minimum group share", e[g,t], ">=", p["minimum_group_share_per_tier"]*n)
    return pd.DataFrame(rows)


STATUS = {GRB.OPTIMAL:"Optimal", GRB.INFEASIBLE:"Infeasible",
          GRB.TIME_LIMIT:"Time limit", GRB.INTERRUPTED:"Interrupted"}


def da_level(data, counts):
    """Expected DA enrollment from rounded integer offers."""
    return sum(float(data.loc[(g,"DA"),"yield_rate"]) * round(counts[g,"DA"]) for g in GROUPS)


def solve(frame, settings, diagnostics=True):
    data,p,pools,wait_target = validate(frame, settings)
    # The waitlist is a buffer filled from applicants left over after DA and GA offers,
    # so nothing is reserved for it inside the optimization.
    wait = {g: 0 for g in GROUPS}
    result = dict(ok=False, status="", optimal=False, conflicts=[], warnings=[])
    with gp.Env(empty=True) as env:
        env.setParam("OutputFlag", 0)
        env.start()
        # Stage 1: fill Direct Admit first (maximize expected DA enrollment).
        with build(data,p,pools,wait,env,stage="da")[0] as s1:
            s1.optimize()
            result.update(status=STATUS.get(s1.Status,str(s1.Status)),
                          stage1_optimal=s1.Status==GRB.OPTIMAL, runtime=s1.Runtime)
            if s1.SolCount:
                result["da_upper_bound"]=s1.ObjBound
            if not s1.SolCount:
                if s1.Status==GRB.INFEASIBLE:
                    s1.computeIIS()
                    result["conflicts"]=[c.ConstrName for c in s1.getConstrs() if c.IISConstr]
                return result
            da_target=da_level(data,{(g,t):s1.getVarByName(f"admit[{g},{t}]").X
                                     for g in GROUPS for t in TIERS})
        result["da_target"]=da_target
        if not result["stage1_optimal"]:
            result["warnings"].append("Stage 1 (DA fill) stopped before proving optimality; the DA level held in Stage 2 is the best found, not a certified maximum.")
        # Stage 2: maximize revenue while holding DA enrollment at the Stage 1 level.
        with build(data,p,pools,wait,env,da_target=da_target)[0] as m:
            # Variables are retrieved by name so the model's lifetime is explicit.
            m.optimize()
            result.update(status=STATUS.get(m.Status,str(m.Status)),
                optimal=m.Status==GRB.OPTIMAL and result["stage1_optimal"],
                runtime=result["runtime"]+m.Runtime)
            if not m.SolCount:
                if m.Status==GRB.INFEASIBLE:
                    m.computeIIS()
                    result["conflicts"]=[c.ConstrName for c in m.getConstrs() if c.IISConstr]
                return result
            counts={(g,t):m.getVarByName(f"admit[{g},{t}]").X for g in GROUPS for t in TIERS}
            # Stage 3: among plans with this tuition revenue and DA level, choose the most
            # pool-proportional male/female split. Revenue cannot fall; it only breaks ties.
            stage2_revenue=sum(float(data.loc[(g,t),"annual_tuition"])*float(data.loc[(g,t),"yield_rate"])
                               *round(counts[g,t]) for g in GROUPS for t in TIERS)
            result["stage2_revenue"]=stage2_revenue
            with build(data,p,pools,wait,env,stage="balance",da_target=da_target,
                       revenue_floor=stage2_revenue)[0] as s3:
                s3.update()
                for (g,t),value in counts.items():
                    s3.getVarByName(f"admit[{g},{t}]").Start=round(value)
                s3.optimize()
                result["runtime"]+=s3.Runtime
                result["stage3_optimal"]=s3.Status==GRB.OPTIMAL
                if s3.SolCount:
                    counts={(g,t):s3.getVarByName(f"admit[{g},{t}]").X for g in GROUPS for t in TIERS}
                    result["balance_deviation"]=s3.ObjVal
                else:
                    result["warnings"].append("The Stage 3 tie-break found no solution; the Stage 2 plan is shown unchanged.")
            if not result["stage3_optimal"] and "balance_deviation" in result:
                result["warnings"].append("The Stage 3 tie-break stopped before proving the most balanced split; the plan must still preserve Stage 2 revenue within numerical tolerance.")
            checks=audit(data,p,pools,wait,counts,da_target)
            final_revenue=sum(float(data.loc[(g,t),"annual_tuition"])*float(data.loc[(g,t),"yield_rate"])
                              *round(counts[g,t]) for g in GROUPS for t in TIERS)
            checks.loc[len(checks)]=dict(rule="Stage 3 tie-break keeps the Stage 2 tuition revenue",
                actual=final_revenue,relation=">=",bound=stage2_revenue,
                passed=final_revenue>=stage2_revenue-revenue_tolerance(stage2_revenue)-1e-6)
            if not checks.passed.all():
                result.update(status="Solution failed independent feasibility checks", checks=checks)
                return result
            plan=[]; detail=[]
            for g in GROUPS:
                for t in TIERS:
                    admitted=int(round(counts[g,t])); rate=float(data.loc[(g,t),"yield_rate"])
                    tuition=float(data.loc[(g,t),"annual_tuition"])
                    detail.append(dict(group=g,tier=t,admitted=admitted,yield_rate=rate,
                        expected_enrolled=admitted*rate,annual_tuition_and_fees=tuition,
                        expected_receipts=admitted*rate*tuition))
                not_offered=pools[g]-int(round(sum(counts[g,t] for t in TIERS)))
                waitlisted=min(wait_target[g],not_offered)
                plan.append(dict(group=g,total_applicants=pools[g],
                    da_offers=int(round(counts[g,"DA"])),
                    ga_consideration_pool=pools[g]-int(round(counts[g,"DA"])),
                    ga_offers=int(round(counts[g,"GA"])),
                    waitlisted=waitlisted,denied=not_offered-waitlisted))
                # Independent checks that the waitlist only uses leftover applicants.
                checks.loc[len(checks)]=dict(rule=f"{g} waitlist within target",actual=waitlisted,
                    relation="<=",bound=wait_target[g],passed=waitlisted<=wait_target[g])
                checks.loc[len(checks)]=dict(rule=f"{g} waitlist only from applicants not offered",actual=waitlisted,
                    relation="<=",bound=not_offered,passed=0<=waitlisted<=not_offered)
            detail=pd.DataFrame(detail)
            by_tier=[]
            for t in TIERS:
                selected=detail[detail.tier==t];n=selected.expected_enrolled.sum()
                by_tier.append(dict(tier=t,expected_enrolled=n,
                    in_state_share=selected[selected.group.isin(["IM","IF"])].expected_enrolled.sum()/n if n else None,
                    female_share=selected[selected.group.isin(["IF","OF"])].expected_enrolled.sum()/n if n else None))
            result.update(ok=True,plan=pd.DataFrame(plan),detail=detail,checks=checks,
                composition=pd.DataFrame(by_tier),revenue=float(detail.expected_receipts.sum()),
                expected_enrollment=float(detail.expected_enrolled.sum()),
                da_enrollment=float(detail[detail.tier=="DA"].expected_enrolled.sum()),
                mip_gap=m.MIPGap,objective_upper_bound=m.ObjBound)
        if result["expected_enrollment"] < 1e-8:
            result["warnings"].append("The optimum admits nobody. Composition constraints allow an empty class; review inputs or set a minimum enrollment.")
        if diagnostics:
            # LP relaxation of the Stage 2 model (same DA level), so it bounds Stage 2 revenue.
            with build(data,p,pools,wait,env,continuous=True,da_target=da_target)[0] as lp:
                lp.optimize()
                if lp.Status==GRB.OPTIMAL:
                    result["lp_bound"]=lp.ObjVal
                    result["lp_gap_pct"]=100*(lp.ObjVal-result["revenue"])/max(1,abs(lp.ObjVal))
                    result["capacity_duals"]=pd.DataFrame([
                        dict(capacity=name,lp_marginal_receipts=lp.getConstrByName(name).Pi,
                             slack=lp.getConstrByName(name).Slack) for name in ("beds","program_seats")])
            changes=[]
            for key in ("beds","program_seats","minimum_in_state_share_per_tier"):
                q=deepcopy(p);q[key]+= .01 if key.startswith("minimum") else 1
                if key.startswith("minimum") and q[key] > 1:
                    continue
                other=solve(frame,q,diagnostics=False)
                bounds_valid=(result["stage1_optimal"] and other.get("stage1_optimal",False)
                              and other["ok"])
                changes.append(dict(change=("In-state minimum +1 percentage point" if key.startswith("minimum") else key+" +1"),
                    status=other["status"],delta_receipts=other.get("revenue",float("nan"))-result["revenue"],
                    delta_lower_bound=other["revenue"]-result["objective_upper_bound"] if bounds_valid else float("nan"),
                    delta_upper_bound=other["objective_upper_bound"]-result["revenue"] if bounds_valid else float("nan"),
                    bounds_valid=bounds_valid,optimal=other["optimal"]))
            offer_receipts=[]
            for label,groups,tier in (
                    ("In-state DA offer",("IM","IF"),"DA"),
                    ("In-state GA offer",("IM","IF"),"GA"),
                    ("Out-of-state DA offer",("OM","OF"),"DA"),
                    ("Out-of-state GA offer",("OM","OF"),"GA")):
                total_pool=sum(pools[g] for g in groups)
                weights={g:(pools[g]/total_pool if total_pool else 1/len(groups)) for g in groups}
                expected_receipts_per_offer=sum(weights[g]*float(data.loc[(g,tier),"yield_rate"])
                    *float(data.loc[(g,tier),"annual_tuition"]) for g in groups)
                offer_receipts.append(dict(offer_category=label,
                    expected_receipts_per_offer=expected_receipts_per_offer))
            result["discrete_changes"]=pd.DataFrame(changes)
            result["offer_receipts"]=pd.DataFrame(offer_receipts)
            result["applicant_evaluation_version"]=3
            # Benchmark follows the same DA-first rule within the proportional policy.
            with build(data,p,pools,wait,env,proportional=True,stage="da")[0] as b1:
                b1.optimize()
                ok1=b1.Status==GRB.OPTIMAL
                b1_status=STATUS.get(b1.Status,str(b1.Status))
                if ok1:
                    bench_target=da_level(data,{(g,t):b1.getVarByName(f"admit[{g},{t}]").X
                                                for g in GROUPS for t in TIERS})
            result["benchmark_status"]="Optimal" if ok1 else b1_status
            if ok1:
                with build(data,p,pools,wait,env,proportional=True,da_target=bench_target)[0] as base:
                    base.optimize()
                    result["benchmark_status"]="Optimal" if base.Status==GRB.OPTIMAL else str(base.Status)
                    if base.Status==GRB.OPTIMAL:
                        result["benchmark_revenue"]=base.ObjVal
                        result["benchmark_da_enrollment"]=bench_target
    return result


if __name__=="__main__":
    frame,settings=defaults();r=solve(frame,settings)
    print(r["status"])
    if r["ok"]:
        print(r["plan"].to_string(index=False))
        print(f"Expected annual tuition-and-fee receipts: ${r['revenue']:,.2f}")
        print(f"Expected enrolled: {r['expected_enrollment']:.2f}")
    else: print(r["conflicts"])
