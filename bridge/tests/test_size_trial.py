from unittest.mock import Mock

import pytest

from tests import live_window_size as trial


@pytest.mark.asyncio
async def test_personal_desktop_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(RuntimeError, match="manual hosted"):
        await trial.test_window_size()


@pytest.mark.parametrize("kind", ["minimize", "maximize", "restore"])
@pytest.mark.parametrize("problem", ["handle", "process", "wrong size", "ok"])
def test_verify_the_same_window(kind: str, problem: str) -> None:
    view = Mock()
    view.named_window.return_value = {"handle": (7, 4), "process": (8, 3)}.get(problem, (7, 3))
    observed = "minimize" if kind != "minimize" else "maximize"
    if problem != "wrong size":
        observed = kind
    view._user32.IsZoomed.return_value = observed == "maximize"
    view._user32.IsIconic.return_value = observed == "minimize"
    assert trial.verified(view, (7, 3), kind) == (problem == "ok")
