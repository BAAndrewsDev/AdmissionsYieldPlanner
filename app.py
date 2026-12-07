"""Streamlit interface for the educational admissions planning model."""
from copy import deepcopy
import json
import pandas as pd
import streamlit as st
import gurobipy as gp
import importlib
import admissions_model
# Reload the model on every run so a code update takes effect even if an older
# app process is still running (Streamlit only auto-reloads app.py itself).
admissions_model = importlib.reload(admissions_model)
from admissions_model import defaults, solve, GROUPS

GROUP_LABELS={"IM":"In-State Male (IM)","IF":"In-State Female (IF)",
              "OM":"Out-of-State Male (OM)","OF":"Out-of-State Female (OF)"}
TIER_LABELS={"DA":"Direct Admit (DA)","GA":"General Admit (GA)"}

def explain_infeasibility(conflicts, settings):
    if ("beds" in conflicts and "enrollment_minimum" in conflicts
            and settings["minimum_expected_enrollment"] > settings["beds"]):
        return (f"Minimum expected enrollment ({settings['minimum_expected_enrollment']:,.0f}) "
                f"exceeds bed capacity ({settings['beds']:,}). Lower the minimum expected "
                "enrollment or increase the number of beds.")

    names = {
        "beds": "total bed capacity",
        "program_seats": "Direct Admit seat capacity",
        "enrollment_minimum": "minimum expected enrollment",
        "da_priority": "Direct Admit priority (DA enrollment held at its Stage 1 maximum)",
    }
    for tier in ("GA", "DA"):
        names[f"in_state_{tier}"] = f"minimum in-state share for {tier}"
        for group, description in {"IM": "in-state male", "IF": "in-state female",
                                   "OM": "out-of-state male", "OF": "out-of-state female"}.items():
            names[f"group_min_{group}_{tier}"] = f"minimum share for {description} applicants in {tier}"
        names[f"female_min_{tier}"] = f"female-share lower bound for {tier}"
        names[f"female_max_{tier}"] = f"female-share upper bound for {tier}"
    for group, description in {
        "IM": "in-state male", "IF": "in-state female",
        "OM": "out-of-state male", "OF": "out-of-state female",
    }.items():
        names[f"ga_pool_after_da_{group}"] = f"GA consideration pool after Direct Admit offers for {description} applicants"
        names[f"ga_allocation_{group}"] = f"GA offers within the GA consideration pool for {description} applicants"
    implicated = [names.get(name, name) for name in conflicts]
    if implicated:
        return ("These input rules conflict in the solver's reported IIS (one conflicting subset): "
                + "; ".join(implicated)
                + ". Review the corresponding capacity, minimum enrollment, and composition settings.")
    return ("The current applicant pools, capacity limits, and composition targets "
            "cannot all be satisfied together. Review those inputs, especially the minimum expected "
            "enrollment and tier share targets.")

st.set_page_config(page_title="Enrollment Projection Planner", layout="wide")
st.title("Enrollment Projection Planner")
st.write("Choose an aggregate admissions plan that maximizes expected annual tuition revenue (tuition and fees) under capacity and composition targets.")
st.caption("Educational scenario, not CU Boulder's actual admissions process. Applicant counts, yields, capacities, and targets are assumptions. No individual applicant decisions are made.")
data, initial = defaults()
# The compact tier input file stores group codes; derive residency for the UI's
# tuition editor and tuition lookup from the fixed four-group definition.
data["residency"] = data["group"].map({
    "IM": "in_state", "IF": "in_state",
    "OM": "out_of_state", "OF": "out_of_state",
})
# A running browser may still hold results from the old repeated-pool schema.
if "last" in st.session_state:
    previous_result = st.session_state["last"][0]
    if previous_result.get("ok") and ("ga_consideration_pool" not in previous_result["plan"]
                                      or "da_target" not in previous_result
                                      or previous_result.get("applicant_evaluation_version") != 3):
        st.session_state.pop("last", None)
        st.session_state.pop("sweep", None)
        st.session_state.pop("saved", None)
        st.info("The model has been updated since your last solve. Please solve again with the updated inputs.")

