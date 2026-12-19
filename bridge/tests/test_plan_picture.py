"""After a plan placed by points, run_plan gives back the window's picture, so the model needs no read to go on.

A for-loop of clicks in computer_use ends with a picture (the code reads one); a plan that did not would cost a
model turn more to read the window again, which is why plans were not cheaper (GPU round 3).
"""

from openskydive_bridge.jiuwen_tools import PlanState, RunPlanTool
from openskydive_bridge.plan_runner import PlanRun

from .test_plan_region import FAST, Canvas, Pictures, tap
from .test_plan_runner import instant, plan


def kinds(log):  # noqa: D103
    return [kind for kind, _ in log]


async def test_a_plan_of_points_ends_with_the_windows_picture_taken_after_its_last_step():
    canvas = Canvas()
    outcome = await PlanRun(canvas, sleep=instant, timeouts=FAST, frames=Pictures(canvas))(
        plan(tap(40, 30), tap(80, 60, title="Tap the moon")))
    assert outcome.complete and outcome.picture is not None
    order = kinds(canvas.log)
    assert order[-1] == "picture" and "act" in order and order.index("picture", len(order) - 1) > max(
        i for i, kind in enumerate(order) if kind == "act")
    assert outcome.picture.on_screen is not False


async def test_a_plan_placed_by_elements_only_reads_no_picture():
    from .test_plan_runner import Calculator

    calc = Calculator()
    step = {"kind": "click", "title": "Press 7", "element": 9, "label": "7", "expect": {"kind": "none"}}
    pictures = Pictures(calc)
    outcome = await PlanRun(calc, sleep=instant, timeouts=FAST, frames=pictures)(plan(step))
    assert outcome.picture is None and "picture" not in kinds(calc.log)


async def test_a_plan_that_finished_the_task_reads_no_picture():
    from .test_plan_runner import press

    canvas = Canvas()
    outcome = await PlanRun(canvas, sleep=instant, timeouts=FAST, frames=Pictures(canvas))(
        plan(tap(40, 30, expect={"kind": "none"}), press(9, "7", "7"), done=True, summary="It shows 7."))
    assert outcome.finished and outcome.picture is None
    assert "picture" not in kinds(canvas.log)  # a step with no region_change check takes none either


async def test_no_picture_to_be_had_leaves_the_plan_as_it_was():
    canvas = Canvas()
    frames = Pictures(canvas, answers=[None, None, "Not run: the run is paused."])
    outcome = await PlanRun(canvas, sleep=instant, timeouts=FAST, frames=frames)(plan(tap(40, 30)))
    assert outcome.complete and outcome.picture is None


async def test_run_plan_hands_the_picture_to_the_model_as_an_image_after_its_text():
    canvas = Canvas()
    tool = RunPlanTool(lambda: canvas, PlanState(), frames=lambda: Pictures(canvas))
    output = await tool.invoke(plan(tap(40, 30)))
    images = output.data.get("multimodal")
    assert images and images[0]["type"] == "image" and images[0]["data_url"].startswith("data:image/png;base64,")
    assert "picture" in tool.render_for_llm(output) and "attached" in tool.render_for_llm(output)


async def test_no_picture_is_read_by_name_after_the_app_quit():
    """A read by name would open the app again (restart.py): after the app quit, the plan reads nothing more."""
    from openskydive_bridge.plan_runner import Reply

    from .test_plan_region import runner
    from .test_plan_runner import STALE

    class QuitsOnClick(Canvas):
        async def read(self, code):
            if code == "print(computer.list_apps())":
                self.log.append(("list_apps", code))
                return Reply(True, "app=0 'Other' (background app)")
            return await super().read(code)

        async def act(self, title, code, *, risky=False, ready=None):
            if ready is not None:
                await ready()
            self.log.append(("act", code))
            return Reply(False, STALE)

    canvas = QuitsOnClick()
    outcome = await runner(canvas)(plan(tap(40, 30)))
    log = kinds(canvas.log)
    assert "The app was not read again" in outcome.text, outcome.text
    assert log[log.index("list_apps"):] == ["list_apps"], log
    assert outcome.picture is None
