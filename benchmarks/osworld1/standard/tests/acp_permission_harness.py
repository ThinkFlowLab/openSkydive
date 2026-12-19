"""Test harness, not a test: the real acp_agent Server loop (serve, Agent, reader, writer) over this process's own
stdio, with a stand-in session whose run raises openSkydive questions (two, or those in $OSD_TEST_QUESTIONS)
through session.ask. Writes what each question resolved to, and the questions the agent resolved as declines on
cancel, as JSON to $OSD_TEST_RESULT. Run with -B -I. No desktop, port, model or network."""
import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import acp_agent as A  # noqa: E402

QUESTIONS = (("Take over the mouse and keyboard to click", "Take over"),
             ("Submit the form by pressing Enter", "Submit"))
if os.environ.get("OSD_TEST_QUESTIONS"):            # a JSON file of [question, label] pairs, read as the bridge's are
    with open(os.environ["OSD_TEST_QUESTIONS"], "rb") as fh:
        QUESTIONS = [tuple(pair) for pair in json.loads(fh.read())]
RESULT = os.environ["OSD_TEST_RESULT"]
record = {"answers": [], "declined_on_cancel": []}


def dump():
    with open(RESULT, "w") as fh:
        json.dump(record, fh)


class RecordingAgent(A.Agent):
    def unanswered(self):
        record["declined_on_cancel"] += [rid for rid, future in self.pending.items() if not future.done()]
        super().unanswered()
        dump()


class Session:
    def __init__(self, *args):
        self.ask, self.questions_asked, self.questions_approved = None, 0, 0

    async def open(self):
        pass

    async def run(self, text):
        try:
            for question, label in QUESTIONS:
                self.questions_asked += 1
                allow = await self.ask(question, label)
                record["answers"].append(allow)
                self.questions_approved += 1 if allow is True else 0
        except asyncio.CancelledError:
            record["answers"].append("cancelled")
            raise
        finally:
            dump()
        return "done"

    def cancel(self):
        return True

    async def close(self):
        dump()


def main():
    A.Agent = RecordingAgent                        # serve() builds the agent by this name
    proto_in, proto_out = os.fdopen(os.dup(0), "rb"), os.fdopen(os.dup(1), "wb")
    scratch = Path(os.environ["OSD_TEST_SCRATCH"])
    return asyncio.run(A.serve({}, {}, {}, scratch, Session, proto_in, proto_out))


if __name__ == "__main__":
    code = main()
    sys.stderr.flush()
    os._exit(code)
