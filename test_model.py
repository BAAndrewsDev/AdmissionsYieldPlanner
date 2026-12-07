"""Independent model and app checks for the admissions planner."""
from copy import deepcopy
from itertools import product
from pathlib import Path
import unittest
import pandas as pd
from admissions_model import defaults, solve, GROUPS, TIERS


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.data,self.p=defaults()

    def test_default_checks_and_accounting(self):
        self.assertEqual(self.p["applicant_pools"],dict(IM=3000,IF=3750,OM=3750,OF=4500))
        self.assertEqual(sum(self.p["applicant_pools"].values()),15000)
        self.assertEqual(self.p["applicant_pool_total"],15000)
        r=solve(self.data,self.p)
        self.assertTrue(r["optimal"])
        self.assertTrue(r["checks"].passed.all())
        self.assertEqual(int(r["plan"].total_applicants.sum()),15000)
        self.assertEqual(int(r["plan"].waitlisted.sum()),1500)
        self.assertTrue((r["plan"][["da_offers","ga_offers","waitlisted","denied"]].sum(axis=1)==r["plan"].total_applicants).all())
        self.assertGreaterEqual(r["lp_bound"]+1e-5,r["revenue"])
        self.assertAlmostEqual(r["da_target"],699.99,places=5)
        self.assertLessEqual(r["da_upper_bound"]-r["da_target"],1e-6)
        self.assertLessEqual(r["benchmark_da_enrollment"],r["da_enrollment"]+1e-5)
        self.assertTrue(r["discrete_changes"].bounds_valid.all())
        self.assertTrue((r["discrete_changes"].delta_lower_bound <= r["discrete_changes"].delta_receipts+1e-5).all())
        self.assertTrue((r["discrete_changes"].delta_upper_bound >= r["discrete_changes"].delta_receipts-1e-5).all())
        if abs(r["benchmark_da_enrollment"]-r["da_enrollment"])<1e-5:
            self.assertLessEqual(r["benchmark_revenue"],r["revenue"]+max(1e-5,r["lp_bound"]*1e-4))

    def test_tiny_instance_against_exhaustive_enumeration(self):
        self.p["applicant_pools"]=dict.fromkeys(GROUPS,1)
        self.data["yield_rate"]=1.
        self.data["annual_tuition"]=self.data.tier.map({"GA":10.,"DA":20.})
        self.p.update(beds=2,program_seats=1,waitlist_share=0.,
            minimum_in_state_share_per_tier=.5,female_share_lower_per_tier=0.,
            female_share_upper_per_tier=1.)
        best=0
        for choices in product([None,"GA","DA"],repeat=4):
            if sum(t is not None for t in choices)>2 or choices.count("DA")>1:continue
            valid=True
            for tier in TIERS:
                total=choices.count(tier)
                residents=sum(choices[i]==tier for i in [0,1])
                if residents<.5*total:valid=False
            if valid:best=max(best,sum({None:0,"GA":10,"DA":20}[t] for t in choices))
        r=solve(self.data,self.p,False)
        self.assertEqual(best,30)
        self.assertAlmostEqual(r["revenue"],best)

    def test_infeasible_target(self):
        self.p.update(beds=1,minimum_expected_enrollment=2)
        r=solve(self.data,self.p)
        self.assertFalse(r["ok"])
        self.assertEqual(r["status"],"Infeasible")
        self.assertTrue(r["conflicts"])

    def small_scenario(self, **overrides):
        self.p.update(applicant_pools=dict(IM=4,IF=8,OM=4,OF=8),
            beds=12,program_seats=6,waitlist_share=0.,
            minimum_in_state_share_per_tier=0.,female_share_lower_per_tier=0.,
            female_share_upper_per_tier=1.)
        self.p.update(overrides)
        self.data["yield_rate"]=1.
        self.data["annual_tuition"]=10.
        return solve(self.data,self.p,False)

    def test_balance_preserves_priorities_and_matches_unequal_pools(self):
        r=self.small_scenario()
        self.assertTrue(r["ok"])
        self.assertTrue(r["stage3_optimal"])
        self.assertAlmostEqual(r["da_enrollment"],6.)
        self.assertAlmostEqual(r["stage2_revenue"],120.)
        self.assertAlmostEqual(r["revenue"],120.)
        self.assertAlmostEqual(r["balance_deviation"],0.)
        e=r["detail"].set_index(["group","tier"]).expected_enrolled
        for t in TIERS:
            for male,female in [("IM","IF"),("OM","OF")]:
                self.assertAlmostEqual(e[female,t],2*e[male,t])

    def test_group_minimum_enforced_in_both_nonempty_tiers(self):
        r=self.small_scenario(minimum_group_share_per_tier=.25,beds=16,program_seats=8)
        self.assertTrue(r["ok"])
        for tier in TIERS:
            e=r["detail"].query("tier == @tier").expected_enrolled
            self.assertGreater(e.sum(),0)
            self.assertTrue((abs(e-e.sum()/4)<1e-6).all())
        self.assertTrue(r["checks"].passed.all())

    def test_waitlist_does_not_reserve_applicants(self):
        r=self.small_scenario(applicant_pools=dict.fromkeys(GROUPS,2),beds=8,
                              program_seats=4,waitlist_share=1.)
        self.assertTrue(r["ok"])
        self.assertEqual(r["expected_enrollment"],8)
        self.assertEqual(r["plan"].waitlisted.sum(),0)
        self.assertEqual(r["plan"].denied.sum(),0)

    def test_waitlist_uses_only_remaining_applicants(self):
        r=self.small_scenario(applicant_pools=dict.fromkeys(GROUPS,2),beds=4,
                              program_seats=2,waitlist_share=1.)
        self.assertTrue(r["ok"])
        plan=r["plan"]
        self.assertEqual(plan.waitlisted.sum(),4)
        self.assertEqual(plan.denied.sum(),0)
        self.assertTrue((plan.waitlisted == plan.total_applicants-plan.da_offers-plan.ga_offers).all())

    def test_empty_class_is_explained(self):
        self.p.update(beds=0)
        r=solve(self.data,self.p,False)
        self.assertTrue(r["ok"])
        self.assertEqual(r["expected_enrollment"],0)
        self.assertTrue(r["warnings"])

    def test_missing_tuition_and_repeated_pool_column_rejected(self):
        bad=self.data.copy();bad.loc[0,"annual_tuition"]=float("nan")
        with self.assertRaises(ValueError):solve(bad,self.p)
        bad=self.data.copy();bad["applicants"]=3000
        with self.assertRaises(ValueError):solve(bad,self.p)

    def test_yield_and_gender_bounds_rejected(self):
        bad=self.data.copy();bad.loc[0,"yield_rate"]=1.2
        with self.assertRaises(ValueError):solve(bad,self.p)
        self.p.update(female_share_lower_per_tier=.8,female_share_upper_per_tier=.2)
        with self.assertRaises(ValueError):solve(self.data,self.p)

    def test_capacity_monotonicity(self):
        base=solve(self.data,self.p,False)
        self.p["beds"]+=200
        relaxed=solve(self.data,self.p,False)
        self.assertGreaterEqual(relaxed["revenue"]+1e-5,base["revenue"])