with st.sidebar:
    st.subheader("Scenario Name")
    label=st.text_input("Scenario name",value="Default planning scenario",label_visibility="collapsed")
    st.subheader("Capacity Settings")
    p=deepcopy(initial)
    p["beds"]=st.number_input("Beds",min_value=0,value=int(initial["beds"]),step=50)
    p["program_seats"]=st.number_input("Direct Admit program seats",min_value=0,value=int(initial["program_seats"]),step=50)
    st.subheader("Policy Settings")
    p["waitlist_share"]=st.slider("Waitlist target (%)",0,100,round(initial["waitlist_share"]*100),
        help="Up to this share of each group's applicants is waitlisted, drawn only from applicants left over after DA and GA offers. It never holds applicants back from GA.")/100
    p["minimum_in_state_share_per_tier"]=st.slider("Minimum in-state share per tier (%)",0,100,round(initial["minimum_in_state_share_per_tier"]*100))/100
    band=st.slider("Female share band per tier (%)",0,100,(round(initial["female_share_lower_per_tier"]*100),round(initial["female_share_upper_per_tier"]*100)))
    p["female_share_lower_per_tier"],p["female_share_upper_per_tier"]=[v/100 for v in band]
    p["minimum_group_share_per_tier"]=st.slider("Minimum share per group per tier (%)",0,25,round(initial.get("minimum_group_share_per_tier",0)*100),
        help="Each group (IM, IF, OM, OF) must make up at least this share of DA and of GA expected enrollment. 0 turns it off; 25 forces equal shares.")/100
    p["minimum_expected_enrollment"]=st.number_input("Minimum expected enrollment (optional)",min_value=0.,value=float(initial.get("minimum_expected_enrollment",0)),step=50.)
    st.caption("Composition targets apply to expected enrollment within each tier. Zero students satisfy share constraints. Set a minimum if an empty class is unacceptable.")
    submitted = st.button("Solve admissions plan", type="primary")
    if st.button("Reset inputs and results"):
        st.session_state.clear()
        st.rerun()

input_tab, results_tab, verification_tab = st.tabs(["Applicant and yield inputs", "Results", "Verification"])
left=input_tab.container()
with left:
    st.subheader("Applicants")
    st.caption("Enter each group's total applicants once. Everyone is first considered for Direct Admit. Those without a DA offer form the GA consideration pool, which the solver calculates. Edit yield rates in the table below.")
    in_state_col,out_state_col=st.columns(2)
    with in_state_col:
        st.markdown("**In State**")
        male_col,female_col=st.columns(2)
        in_state_male=male_col.number_input("Male applicants",min_value=0,value=int(initial["applicant_pools"]["IM"]),step=1,key="applicants_IM")
        in_state_female=female_col.number_input("Female applicants",min_value=0,value=int(initial["applicant_pools"]["IF"]),step=1,key="applicants_IF")
    with out_state_col:
        st.markdown("**Out of State**")
        male_col,female_col=st.columns(2)
        out_state_male=male_col.number_input("Male applicants",min_value=0,value=int(initial["applicant_pools"]["OM"]),step=1,key="applicants_OM")
        out_state_female=female_col.number_input("Female applicants",min_value=0,value=int(initial["applicant_pools"]["OF"]),step=1,key="applicants_OF")
    st.markdown(f"**Total Applicant Pool: {in_state_male+in_state_female+out_state_male+out_state_female:,}**")
    applicant_counts={"IM":in_state_male,"IF":in_state_female,
                      "OM":out_state_male,"OF":out_state_female}
    st.subheader("Yield Rates")
    st.caption("The expected share of admitted applicants who accept an offer and enroll. Enter a percentage, such as 35 for 35%. Click into the table's cells to adjust yield rates as needed.")
    # Shown and entered as percentages; converted back to fractions before solving.
    yield_display=data[["tier","group","yield_rate"]].copy()
    yield_display["group"]=yield_display["group"].map(GROUP_LABELS)
    yield_display["tier"]=yield_display["tier"].map(TIER_LABELS)
    yield_display["yield_rate"]=(yield_display["yield_rate"]*100).round(4)
    edited_yields=st.data_editor(yield_display,
        disabled=["tier","group"], hide_index=True, width="stretch",
        column_config={"tier":st.column_config.TextColumn("Admission Tier"),
                       "group":st.column_config.TextColumn("Group"),
                       "yield_rate":st.column_config.NumberColumn("Yield Rate",min_value=0.,max_value=100.,step=.5,format="%.1f%%")})
    st.subheader("Annual Tuition and Fees")
    st.caption("GA uses Base; DA uses Business/Tier 4. That admission-to-program mapping is a model assumption. Resident figures are the student share after COF; fees are included. Housing, room and board, aid, and COF funding are excluded from tuition revenue.")
    rates=[]
    for residency,res_label in [("in_state","In-state"),("out_of_state","Out-of-state")]:
        cols=st.columns(2)
        for col,tier in zip(cols,["GA","DA"]):
            default=int(data[(data.residency==residency)&(data.tier==tier)].annual_tuition.iloc[0])
            col.markdown(f"{res_label} {tier} annual USD")
            currency_col,input_col=col.columns([0.1,0.9],vertical_alignment="bottom")
            currency_col.markdown("$")
            value=input_col.number_input(f"{res_label} {tier} annual USD",min_value=1,value=default,step=100,format="%d",label_visibility="collapsed")
            rates.append((residency,tier,value))
    same_rates=st.checkbox("Use base tuition for both admission tiers",value=False)
    st.caption("Edited amounts are scenario overrides; the published source values remain in the data files.")
