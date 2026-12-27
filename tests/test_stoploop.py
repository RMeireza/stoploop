import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from stoploop import StopLoop, fingerprint
from agent import run

ERR = "upstream 503: order service unavailable (code=ORD-503)"

class TestStopLoop(unittest.TestCase):
    def test_fingerprint_stable_across_key_order_and_whitespace(self):
        a = fingerprint("lookup", {"order_id": 1042, "region": " id "}, ERR)
        b = fingerprint("lookup", {"region": "id", "order_id": 1042}, "  " + ERR + " ")
        self.assertEqual(a, b)

    def test_duplicate_failure_trips(self):
        g = StopLoop()
        self.assertIsNone(g.record_failure("lookup", {"id": 1}, ERR))
        trip = g.record_failure("lookup", {"id": 1}, ERR)
        self.assertEqual(trip.reason, "duplicate_failure")
        self.assertEqual(trip.fallback()["status"], "safe_fallback")

    def test_oscillation_trips(self):
        g = StopLoop(duplicate_limit=99)
        trip = None
        for tool in ["a", "b", "a", "b"]:
            trip = g.record_failure(tool, {}, ERR) or trip
        self.assertEqual(trip.reason, "oscillation")

    def test_budget_trips(self):
        g = StopLoop(duplicate_limit=99, max_calls=3)
        trip = None
        for i in range(3):
            trip = g.record_failure("lookup", {"id": i}, ERR) or trip
        self.assertEqual(trip.reason, "budget_exceeded")

    def test_no_trip_on_varied_failures(self):
        g = StopLoop()
        for i in range(3):
            self.assertIsNone(g.record_failure("lookup", {"id": i}, f"error {i}"))

    def test_guarded_stops_earlier_than_unguarded(self):
        unguarded, guarded = run("unguarded"), run("guarded")
        self.assertEqual(unguarded["attempts"], 8)
        self.assertEqual(guarded["attempts"], 2)
        self.assertLess(guarded["estimated_tokens"], unguarded["estimated_tokens"])
        self.assertTrue(guarded["tokens_are_estimated"])
        self.assertEqual(guarded["outcome"]["reason"], "duplicate_failure")

    def test_oscillation_scenario_trips_at_four(self):
        unguarded = run("unguarded", "oscillation")
        guarded = run("guarded", "oscillation")
        self.assertEqual(unguarded["attempts"], 8)
        self.assertEqual(guarded["attempts"], 4)
        self.assertEqual(guarded["outcome"]["reason"], "oscillation")

    def test_budget_scenario_trips_at_three(self):
        unguarded = run("unguarded", "budget")
        guarded = run("guarded", "budget")
        self.assertEqual(unguarded["attempts"], 8)
        self.assertEqual(guarded["attempts"], 3)
        self.assertEqual(guarded["outcome"]["reason"], "budget_exceeded")

    def test_fallback_shape(self):
        fb = run("guarded")["outcome"]
        self.assertEqual(set(fb), {"status", "reason", "fingerprint",
                                   "failures_seen", "message", "detail"})
        self.assertEqual(fb["status"], "safe_fallback")
        self.assertEqual(len(fb["fingerprint"]), 16)
        self.assertEqual(fb["failures_seen"], 2)

    def test_success_scenario_no_false_trip(self):
        for mode in ("unguarded", "guarded"):
            result = run(mode, "success")
            self.assertEqual(result["attempts"], 1)
            self.assertEqual(result["outcome"]["status"], "success")

    def test_span_tree_shape_and_names(self):
        guarded = run("guarded")
        ops = [s["op"] for s in guarded["spans"]]
        self.assertEqual(ops, ["gen_ai.invoke_agent", "gen_ai.chat",
                               "gen_ai.execute_tool", "gen_ai.chat",
                               "gen_ai.execute_tool", "stoploop.trip"])
        self.assertEqual(guarded["spans"][0]["name"], "invoke_agent StopLoop")
        chat = guarded["spans"][1]["attrs"]
        self.assertEqual(chat["gen_ai.usage.total_tokens"], 160)
        self.assertTrue(chat["stoploop.tokens_are_estimated"])
        tool = guarded["spans"][2]["attrs"]
        self.assertEqual(tool["status"], "error")
        self.assertEqual(tool["error.type"], "ORD-503")

if __name__ == "__main__":
    unittest.main()