class InterfaceTests(unittest.TestCase):
    def test_submit_save_and_sweep(self):
        from streamlit.testing.v1 import AppTest
        at=AppTest.from_file(str(Path(__file__).with_name("app.py")),default_timeout=60).run()
        self.assertFalse(at.exception)
        next(b for b in at.button if b.label=="Solve admissions plan").click().run()
        self.assertFalse(at.exception)
        self.assertTrue(any("Optimal" in s.value for s in at.success))
        next(b for b in at.button if b.label=="Save this scenario for comparison").click().run()
        self.assertEqual(len(at.session_state["saved"]),1)
        next(b for b in at.button if b.label=="Run three capacity scenarios").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(len(at.session_state["sweep"][1]),3)
        which,table=at.session_state["sweep"]
        self.assertEqual(which,"beds")
        self.assertEqual(table.capacity.tolist(),[800,1000,1200])
        self.assertTrue(table.optimal.all())
        self.assertTrue(table.receipts.notna().all())
        base_result,base_frame,base_settings,_=at.session_state["last"]
        next(s for s in at.selectbox if s.label=="Vary capacity").set_value("program_seats").run()
        next(b for b in at.button if b.label=="Run three capacity scenarios").click().run()
        self.assertFalse(at.exception)
        which,table=at.session_state["sweep"]
        self.assertEqual(which,"program_seats")
        self.assertEqual(table.capacity.tolist(),[560,700,840])
        for row in table.itertuples():
            direct=solve(base_frame,dict(base_settings,program_seats=row.capacity),False)
            self.assertAlmostEqual(row.da_enrolled,direct["da_enrollment"],delta=1e-5)
            self.assertAlmostEqual(row.receipts,direct["revenue"],delta=max(1e-5,direct["revenue"]*1e-4))
        self.assertIn("offer_receipts",at.session_state["last"][0])
        self.assertTrue(any("Expected Tuition Receipts per Offer" in m.value for m in at.markdown))
        next(n for n in at.number_input if n.label=="Minimum expected enrollment (optional)").set_value(2000.)
        next(b for b in at.button if b.label=="Solve admissions plan").click().run()
        self.assertFalse(at.exception)
        self.assertTrue(any("Infeasible" in e.value for e in at.error))
        self.assertNotIn("sweep",at.session_state)


if __name__=="__main__":unittest.main()