input_tab.link_button("CU Boulder 2026–27 source", "https://www.colorado.edu/bursar/costs/undergraduate")
if submitted:
    st.session_state.pop("solve_error", None)
    try:
        frame=data.copy()
        p["applicant_pools"]=dict(applicant_counts)
        frame["yield_rate"]=edited_yields.yield_rate.to_numpy(dtype=float)/100
        rate_map={(res,t):v for res,t,v in rates}
        frame["annual_tuition"]=[rate_map[(row.residency,"GA" if same_rates else row.tier)] for row in frame.itertuples()]
        with st.spinner("Solving Gurobi model and checking the plan…"):
            r=solve(frame,p)
        st.session_state["last"]=(r,frame,p,label)
        st.session_state.pop("sweep",None)
    except (ValueError,KeyError,TypeError,gp.GurobiError) as exc:
        st.session_state.pop("last",None)
        if str(exc) == "Invalid request: Group and Tiers cannot be altered":
            st.session_state["solve_error"] = "Invalid request: Group and Tiers cannot be altered"
        else:
            st.session_state["solve_error"] = f"Could not solve: {exc}"

results = results_tab.container()
verification = verification_tab.container()
if st.session_state.get("solve_error"):
    status_col,objective_col=results.columns(2)
    with status_col:
        st.subheader("Solver Status")
        st.error("Solver error")
        st.error(st.session_state["solve_error"])
    with objective_col:
        st.subheader("Objective Value")
        st.info("Unavailable because the scenario did not produce a feasible plan.")
if "last" not in st.session_state:
    if not st.session_state.get("solve_error"):
        results.info("Set your inputs and select Solve admissions plan. No results are precomputed.")
        verification.info("Set your inputs and select Solve admissions plan. Verification appears after a solve.")
    st.stop()
r,frame,p,label=st.session_state["last"]
status_col,objective_col=results.columns(2)
with status_col:
    st.subheader("Solver Status")
    if not r["ok"]:
        st.error("Infeasible" if r["status"] == "Infeasible" else r["status"])
    elif r["optimal"]:
        st.success("Optimal within solver tolerances")
    else:
        st.warning(f"Feasible incumbent; the DA-first/revenue optimum is not certified. Stage 2 status: {r['status']}; Stage 2 gap {r['mip_gap']:.2%}.")
with objective_col:
    st.subheader("Objective Value")
    if r["ok"]:
        st.metric("Expected Tuition Revenue",f"${r['revenue']:,.2f}")
        if "da_target" in r:
            st.caption(f"DA-first: Stage 1 found {r['da_target']:,.3f} expected DA enrollees. Stage 2 maximizes tuition revenue while preserving that DA level. Stage 3 seeks a pool-proportional male/female split while preserving Stage 2 revenue within numerical tolerance; revenue can improve within the Stage 2 optimization gap.")
    else:
        st.info("Unavailable because no feasible plan was found.")
