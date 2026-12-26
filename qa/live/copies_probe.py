"""Temporary: who empties the clipboard when the person copies during a paste?"""
import subprocess, sys, tempfile, time
from pathlib import Path
import browser_keys as bk
from browser_keys import *
import win_clipboard, ctypes

from computer_use import Computer
first, second = commands("chrome", Path(tempfile.mkdtemp()))
opened = [subprocess.Popen(["notepad.exe"]), subprocess.Popen(first)]
desk = Desk("chrome", Computer(), of_windows(), WindowsShow(), held_key, Clock(time.monotonic, time.sleep))
desk.until(lambda: "A" in desk.rows(), "no chrome")
opened.append(subprocess.Popen(second))
desk.until(lambda: len(desk.rows()) == 2, "no second")
front = places("chrome")[0]
answers = []
ask = desk.ask
desk.ask = lambda act: answers.append(ask(act)) or answers[-1]
bad, outcomes = 0, {}
for number in range(200):
    before = desk.fields()["A"]
    wrong = try_copy_meanwhile(desk, front)
    after = desk.fields()["A"].partition("|")[0]
    page = "unchanged" if after == before.partition("|")[0] else "zz" if after.endswith("zz") else "copied just now" if after.endswith("copied just now") else after
    said = "nothing sent" if nothing_sent(answers[-1]) else "error" if answers[-1].startswith("error") else "sent"
    outcomes[page, said] = outcomes.get((page, said), 0) + 1
    if wrong or outcomes[page, said] <= 2:
        print("ROUND", number, wrong, page, said, answers[-1][:300], flush=True)
    bad += bool(wrong)
print("BAD", bad, "of 200", outcomes)
for each in opened:
    each.kill()
