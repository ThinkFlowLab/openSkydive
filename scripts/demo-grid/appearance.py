# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright"]
# ///
"""Screenshots the pill and the panel for the Appearance section of docs/using.md, from `npx vite` and its scripted agent.

  npx vite --port 1420 &   then   uv run scripts/demo-grid/appearance.py
"""

from pathlib import Path

from playwright.sync_api import Locator, Page, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "assets" / "appearance"
URL = "http://localhost:1420/"
TASK = "Export the Q3 revenue sheet as a PDF to my Desktop"
PAD = 20


def shoot(page: Page, part: Locator, name: str) -> None:
    box = part.bounding_box()
    if box is None:
        raise RuntimeError(f"{name}: the overlay is not on screen")
    clip = {"x": box["x"] - PAD, "y": max(0, box["y"] - PAD), "width": box["width"] + 2 * PAD, "height": box["height"] + 2 * PAD}
    page.screenshot(path=str(OUT / name), clip=clip)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 760, "height": 560}, device_scale_factor=2, permissions=[])
        page.goto(URL)
        page.get_by_placeholder("Say or type what to do").fill(TASK)
        page.keyboard.press("Enter")
        page.get_by_text("Choosing PDF").wait_for()
        shoot(page, page.locator(".glass").first, "pill.png")
        page.get_by_role("button", name="Expand").click()
        page.get_by_text("Saved Q3-revenue.pdf to Desktop").first.wait_for()
        page.wait_for_timeout(400)
        shoot(page, page.locator('[data-part="panel"]'), "panel.png")
        browser.close()


if __name__ == "__main__":
    main()
