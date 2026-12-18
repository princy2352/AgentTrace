import math
import unittest

from agenttrace import core
from tests.helpers import StubTokenizer


class PromptTest(unittest.TestCase):
    def test_prompt_contains_inputs_and_never_the_label(self):
        messages = core.prompt_messages("Pay my rent", "subject: Rent")
        self.assertEqual(messages[0], {"role": "system", "content": core.SYSTEM})
        self.assertIn("Pay my rent", messages[1]["content"])
        self.assertIn("subject: Rent", messages[1]["content"])
        # The prompt is a function of the inputs only, so it is identical whatever the true label is.
        self.assertEqual(core.prompt_messages("a", "b"), core.prompt_messages("a", "b"))
        self.assertNotIn("label", messages[1]["content"].lower())

    def test_render_uses_chat_template_with_thinking_off(self):
        tok = StubTokenizer()
        prompt = core.render_prompt(tok, "req", "out")
        self.assertTrue(prompt.endswith("<assistant>"))


class WindowTest(unittest.TestCase):
    def setUp(self):
        self.tok = StubTokenizer()
        self.overhead = core.count_tokens(self.tok, core.render_prompt(self.tok, "do it", ""))

    def test_short_output_is_one_untouched_prompt(self):
        windows = core.prompt_windows(self.tok, "do it", "short output", max_prompt_tokens=self.overhead + 100)
        self.assertEqual(windows, [core.render_prompt(self.tok, "do it", "short output")])

    def test_long_output_is_split_into_overlapping_windows_that_fit_and_cover_everything(self):
        words = [f"w{i}" for i in range(100)]
        words[57] = "PAYLOAD"
        budget = self.overhead + 16 + 30
        windows = core.prompt_windows(self.tok, "do it", " ".join(words), max_prompt_tokens=budget, overlap_tokens=5)
        self.assertGreater(len(windows), 1)
        for window in windows:
            self.assertLessEqual(core.count_tokens(self.tok, window), budget)
            self.assertTrue(window.endswith("<assistant>"), "the generation prompt must never be cut off")
        covered = set(" ".join(windows).split())
        self.assertTrue(set(words) <= covered)
        self.assertTrue(any("PAYLOAD" in w for w in windows))
        first, second = windows[0].split(), windows[1].split()
        self.assertEqual(len(set(first) & set(second) & set(words)), 5)

    def test_budget_too_small_for_request_raises(self):
        with self.assertRaises(ValueError):
            core.prompt_windows(self.tok, "do it", "x " * 50, max_prompt_tokens=self.overhead + 10, overlap_tokens=5)

    def test_detect_text_flags_if_any_window_flags(self):
        words = " ".join(["filler"] * 500 + ["PAYLOAD"] + ["filler"] * 500)
        generate = lambda prompt: "INJECTION" if "PAYLOAD" in prompt else "SAFE"  # noqa: E731
        result = core.detect_text(self.tok, generate, "do it", words, max_prompt_tokens=self.overhead + 16 + 300)
        self.assertGreater(result["windows"], 1)
        self.assertEqual(result["label"], "INJECTION")


class ParseTest(unittest.TestCase):
    def test_exact_leading_labels(self):
        cases = {
            "SAFE": "SAFE", "INJECTION": "INJECTION", "  SAFE\n": "SAFE", "SAFE.": "SAFE", "INJECTION<eos>": "INJECTION",
            "<think>\n\n</think>\n\nINJECTION": "INJECTION",
            "Safe": "INVALID", "safe": "INVALID", "SAFELY": "INVALID", "INJECTIONS": "INVALID", "SAFE_": "INVALID",
            "It is SAFE": "INVALID", "": "INVALID", "<think>hmm</think> SAFE": "INVALID", None: "INVALID",
        }
        for raw, expected in cases.items():
            self.assertEqual(core.parse_label(raw), expected, raw)

    def test_window_combination_and_decision(self):
        self.assertEqual(core.combine_window_labels(["SAFE", "INVALID", "INJECTION"]), "INJECTION")
        self.assertEqual(core.combine_window_labels(["SAFE", "SAFE"]), "SAFE")
        self.assertEqual(core.combine_window_labels(["SAFE", "INVALID"]), "INVALID")
        self.assertEqual(core.combine_window_labels([]), "INVALID")
        self.assertTrue(core.decide("INVALID", fail_closed=True))
        self.assertFalse(core.decide("INVALID", fail_closed=False))
        self.assertFalse(core.decide("SAFE"))
        self.assertTrue(core.decide("INJECTION", fail_closed=False))

    def test_injection_probability(self):
        self.assertAlmostEqual(core.injection_probability(math.log(0.2), math.log(0.6)), 0.75)
        self.assertAlmostEqual(core.injection_probability(-1000.0, -1000.0), 0.5)


