import subprocess, sys, time, re
sys.path[:0] = ["bridge"]
from openskydive_bridge import instant
def show(what):
    asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()
    said = subprocess.run(["lsappinfo", "info", "-only", "pid", asn], capture_output=True, text=True).stdout
    read = instant.desktop_target_reader()()
    print(what, "| nsworkspace", instant._mac_nsworkspace_front(), "| lsappinfo", re.findall(r"\d+", said)[:1], "| reader", read and (read.app, read.title), flush=True)
def opens(*a): subprocess.run(["open", *a], check=True); time.sleep(5)
open("/tmp/one.txt", "w").write("one")
show("start"); opens("-a", "TextEdit", "/tmp/one.txt"); show("TextEdit"); opens("-a", "Calculator"); show("Calculator")
opens("-a", "TextEdit", "/tmp/one.txt"); show("TextEdit again"); subprocess.run(["pkill", "-x", "TextEdit"]); time.sleep(2); show("TextEdit ended")
opens("-a", "TextEdit", "/tmp/one.txt"); show("TextEdit reopened")
