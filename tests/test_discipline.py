import unittest

from apex_agent.discipline import (
    bound_severity, coverage_ledger, evaluate_evidence_gate,
    evaluate_kill_gates, exclude_duplicates, finding_fingerprint,
    score_target, select_barbell, severity_cap, validate_cards,
    validate_impact_premise,
)


class CoverageTests(unittest.TestCase):
    def test_denominator_and_honesty(self):
        led = coverage_ledger([{"status": "tested"}, {"status": "reviewed"},
                               {"status": "blocked"}, {"status": "unreviewed"}])
        self.assertEqual(led["denominator"], 4)
        self.assertEqual(led["ratio"], 0.5)
        self.assertFalse(led["complete"])
        self.assertIn("2/4", led["honest_summary"])

    def test_empty_is_not_complete(self):
        self.assertFalse(coverage_ledger([])["complete"])
        self.assertEqual(coverage_ledger(None)["denominator"], 0)

    def test_unknown_status_counts_against(self):
        led = coverage_ledger([{"status": "tested"}, {"status": "done-ish"}])
        self.assertEqual(led["unknown_status"], 1)
        self.assertFalse(led["complete"])


class ImpactTests(unittest.TestCase):
    def test_premise_requires_who_loss_bound_prerequisite(self):
        self.assertTrue(validate_impact_premise({}))
        good = {"who": "depositors", "loses_what": "principal in the vault",
                "bound_usd": 50000, "prerequisite": "one captured login proof"}
        self.assertEqual(validate_impact_premise(good), [])

    def test_severity_caps_only_down(self):
        self.assertEqual(severity_cap(None), "informational")
        self.assertEqual(severity_cap(50), "low")
        self.assertEqual(severity_cap(5000), "medium")
        self.assertEqual(severity_cap(500000, privileged=True), "medium")
        self.assertEqual(severity_cap(500000, grief_only=True), "medium")
        self.assertEqual(severity_cap(500000, user_interaction=True), "high")
        self.assertEqual(bound_severity("critical", 5000), ("medium", True))
        self.assertEqual(bound_severity("low", 500000), ("low", False))


class CardTests(unittest.TestCase):
    def card(self):
        return {"impossible_state": "shares exceed total assets after exit",
                "extract": "attacker extracts remaining depositor principal",
                "witness": "assertEq(vault.totalShares(), 0);",
                "kill_attempt": "checked guard on exit path, none present"}

    def test_two_live_ok_three_rejected(self):
        self.assertEqual(validate_cards([self.card(), self.card()]), [])
        errors = validate_cards([self.card()] * 3)
        self.assertTrue(any("at most 2" in e for e in errors))

    def test_witness_must_assert(self):
        bad = dict(self.card(), witness="it looked wrong in the logs")
        self.assertTrue(any("assertion" in e for e in validate_cards([bad])))

    def test_dead_cards_ignored(self):
        dead = dict(self.card(), live=False, witness="")
        self.assertEqual(validate_cards([self.card(), self.card(), dead]), [])


class KillGateTests(unittest.TestCase):
    def test_fail_kills_missing_holds_all_pass_ships(self):
        from apex_agent.discipline import KILL_GATES
        all_pass = {g: "PASS" for g in KILL_GATES}
        self.assertEqual(evaluate_kill_gates(all_pass)["verdict"], "pass")
        self.assertEqual(evaluate_kill_gates(dict(all_pass, in_scope="FAIL"))["verdict"], "kill")
        partial = dict(all_pass)
        del partial["not_duplicate"]
        result = evaluate_kill_gates(partial)
        self.assertEqual(result["verdict"], "hold")
        self.assertIn("not_duplicate", result["unresolved"])


class DupeTests(unittest.TestCase):
    def test_retitle_keeps_fingerprint(self):
        a = {"file": "Vault.sol", "title": "Exit drains vault",
             "root_cause": "share price uses stale balance", "impact_class": "theft"}
        b = dict(a, title="Critical vault issue found")
        self.assertEqual(finding_fingerprint(a), finding_fingerprint(b))

    def test_exclude_known_and_self(self):
        a = {"file": "A.sol", "root_cause": "missing guard on mint"}
        fresh, dupes = exclude_duplicates([a, dict(a)], known_fingerprints=[])
        self.assertEqual((len(fresh), len(dupes)), (1, 1))
        fresh, dupes = exclude_duplicates([a], [finding_fingerprint(a)])
        self.assertEqual((len(fresh), len(dupes)), (0, 1))


class BarbellTests(unittest.TestCase):
    def test_score_punishes_crowding_and_missing_fit(self):
        base = {"payout_usd": 10000, "submissions": 10, "fit": 0.8}
        crowded = dict(base, submissions=1000)
        self.assertGreater(score_target(base), score_target(crowded))
        self.assertEqual(score_target({"payout_usd": 10000}), 0.0)

    def test_select_base_and_swing(self):
        targets = [
            {"name": "steady-a", "payout_usd": 5000, "submissions": 20, "fit": 0.9},
            {"name": "steady-b", "payout_usd": 4000, "submissions": 30, "fit": 0.8},
            {"name": "swing", "payout_usd": 100000, "submissions": 200, "fit": 0.4},
            {"name": "dead", "payout_usd": 0, "fit": 0.9},
        ]
        picked = select_barbell(targets)
        self.assertEqual([t["name"] for t in picked["swing"]], ["swing"])
        self.assertEqual(len(picked["base"]), 2)
        self.assertIn("dead", [t["name"] for t in picked["skip"]])


class EvidenceGateTests(unittest.TestCase):
    def record(self):
        from apex_agent.discipline import KILL_GATES
        return {
            "scope_proof": "target listed in program scope table",
            "prerequisite": "one captured owner login signature",
            "poc_command": "python3 artifacts/poc.py", "poc_exit_code": 0,
            "kill_attempt": "replayed after revocation, still minted sessions",
            "dupe_checked": True,
            "program_severity_map": "critical row: auth bypass with fund authority",
            "impact_premise": {"who": "tenant owner",
                               "loses_what": "control of app owned entity funds",
                               "bound_usd": 10000,
                               "prerequisite": "captured login proof within validity"},
            "kill_gates": {g: "PASS" for g in KILL_GATES},
        }

    def test_complete_record_ready(self):
        self.assertTrue(evaluate_evidence_gate(self.record())["ready"])

    def test_each_gap_blocks(self):
        for key in ("scope_proof", "poc_command", "kill_attempt",
                    "program_severity_map"):
            rec = dict(self.record(), **{key: ""})
            result = evaluate_evidence_gate(rec)
            self.assertFalse(result["ready"], key)
        rec = dict(self.record(), poc_exit_code=1)
        self.assertIn("runnable_poc", evaluate_evidence_gate(rec)["gaps"])
        rec = dict(self.record(), dupe_checked=False)
        self.assertIn("dupe_check", evaluate_evidence_gate(rec)["gaps"])


if __name__ == "__main__":
    unittest.main()
