import asyncio, subprocess, sys, tempfile, time
from pathlib import Path
from openskydive_bridge.real_desktop import ComputerUseDesktop

READ = """
app = computer.app({app!r})
for path in {paths!r}:
    print('=== ', path)
    try:
        t0 = time.perf_counter()
        print(app.read(view='tree', menu_path=path, full=True).text)
        print('took', time.perf_counter() - t0)
    except Exception as error:
        print(type(error).__name__, error)
"""
PRESS = """
app = computer.app({app!r})
menu = app.read(view='tree', menu_path={path!r}, full=True)
rows = [line.strip().partition(' ') for line in menu.text.split(chr(10))]
keys = [(int(k), t) for k, _, t in rows if k.isdecimal() and t.startswith('menu item ' + {item!r})]
print(keys)
if len(keys) == 1:
    print(app.element(keys[0][0]).perform_action('AXPress'))
"""

def bounds():
    print(subprocess.run(["swift", "qa/probe/bounds.swift"], capture_output=True, text=True).stdout, flush=True)

async def main():
    desktop = ComputerUseDesktop()
    await desktop.prepare()
    async def ask(code):
        t0 = time.perf_counter()
        got = await desktop.call("Probe", "import time\n" + code)
        for block in got.get("content", []):
            print(str(block.get("text", block.get("type")))[:3500])
        print("call took", round(time.perf_counter() - t0, 2), flush=True)
    folder = Path(tempfile.mkdtemp()); note = folder / "note.txt"; note.write_text("test")
    press = PRESS.replace("t.startswith('menu item ' + {item!r})", "t.partition(', Shortcut')[0] == 'menu item ' + {item!r}").replace("print(app.element(keys[0][0]).perform_action('AXPress'))", "app.element(keys[0][0]).perform_action('AXPress')")
    async def go(app, path, item):
        print("=== press", app, path, item)
        await ask(press.format(app=app, path=path, item=item)); time.sleep(1.5); bounds()
    subprocess.run(["open", "-a", "TextEdit", str(note)], check=True); time.sleep(3); bounds()
    await ask(READ.format(app="TextEdit", paths=[["窗口"], ["Nothing"]]))
    tile = ["Window", "Move & Resize"]
    for path, item in ((tile, "Left"), (tile, "Left"), (tile, "Right"), (tile, "Return to Previous Size"), (["Window"], "Fill"), (["Window"], "Fill"), (tile, "Return to Previous Size"), (tile, "Return to Previous Size"), (["Window"], "Minimize")):
        await go("TextEdit", path, item)
    subprocess.run(["pkill", "-x", "TextEdit"]); time.sleep(2)
    subprocess.run(["open", "-a", "TextEdit", str(note), "--args", "-AppleLanguages", "(zh-Hans)"], check=True); time.sleep(3); bounds()
    await ask("print(computer.list_windows(app_name='文本编辑')); print(computer.list_windows(app_name='TextEdit'))")
    await ask(READ.format(app="文本编辑", paths=[["窗口"], ["显示"], ["视图"]]))
    subprocess.run(["open", "-a", "Calculator"], check=True); time.sleep(3)
    await go("Calculator", tile, "Left")
    subprocess.run(["open", "-a", "Finder", str(folder)], check=True); time.sleep(3)
    await go("Finder", tile, "Right")
    await ask(READ.format(app="Finder", paths=[["View"]]))
    await desktop.close()

asyncio.run(main())