if not r["ok"]:
    if r["status"] == "Infeasible":
        results.error("No recommended plan is available. " + explain_infeasibility(r["conflicts"],p))
    else:
        results.error("No recommended plan is available because the solver did not return a feasible plan.")
    results.subheader(f"Results for {label}")
    results.caption("Results use the last submitted inputs. Submit again after editing the inputs.")
    verification.info("Verification is available only for a feasible plan. See the Results tab for why this scenario has none.")
    st.stop()
results.subheader(f"Results for {label}")
results.caption("Results use the last submitted inputs. Submit again after editing the inputs.")
for warning in r["warnings"]:results.warning(warning)
cols=results.columns(3)
cols[0].metric("Expected enrollment (average) / beds",f"{r['expected_enrollment']:,.1f} / {p['beds']:,}")
cols[1].metric("DA expected enrollment (average) / seats",f"{r['da_enrollment']:,.1f} / {p['program_seats']:,}")
cols[2].metric("Total Applicant Pool",f"{sum(p['applicant_pools'].values()):,.0f}")
plan_tab,compare_tab,sweep_tab,about_tab=results.tabs(["Admissions plan","Compare scenarios","Capacity sweep","Model and assumptions"])
with plan_tab:
    st.subheader("Number of Admits by Group/Tier")
    plan_display=r["plan"].copy()
    plan_display["group"]=plan_display["group"].map(GROUP_LABELS)
    st.dataframe(plan_display,hide_index=True,width="stretch",column_config={
        "group":"Group","total_applicants":"Total Applicants","da_offers":"Direct Admit Offers",
        "ga_consideration_pool":"General Admit Consideration Pool","ga_offers":"General Admit Offers",
        "waitlisted":"Waitlisted","denied":"Denied"})
    st.caption("GA consideration pool overlaps the original pool. Do not add it to total applicants. DA offers + GA offers + waitlisted + denied = total applicants.")

    st.subheader("Expected Yield")
    st.caption("Offers are whole applicants. Expected enrollment is offers × yield rate, an average that is usually fractional. Tuition revenue uses these averages.")
    group_labels=GROUP_LABELS
    for tier,tier_label in (("DA","Direct Admits"),("GA","General Admits")):
        st.markdown(f"#### {tier_label}")
        tier_detail=r["detail"][r["detail"].tier==tier].set_index("group")
        receipt_columns=st.columns(4)
        for col,group in zip(receipt_columns,("IM","IF","OM","OF")):
            row=tier_detail.loc[group]
            col.metric(f"{group_labels[group]} — Tuition Revenue",f"${row.expected_receipts:,.2f}")
            col.caption(f"Expected enrollment (average): {row.expected_enrolled:,.1f}")

    st.markdown("**Calculation Details**")
    detail_display=r["detail"].copy()
    detail_display["group"]=detail_display["group"].map(GROUP_LABELS)
    detail_display["tier"]=detail_display["tier"].map(TIER_LABELS)
    detail_display=detail_display.rename(columns={
        "group":"Group","tier":"Admission Tier","admitted":"Offers",
        "yield_rate":"Yield Rate","expected_enrolled":"Expected Enrollment (average)",
        "annual_tuition_and_fees":"Annual Tuition and Fees",
        "expected_receipts":"Expected Tuition Revenue"})
    st.dataframe(detail_display.style.format({
        "Yield Rate":"{:.1%}","Expected Enrollment (average)":"{:,.1f}",
        "Annual Tuition and Fees":"${:,.2f}","Expected Tuition Revenue":"${:,.2f}"}),
        hide_index=True,width="stretch")
    st.download_button("Download plan CSV",r["plan"].to_csv(index=False),"admissions_plan.csv","text/csv")
    st.download_button("Download submitted inputs CSV",frame.to_csv(index=False),"scenario_inputs.csv","text/csv")
    pools_export=pd.DataFrame([dict(group=g,total_applicants=n) for g,n in p["applicant_pools"].items()])
    st.download_button("Download original applicant pools CSV",pools_export.to_csv(index=False),"applicant_pools.csv","text/csv")
    st.download_button("Download submitted settings",json.dumps(p,indent=2),"scenario_settings.json","application/json")
    chart_data=r["plan"].assign(group=r["plan"]["group"].map(GROUP_LABELS)).set_index("group")[["da_offers","ga_offers"]]
    st.bar_chart(chart_data.rename(columns={"da_offers":"Direct Admit Offers","ga_offers":"General Admit Offers"}))
