"""The diagnostic typed log: fixed fields only, no text, the result unchanged."""
import asyncio, json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sdk_typed_log  # noqa: E402


class R:
    def __init__(self, raw):
        self.raw = raw

    def model_dump(self, **_):
        return self.raw


class TypedLog(unittest.TestCase):
    def test_fields_and_no_text(self):
        raw = {"isError": True, "content": [{"type": "text", "text": "SECRET-TASK-TEXT at (12, 34)"}],
               "_meta": {"computer-use": {"receipts": [], "failure": {
                   "code": "element_not_found", "target": "Element", "effect": "none", "message": "SECRET",
                   "impact": {"attempts": [{"dispatch": "notDispatched", "actual": None}]}}}}}
        with tempfile.TemporaryDirectory() as d:
            async def call(_n, _a):
                return R(raw)
            out = asyncio.run(sdk_typed_log.wrap(d, call)("computer_use", {"code": "computer.click(at=(1,2))"}))
            self.assertIs(out.raw, raw)
            text = (Path(d) / "sdk-results.jsonl").read_text()
        self.assertNotIn("SECRET", text)
        row = json.loads(text)
        self.assertNotIn("12", json.dumps({k: v for k, v in row.items() if k not in ("t", "ms")}))
        self.assertEqual((row["code"], row["target"], row["effect"], row["receipts"], row["isError"]),
                         ("element_not_found", "Element", "none", 0, True))
        self.assertEqual((row["impact"], row["attempts"], row["dispatch"], row["actual_null"]),
                         (True, 1, ["notDispatched"], [True]))

    def test_free_text_codes_are_masked(self):
        row = sdk_typed_log.typed("computer_use", {"_meta": {"computer-use": {"failure": {"code": "Path /home/x"}}}})
        self.assertEqual(row["code"], "other")
        for field in ("code", "target", "effect"):          # only declared values: a lowercase phrase is "other"
            row = sdk_typed_log.typed("computer_use", {"_meta": {"computer-use": {"failure": {
                field: "the_answer_is_paris", "impact": {"attempts": [{"dispatch": "the_answer", "actual": {
                    "coverage": "the_answer"}}]}}, "progress": {"completion": "the_answer"}}}})
            self.assertNotIn("answer", json.dumps(row), field)
        row = sdk_typed_log.typed("computer_use", {"_meta": {"computer-use": {"failure": {"code": {"x": 1},
                                  "effect": ["none"]}, "receipts": [{"intent": ["click"], "status": {}}]}}})
        self.assertEqual((row["code"], row["effect"], row["intents"], row["statuses"]),
                         ("other", "other", ["other"], ["other"]))

    def test_failures_pass_through_unchanged(self):
        class Boom(Exception):
            pass

        async def raising(_name, _inputs):
            raise Boom()
        with tempfile.TemporaryDirectory() as d:
            wrapped = sdk_typed_log.wrap(d, raising)
            with self.assertRaises(Boom):
                asyncio.run(wrapped("computer_use", {}))

        class Unreadable:
            isError = False

            def model_dump(self, **_):
                raise Boom()
        same = Unreadable()

        async def odd(_name, _inputs):
            return same
        with tempfile.TemporaryDirectory() as d:
            self.assertIs(asyncio.run(sdk_typed_log.wrap(d, odd)("computer_use", {})), same)
            self.assertFalse((Path(d) / "sdk-results.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
