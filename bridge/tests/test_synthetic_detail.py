from unittest.mock import AsyncMock

import pytest

from openskydive_bridge.aimed_agent import AimedAgent, _READ_FROM
from openskydive_bridge.plan_steps import element_read_code


@pytest.mark.asyncio
@pytest.mark.parametrize("line", ["12 text (collapsed) OSDScrollMarkerParagraph", "13 button OSDScrollMarkerParagraph", "12 text wrong"])
@pytest.mark.parametrize("marker", [True, False])
async def test_only_the_synthetic_paragraph_is_read(line: str, marker: bool, capsys: pytest.CaptureFixture[str]) -> None:
    result = "OSDScrollMarkerParagraph\nActions: AXShowMenu\nscroll requested\nother"
    lookup = AsyncMock(return_value=result)
    read = _READ_FROM.search("Window 12 x; computer.app('browser').read(window=12).") if marker else None
    await AimedAgent._detail(lookup, line, read)
    if marker and line.endswith("Paragraph") and "text" in line:
        lookup.assert_awaited_once_with(element_read_code("browser", 12))
        assert capsys.readouterr().err.splitlines() == ["ScrollMarker " + part for part in result.splitlines()[:3]]
    else:
        lookup.assert_not_awaited()
