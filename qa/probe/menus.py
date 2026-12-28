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
    print(subprocess.check_output(["sw_vers"], text=True))
    desktop = ComputerUseDesktop()
    await desktop.prepare()
    async def ask(code):
        got = await desktop.call("Probe", "import time\n" + code)
        for block in got.get("content", []):
            print(block.get("text", block.get("type"))) if isinstance(block, dict) else print(getattr(block, "text", block))
        sys.stdout.flush()
    folder = Path(tempfile.mkdtemp()); note = folder / "note.txt"; note.write_text("test")
    subprocess.run(["open", "-a", "TextEdit", str(note)], check=True); time.sleep(3); bounds()
    await ask("print([m for m in dir(computer) if not m.startswith('_')]); print([m for m in dir(computer.app('TextEdit')) if not m.startswith('_')])")
    await ask("cat = computer.list_windows(app_name='TextEdit'); print(cat)")
    await ask(READ.format(app="TextEdit", paths=[["Window"], ["Window", "Move & Resize"], ["Window", "Full Screen Tile"], ["View"]]))
    for path, item in ((["Window", "Move & Resize"], "Left"), (["Window", "Move & Resize"], "Right"), (["Window", "Move & Resize"], "Return to Previous Size"), (["Window"], "Fill"), (["View"], "Enter Full Screen"), (["View"], "Exit Full Screen")):
        print("=== press", path, item)
        await ask(PRESS.format(app="TextEdit", path=path, item=item)); time.sleep(2); bounds()
    subprocess.run(["pkill", "-x", "TextEdit"]); time.sleep(2)
    subprocess.run(["open", "-a", "TextEdit", str(note), "--args", "-AppleLanguages", "(zh-Hans)"], check=True); time.sleep(3)
    await ask(READ.format(app="TextEdit", paths=[["窗口"], ["窗口", "移动与调整大小"], ["窗口", "移动和调整大小"], ["显示"], ["视图"]]))
    subprocess.run(["open", "-a", "Safari"], check=True); time.sleep(6); bounds()
    await ask(READ.format(app="Safari", paths=[["Window"], ["Window", "Move & Resize"], ["View"]]))
    subprocess.run(["open", "-a", "Calculator"], check=True); time.sleep(4); bounds()
    await ask(READ.format(app="Calculator", paths=[["Window"], ["Window", "Move & Resize"], ["View"]]))
    await desktop.close()

asyncio.run(main())