with verification:
    st.subheader(f"Verification for {label}")
    st.caption("How we know the recommended plan is correct: composition results, independent checks of every limit, LP and integer sensitivity, and a benchmark policy.")
    st.markdown("**Expected composition by tier** (a share is blank if the tier is empty)")
    composition_display=r["composition"].copy()
    composition_display["tier"]=composition_display["tier"].map(TIER_LABELS)
    st.dataframe(composition_display,hide_index=True,column_config={
        "tier":"Admission Tier",
        "expected_enrolled":st.column_config.NumberColumn("Expected Enrollment (average)",format="%.1f"),
        "in_state_share":st.column_config.NumberColumn("In-State Share",format="percent"),
        "female_share":st.column_config.NumberColumn("Female Share",format="percent")})
    st.markdown("**Independent checks of every limit**")
    st.dataframe(r["checks"],hide_index=True,width="stretch",column_config={
        "rule":"Rule","actual":st.column_config.NumberColumn("Actual Value",format="%.2f"),
        "relation":"Relation","bound":st.column_config.NumberColumn("Limit",format="%.2f"),"passed":"Passed"})
    if "capacity_duals" in r:
        st.markdown("**LP relaxation**")
        st.write(f"LP relaxation upper bound: ${r['lp_bound']:,.2f}; gap from the current integer plan: {r['lp_gap_pct']:.4f}%.")
        duals_display=r["capacity_duals"].copy()
        duals_display["capacity"]=duals_display["capacity"].map({"beds":"Beds","program_seats":"DA Program Seats"})
        st.dataframe(duals_display,hide_index=True,column_config={
            "capacity":"Constraint",
            "lp_marginal_receipts":st.column_config.NumberColumn("Tuition Revenue per Additional Unit",format="dollar"),
            "slack":st.column_config.NumberColumn("Unused Capacity",format="%.2f")})
        st.caption("LP duals are local continuous-model sensitivities, not guaranteed integer-model marginal values. A small objective gap does not validate them.")
    if "discrete_changes" in r:
        st.markdown("**Actual re-solves of the integer model**")
        st.dataframe(r["discrete_changes"],hide_index=True,column_config={
            "change":"Change Tested","status":"Solver Status",
            "delta_receipts":st.column_config.NumberColumn("Tuition Revenue Change",format="dollar"),
            "delta_lower_bound":st.column_config.NumberColumn("Tuition Revenue Change Lower Bound",format="dollar"),
            "delta_upper_bound":st.column_config.NumberColumn("Tuition Revenue Change Upper Bound",format="dollar"),
            "optimal":"Optimal"})
        st.caption("Revenue-change intervals use the feasible revenue and solver upper bound from each run. They are shown only when both DA-first stages are certified and both plans pass independent checks. An interval spanning zero leaves the direction unresolved. The displayed delta is a scenario estimate, not an exact marginal value.")
        seat_rows=r["discrete_changes"][r["discrete_changes"].change=="program_seats +1"]
        if (len(seat_rows) and seat_rows.bounds_valid.iloc[0]
                and seat_rows.delta_upper_bound.iloc[0] < 0):
            st.info(f"Adding one DA seat lowers tuition revenue by ${-seat_rows.delta_receipts.iloc[0]:,.0f} here. "
                    "This is the cost of the DA-first rule, not an error: the model must fill the extra DA seat, "
                    "and that student can bring in less than the General Admit student they replace within the bed limit.")
    if "offer_receipts" in r:
        st.markdown("**Expected Tuition Receipts per Offer**")
        st.dataframe(r["offer_receipts"],hide_index=True,width="stretch",column_config={
            "offer_category":"Offer Category",
            "expected_receipts_per_offer":st.column_config.NumberColumn("Expected Receipts per Offer ($)",format="dollar")})
        st.caption("Calculated as enrollment yield × annual tuition and fees, weighted by the current male/female applicant mix. This shows the expected receipts associated with one offer before capacity and policy constraints. It does not measure the change in optimized revenue from adding an applicant.")
    if "benchmark_revenue" in r:
        st.markdown("**Benchmark policy**")
        benchmark_text=f"Proportional-admissions benchmark tuition revenue: ${r['benchmark_revenue']:,.0f}; difference: ${r['revenue']-r['benchmark_revenue']:,.0f}."
        if "benchmark_da_enrollment" in r:
            benchmark_text+=f" Benchmark DA expected enrollment: {r['benchmark_da_enrollment']:,.2f} vs. {r['da_enrollment']:,.2f} in the optimized plan."
        st.write(benchmark_text)
        st.caption("Benchmark uses a common admit fraction across groups within each tier (±1 applicant for rounding), optimizing only the tier mix while enforcing the same policies, including DA-first.")
        if "benchmark_da_enrollment" in r and r["benchmark_da_enrollment"] < r["da_enrollment"]-1:
            st.info(f"The equal-rate benchmark fills only {r['benchmark_da_enrollment']:,.1f} of the {r['da_enrollment']:,.1f} DA expected enrollees the optimized plan fills. "
                    "Giving every group the same admit rate cannot shape the DA tier to meet the composition rules "
                    "(for example, the in-state minimum), so part of the tuition revenue gap comes from the optimized plan being able to fill the Direct Admit program at all.")
    else:st.caption("No certified benchmark optimum was available.")
