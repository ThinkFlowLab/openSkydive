import pytest

from openskydive_bridge.commands.sound import Level
from tests.live_output import check_output
from tests.test_sound import FakeSound


@pytest.mark.asyncio
@pytest.mark.parametrize("muted", [True, False])
async def test_exercising_the_output_restores_the_original_settings(muted: bool) -> None:
    device = FakeSound(57, muted)
    await check_output(device)
    assert device.now == Level(57, muted)
    assert device.set[:3] == (["57 to 30", "muted", "30 to 40"] if muted else ["57 to 30", "30 to 40", "40 to 30"])


@pytest.mark.asyncio
async def test_a_failed_check_restores_volume_and_mute() -> None:
    class BrokenMute(FakeSound):
        def set_muted(self, muted: bool) -> None:
            if not muted:
                super().set_muted(muted)

    device = BrokenMute(63, False)
    with pytest.raises(AssertionError):
        await check_output(device)
    assert device.now == Level(63, False)


@pytest.mark.asyncio
@pytest.mark.parametrize("muted", [True, False])
async def test_a_failed_volume_restore_leaves_the_runner_muted(muted: bool) -> None:
    class DroppedRestore(FakeSound):
        def set_percent(self, wanted: int, now: int) -> None:
            if wanted != 12:
                super().set_percent(wanted, now)

    device = DroppedRestore(12, muted)
    with pytest.raises(AssertionError):
        await check_output(device)
    assert device.now == Level(30, True)
