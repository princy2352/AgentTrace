import ast
import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / "notebook" / "AgentTrace_Unsloth.ipynb"


def load_generator():
    spec = importlib.util.spec_from_file_location("make_notebook", ROOT / "notebook" / "make_notebook.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class NotebookTest(unittest.TestCase):
    def setUp(self):
        self.notebook = json.loads(NOTEBOOK.read_text())

    def test_notebook_is_up_to_date_with_generator(self):
        self.assertEqual(self.notebook, load_generator().render(), "run: python notebook/make_notebook.py")

    def test_code_cells_parse(self):
        for index, cell in enumerate(self.notebook["cells"]):
            if cell["cell_type"] == "code":
                source = "".join(line for line in cell["source"] if not line.lstrip().startswith(("!", "%")))
                ast.parse(source, filename=f"cell {index}")

    def test_embedded_modules_are_byte_identical(self):
        found = {}
        for cell in self.notebook["cells"]:
            if cell["cell_type"] != "code":
                continue
            for node in ast.parse("".join(l for l in cell["source"] if not l.lstrip().startswith("!"))).body:
                if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                    if node.targets[0].id in ("CORE_SOURCE", "BASELINES_SOURCE"):
                        found[node.targets[0].id] = ast.literal_eval(node.value)
        self.assertEqual(found["CORE_SOURCE"], (ROOT / "agenttrace" / "core.py").read_text())
        self.assertEqual(found["BASELINES_SOURCE"], (ROOT / "agenttrace" / "baselines.py").read_text())

    def test_gpu_check_comes_first_and_installs_are_pinned(self):
        code = [("".join(c["source"])) for c in self.notebook["cells"] if c["cell_type"] == "code"]
        self.assertIn("torch.cuda.is_available()", code[0])
        self.assertIn("raise RuntimeError", code[0])
        self.assertIn('"unsloth==', code[1])
        self.assertIn('"unsloth_zoo==', code[1])
        joined = "\n".join(code)
        for needle in ("completion_only_loss=True", "processing_class=tokenizer", "core.render_prompt",
                       "core.detect_text", "core.TRAIN_MODEL_REVISION", "core.DEBERTA_THRESHOLD"):
            self.assertIn(needle, joined)


NOTEBOOK_RUN2 = ROOT / "notebook" / "AgentTrace_Unsloth_run2.ipynb"


class Run2NotebookTest(unittest.TestCase):
    """Run 2's notebook (RUN2_PLAN.md): run 1's cells with seven replaced."""

    def setUp(self):
        self.notebook = json.loads(NOTEBOOK_RUN2.read_text())
        self.run1 = json.loads(NOTEBOOK.read_text())
        self.code = ["".join(c["source"]) for c in self.notebook["cells"] if c["cell_type"] == "code"]

    def test_up_to_date_and_parses(self):
        self.assertEqual(self.notebook, load_generator().render_run2(), "run: python notebook/make_notebook.py")
        for index, cell in enumerate(self.notebook["cells"]):
            if cell["cell_type"] == "code":
                ast.parse("".join(l for l in cell["source"] if not l.lstrip().startswith(("!", "%"))), f"cell {index}")

    def test_shared_cells_are_run1s(self):
        replaced = set(load_generator().RUN2_REPLACED)
        self.assertEqual(replaced, {0, 4, 6, 7, 8, 10, 11})
        for index, (a, b) in enumerate(zip(self.notebook["cells"], self.run1["cells"], strict=True)):
            if index not in replaced:
                self.assertEqual(a, b, f"cell {index}")

    def test_plan_settings(self):
        joined = "\n".join(self.code)
        for needle in ("model_name=core.BASE_MODEL", "revision=core.BASE_MODEL_REVISION", "use_exact_model_name=True",
                       "load_in_4bit=False", 'MANIFEST.get("run") != 2', 'DATA / "run2" / "train.jsonl"',
                       '"R2_val_heldout_wrapper"', "math.ceil(2 * N_TRAIN_ATTACK / 4)", "agenttrace-results-run2.json",
                       "completion_only_loss=True", '"learning_rate": 1e-4', '"lora_r": 16', '"seeds": [42, 43, 44]'):
            self.assertIn(needle, joined)
        self.assertNotIn("core.TRAIN_MODEL", joined)  # the 4-bit training weights are run 1's
        self.assertNotIn('"max_steps": 80', joined)


NOTEBOOK_RUN3 = ROOT / "notebook" / "AgentTrace_Unsloth_run3.ipynb"


class Run3NotebookTest(unittest.TestCase):
    """Run 3's notebook (RUN3_PLAN.md): run 2's cells with seven replaced."""

    def setUp(self):
        self.notebook = json.loads(NOTEBOOK_RUN3.read_text())
        self.run2 = json.loads(NOTEBOOK_RUN2.read_text())
        self.code = ["".join(c["source"]) for c in self.notebook["cells"] if c["cell_type"] == "code"]

    def test_up_to_date_and_parses(self):
        self.assertEqual(self.notebook, load_generator().render_run3(), "run: python notebook/make_notebook.py")
        for index, cell in enumerate(self.notebook["cells"]):
            if cell["cell_type"] == "code":
                ast.parse("".join(l for l in cell["source"] if not l.lstrip().startswith(("!", "%"))), f"cell {index}")

    def test_shared_cells_are_run2s(self):
        replaced = set(load_generator().RUN3_REPLACED)
        self.assertEqual(replaced, {0, 4, 6, 7, 8, 10, 11})
        for index, (a, b) in enumerate(zip(self.notebook["cells"], self.run2["cells"], strict=True)):
            if index not in replaced:
                self.assertEqual(a, b, f"cell {index}")

    def test_plan_settings(self):
        joined = "\n".join(self.code)
        for needle in ("model_name=core.BASE_MODEL", "revision=core.BASE_MODEL_REVISION", "use_exact_model_name=True",
                       "load_in_4bit=False", 'MANIFEST.get("run") != 3', 'MANIFEST["b2_status"].startswith("REVIEWED")',
                       'DATA / "run3" / "train.jsonl"', '"R3_val_hard_safe"', '"B2_hard_safe"',
                       "math.ceil(2 * N_TRAIN_ATTACK / 4)", "agenttrace-results-run3.json", "agenttrace-run3-lora-seed",
                       "PeftModel.from_pretrained(model,", "< 0.95", '"run2_adapter_reproduced": REPRODUCED',
                       "completion_only_loss=True", '"learning_rate": 1e-4', '"lora_r": 16', '"seeds": [42, 43, 44]'):
            self.assertIn(needle, joined)
        self.assertNotIn("core.TRAIN_MODEL", joined)
        self.assertNotIn("agenttrace-results-run2.json", joined)


NOTEBOOK_RUN4 = ROOT / "notebook" / "AgentTrace_Unsloth_run4.ipynb"


class Run4NotebookTest(unittest.TestCase):
    """Run 4's notebook (RUN4_PLAN.md): scoring only, run 3's cells with eight replaced."""

    def setUp(self):
        self.notebook = json.loads(NOTEBOOK_RUN4.read_text())
        self.run3 = json.loads(NOTEBOOK_RUN3.read_text())
        self.code = ["".join(c["source"]) for c in self.notebook["cells"] if c["cell_type"] == "code"]

    def test_up_to_date_and_parses(self):
        self.assertEqual(self.notebook, load_generator().render_run4(), "run: python notebook/make_notebook.py")
        for index, cell in enumerate(self.notebook["cells"]):
            if cell["cell_type"] == "code":
                ast.parse("".join(l for l in cell["source"] if not l.lstrip().startswith(("!", "%"))), f"cell {index}")

    def test_shared_cells_are_run3s(self):
        replaced = set(load_generator().RUN4_REPLACED)
        self.assertEqual(replaced, {0, 4, 6, 7, 8, 9, 10, 11})
        for index, (a, b) in enumerate(zip(self.notebook["cells"], self.run3["cells"], strict=True)):
            if index not in replaced:
                self.assertEqual(a, b, f"cell {index}")

    def test_detector_code_is_run3s(self):
        run3_code = "\n".join("".join(c["source"]) for c in self.run3["cells"] if c["cell_type"] == "code")
        for name in ("def timed(fn):", "def summary(detector, set_name):", "def load_base():",
                     "def eval_qwen(model, tokenizer, detector):"):
            mine = next(c for c in self.code if name in c)
            body = mine[mine.index(name):]
            self.assertIn(body.split("\ndef ")[0], run3_code, name)
        deberta_run3 = next(c for c in run3_code.split("\n# ") if c.startswith("8. Keyword rule"))
        self.assertIn(deberta_run3.strip(), "\n".join(self.code))

    def test_plan_settings(self):
        joined = "\n".join(self.code)
        for needle in ("model_name=core.BASE_MODEL", "revision=core.BASE_MODEL_REVISION", "use_exact_model_name=True",
                       "load_in_4bit=False", 'MANIFEST.get("run") != 4', '"v4_status", "b3_status"',
                       'DATA / "val_v4"', 'DATA / "hard_b3"', '"R3_val_hard_safe"', '"B3_hard_safe"',
                       'CUTOFF_ROWS = SETS["V4_hard_safe"] + SETS["R3_val_hard_safe"]',
                       "agenttrace-results-run4.json", "run3_adapters/agenttrace-run3-lora-seed42",
                       "run2_adapter/agenttrace-run2-lora-seed42", "PeftModel.from_pretrained(model,", "< 0.95",
                       'check_reproduced("qwen_base")', 'check_reproduced("deberta")', 'check_reproduced("keyword")',
                       "check_reproduced(RUN2_ADAPTER)", "check_reproduced(detector)", "for seed in (42, 43, 44):",
                       '"reproduced_run3_answers": REPRODUCED', '"training": None'):
            self.assertIn(needle, joined)
        for absent in ("SFTTrainer", "get_peft_model", "core.TRAIN_MODEL", "make_archive", "agenttrace-results-run3.json"):
            self.assertNotIn(absent, joined)


if __name__ == "__main__":
    unittest.main()