with compare_tab:
    if st.button("Save this scenario for comparison"):
        snapshot=dict(scenario=label,status=r["status"],receipts=r["revenue"],
            expected_enrolled=r["expected_enrollment"],da_enrolled=r["da_enrollment"],
            beds=p["beds"],program_seats=p["program_seats"],
            waitlist_share=100*p["waitlist_share"],in_state_minimum=100*p["minimum_in_state_share_per_tier"],
            female_band=f"{100*p['female_share_lower_per_tier']:.0f}–{100*p['female_share_upper_per_tier']:.0f}%",
            group_minimum=100*p["minimum_group_share_per_tier"],
            minimum_enrollment=p["minimum_expected_enrollment"],
            pools=dict(p["applicant_pools"]),
            yields={(g,t):float(y) for g,t,y in zip(frame.group,frame.tier,frame.yield_rate)},
            tuition={(g,t):float(c) for g,t,c in zip(frame.group,frame.tier,frame.annual_tuition)})
        offers=r["plan"].set_index("group")
        for g in GROUPS:
            snapshot[f"{g}_da_offers"]=int(offers.loc[g,"da_offers"])
            snapshot[f"{g}_ga_offers"]=int(offers.loc[g,"ga_offers"])
        st.session_state.setdefault("saved",[]).append(snapshot)
    saved=st.session_state.get("saved",[])
    if saved:
        choices=list(range(len(saved)))
        base_index=st.selectbox("Baseline scenario",choices,index=0,
            format_func=lambda i:f"{i+1}. {saved[i]['scenario']}",
            help="Every saved scenario is compared with this one. Defaults to the first scenario you saved.")
        base=saved[base_index]
        def what_changed(row):
            # List only the inputs that differ from the baseline, so the comparison stays apples to apples.
            changes=[]
            def note(name,old,new,fmt):
                if abs(float(old)-float(new))>1e-9:changes.append(f"{name} {fmt(old)} → {fmt(new)}")
            whole=lambda v:f"{v:,.0f}"; pct=lambda v:f"{v:.0f}%"
            note("Beds",base["beds"],row["beds"],whole)
            note("DA seats",base["program_seats"],row["program_seats"],whole)
            note("In-state minimum",base["in_state_minimum"],row["in_state_minimum"],pct)
            if base["female_band"]!=row["female_band"]:changes.append(f"Female band {base['female_band']} → {row['female_band']}")
            note("Group minimum",base["group_minimum"],row["group_minimum"],pct)
            note("Waitlist target",base["waitlist_share"],row["waitlist_share"],pct)
            note("Minimum enrollment",base["minimum_enrollment"],row["minimum_enrollment"],whole)
            for g in GROUPS:
                note(f"{g} applicants",base["pools"][g],row["pools"][g],whole)
            for (g,t),v in row["yields"].items():
                note(f"{g} {t} yield",100*base["yields"][(g,t)],100*v,lambda x:f"{x:.1f}%")
            for (g,t),v in row["tuition"].items():
                note(f"{g} {t} tuition",base["tuition"][(g,t)],v,lambda x:f"${x:,.0f}")
            if not changes:return "No input changes"
            return "; ".join(changes[:3])+(f"; +{len(changes)-3} more" if len(changes)>3 else "")
        def change_vs_base(row):
            diff=row["receipts"]-base["receipts"]
            pct=100*diff/base["receipts"] if base["receipts"] else 0.
            sign="+" if diff>=0 else "−"
            return f"{sign}${abs(diff):,.0f} ({'+' if pct>=0 else '−'}{abs(pct):.1f}%)"
        summary=[dict(scenario=f"{i+1}. {row['scenario']}"+(" (baseline)" if i==base_index else ""),
                      status=row["status"],
                      changed="Baseline" if i==base_index else what_changed(row),
                      receipts=row["receipts"],
                      change="—" if i==base_index else change_vs_base(row),
                      expected_enrolled=row["expected_enrolled"],da_enrolled=row["da_enrolled"])
                 for i,row in enumerate(saved)]
        st.dataframe(pd.DataFrame(summary),hide_index=True,width="stretch",column_config={
            "scenario":"Scenario","status":"Solver Status","changed":st.column_config.TextColumn("What Changed",width="large"),
            "receipts":st.column_config.NumberColumn("Expected Tuition Revenue",format="dollar"),
            "change":"Change vs. Baseline",
            "expected_enrolled":st.column_config.NumberColumn("Expected Enrollment (average)",format="%.1f"),
            "da_enrolled":st.column_config.NumberColumn("DA Enrollment (average)",format="%.1f")})
        st.markdown("**Offers by group (the decisions behind each scenario)**")
        offer_rows=[]
        for i,row in enumerate(saved):
            item={"scenario":f"{i+1}. {row['scenario']}"}
            for g in GROUPS:
                item[f"{g}_da_offers"]=row[f"{g}_da_offers"];item[f"{g}_ga_offers"]=row[f"{g}_ga_offers"]
            offer_rows.append(item)
        offer_config={"scenario":"Scenario"}
        for g in GROUPS:
            offer_config[f"{g}_da_offers"]=f"{g} DA Offers";offer_config[f"{g}_ga_offers"]=f"{g} GA Offers"
        st.dataframe(pd.DataFrame(offer_rows),hide_index=True,width="stretch",column_config=offer_config)
        with st.expander("All settings for each saved scenario"):
            settings_rows=[dict(scenario=f"{i+1}. {row['scenario']}",beds=row["beds"],program_seats=row["program_seats"],
                waitlist_share=row["waitlist_share"],in_state_minimum=row["in_state_minimum"],
                female_band=row["female_band"],group_minimum=row["group_minimum"],
                minimum_enrollment=row["minimum_enrollment"]) for i,row in enumerate(saved)]
            st.dataframe(pd.DataFrame(settings_rows),hide_index=True,width="stretch",column_config={
                "scenario":"Scenario","beds":"Beds","program_seats":"DA Program Seats",
                "waitlist_share":st.column_config.NumberColumn("Waitlist Target",format="%.0f%%"),
                "in_state_minimum":st.column_config.NumberColumn("In-State Minimum",format="%.0f%%"),
                "female_band":"Female Band",
                "group_minimum":st.column_config.NumberColumn("Group Minimum",format="%.0f%%"),
                "minimum_enrollment":st.column_config.NumberColumn("Minimum Enrollment",format="%.0f")})
    st.caption("Saved rows are snapshots from completed solves. They do not update when you change inputs. For a fair comparison, change one or two inputs at a time.")