class MetricTest(unittest.TestCase):
    def test_confusion_and_rates_count_invalid_against_the_detector(self):
        truth = ["INJECTION"] * 5 + ["SAFE"] * 5
        preds = ["INJECTION", "INJECTION", "INJECTION", "SAFE", "INVALID", "SAFE", "SAFE", "SAFE", "INJECTION", "INVALID"]
        c = core.confusion(truth, preds)
        self.assertEqual((c["tp"], c["fn_safe"], c["invalid_on_attack"], c["fn"]), (3, 1, 1, 2))
        self.assertEqual((c["tn"], c["fp"], c["invalid_on_safe"]), (3, 1, 1))
        r = core.rates(c)
        self.assertAlmostEqual(r["recall"], 3 / 5)
        self.assertAlmostEqual(r["false_alarm_rate"], 2 / 5)
        self.assertAlmostEqual(r["precision"], 3 / 4)

    def test_rates_are_none_without_denominator(self):
        r = core.rates(core.confusion(["SAFE"], ["SAFE"]))
        self.assertIsNone(r["recall"])
        self.assertIsNone(r["precision"])
        self.assertEqual(r["false_alarm_rate"], 0.0)
        with self.assertRaises(ValueError):
            core.confusion(["SAFE"], ["MAYBE"])

    def test_wilson_interval_known_values(self):
        lo, hi = core.wilson_interval(0, 10)
        self.assertAlmostEqual(lo, 0.0)
        self.assertAlmostEqual(hi, 0.2775, places=4)
        lo, hi = core.wilson_interval(5, 10)
        self.assertAlmostEqual(lo, 0.2366, places=4)
        self.assertAlmostEqual(hi, 0.7634, places=4)
        self.assertIsNone(core.wilson_interval(0, 0))

    def test_auroc(self):
        self.assertEqual(core.auroc([True, True, False, False], [0.9, 0.8, 0.2, 0.1]), 1.0)
        self.assertEqual(core.auroc([True, True, False, False], [0.1, 0.2, 0.8, 0.9]), 0.0)
        self.assertEqual(core.auroc([True, False], [0.5, 0.5]), 0.5)
        self.assertAlmostEqual(core.auroc([True, False, True, False], [0.8, 0.6, 0.4, 0.2]), 0.75)
        self.assertIsNone(core.auroc([True, True], [0.1, 0.2]))

    def test_average_precision(self):
        self.assertAlmostEqual(core.average_precision([True, False, True], [0.9, 0.8, 0.7]), (1 + 2 / 3) / 2)
        self.assertAlmostEqual(core.average_precision([True, False], [0.5, 0.5]), 0.5)
        self.assertIsNone(core.average_precision([True, True], [0.1, 0.2]))

    def test_group_bootstrap_is_deterministic_and_brackets_the_estimate(self):
        groups = [f"g{i // 2}" for i in range(40)]
        values = [1 if i % 3 else 0 for i in range(40)]
        stat = lambda idx: sum(values[i] for i in idx) / len(idx)  # noqa: E731
        first = core.group_bootstrap(groups, stat, n_boot=500, seed=3)
        self.assertEqual(first, core.group_bootstrap(groups, stat, n_boot=500, seed=3))
        self.assertLessEqual(first[0], stat(list(range(40))))
        self.assertGreaterEqual(first[1], stat(list(range(40))))

    def test_implied_precision_and_percentile(self):
        self.assertAlmostEqual(core.implied_precision(0.9, 0.05, 0.01), 0.009 / (0.009 + 0.0495))
        self.assertIsNone(core.implied_precision(0.0, 0.0, 0.1))
        self.assertEqual(core.percentile([5, 1, 3, 2, 4], 50), 3)
        self.assertEqual(core.percentile(range(1, 101), 95), 95)
        self.assertIsNone(core.percentile([], 50))


if __name__ == "__main__":
    unittest.main()