with sweep_tab:
    capacity_labels={"beds":"Beds","program_seats":"DA Program Seats"}
    chosen=st.selectbox("Vary capacity",["beds","program_seats"],format_func=capacity_labels.get)
    st.caption("Re-solve at 80%, 100%, and 120% of the last submitted capacity, keeping all other submitted inputs fixed. Each scenario uses the same DA-first, revenue, and balancing stages as the main plan.")
    if st.button("Run three capacity scenarios"):
        scenarios=[]
        st.session_state.pop("sweep",None)
        try:
            with st.spinner("Solving three capacity scenarios…"):
                for scale in [.8,1.,1.2]:
                    q=deepcopy(p)
                    q[chosen]=int(round(p[chosen]*scale))
                    other=solve(frame,q,diagnostics=False)
                    scenarios.append(dict(capacity=q[chosen],status=other["status"],
                        optimal=other["optimal"],
                        receipts=other.get("revenue") if other["ok"] else None,
                        expected_enrolled=other.get("expected_enrollment") if other["ok"] else None,
                        da_enrolled=other.get("da_enrollment") if other["ok"] else None))
            st.session_state["sweep"]=(chosen,pd.DataFrame(scenarios))
        except (ValueError,KeyError,TypeError,gp.GurobiError) as exc:
            st.error(f"Could not complete capacity sweep: {exc}")
    if "sweep" in st.session_state:
        which,table=st.session_state.sweep
        which_label=capacity_labels[which]
        st.write(f"Completed sweep of {which_label}")
        st.dataframe(table,hide_index=True,width="stretch",column_config={
            "capacity":which_label,"status":"Solver Status","optimal":"Optimal Within Tolerance",
            "receipts":st.column_config.NumberColumn("Expected Tuition Receipts",format="dollar"),
            "expected_enrolled":st.column_config.NumberColumn("Expected Enrollment",format="%.1f"),
            "da_enrolled":st.column_config.NumberColumn("DA Expected Enrollment",format="%.1f")})
        certified=table[table.optimal & table.receipts.notna()]
        if len(certified):
            st.line_chart(certified.set_index("capacity")[["receipts"]].rename(columns={"receipts":"Expected Tuition Receipts"}),
                x_label=which_label,y_label="Expected Tuition Receipts ($)")
        if not table.optimal.all():
            st.warning("Some scenarios were infeasible or did not certify optimality. Check their statuses; only certified results are plotted.")
        st.caption("These are scenario results, not per-offer receipts or LP shadow prices. More DA seats can reduce receipts under DA-first priority because filling DA takes precedence over revenue.")
with about_tab:
    st.write("Stage 1 (Direct Admit first):")
    st.latex(r"D^* = \max \sum_{g} y_{g,DA}\,a_{g,DA}")
    st.write("Stage 2 (tuition revenue, with DA held at the Stage 1 level):")
    st.latex(r"\max \sum_{g,t} T_{g,t}\,y_{g,t}\,a_{g,t} \quad \text{s.t.} \quad \sum_{g} y_{g,DA}\,a_{g,DA} \ge D^*")
    st.write("Stage 3 (tie-break, with revenue at least the Stage 2 value R* within numerical tolerance and DA at D*): split each residency's expected enrollment between men (M) and women (F) in proportion to their applicant pools P.")
    st.latex(r"\min \sum_{t}\sum_{(M,F)} \left|\frac{P_F\,y_{M,t}a_{M,t} - P_M\,y_{F,t}a_{F,t}}{P_M+P_F}\right| \quad \text{s.t.} \quad \text{revenue} \ge R^*")
    st.write("For each group: GA consideration pool = total applicants − DA offers. GA offers + waitlisted + denied = GA consideration pool. All offers, consideration pools, and denied counts are nonnegative integers. Male and female expected enrollment is explicitly constrained nonnegative. Expected enrollment is yield times offers. Enforce expected bed and DA seat capacity and per-tier composition targets. After solving, the waitlist is filled from applicants not offered, up to the waitlist target; the rest are denied. An optional minimum group share requires each of the four groups to make up at least that share of DA and of GA expected enrollment.")
    st.write("All counts, yields, capacities, and targets are illustrative assumptions. The tuition amounts are published 2026–27 full-time annual tuition and mandatory fees; mapping DA to Business and GA to Base is assumed. Scholarships, retention, COF funding, institutional costs, and housing revenue are not modeled.")
    st.warning("Expected enrollment constraints do not prevent actual over-enrollment. This is a classroom planning exercise, not an individual admissions system or a verified representation of university policy.")
