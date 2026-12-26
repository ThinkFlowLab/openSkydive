import json, os, subprocess, sys, tempfile, time
sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "bridge")]
from computer_use import Computer
from openskydive_bridge.instant import desktop_target_reader
profile = tempfile.mkdtemp()
def page(t): return "data:text/html,<title>" + t + "</title><body style='height:4000px'>" + t
flags = ["google-chrome", "--no-sandbox", f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check", "--force-renderer-accessibility", "--new-window"]
subprocess.Popen([*flags, page("Other")]); time.sleep(5)
subprocess.Popen([*flags, page("One"), page("Two"), page("Three")]); time.sleep(4)
def titles(): return subprocess.run("for w in $(xdotool search --onlyvisible --class chrome); do echo $w $(xdotool getwindowname $w); done; echo active $(xdotool getactivewindow getwindowname)", shell=True, capture_output=True, text=True).stdout
print(titles()); print("reader", desktop_target_reader("linux")())
c = Computer()
def tried(name, code):
    t = time.time()
    try:
        r = eval(code, {"c": c})
        print(f"== {name} {time.time()-t:.2f}s\n{str(getattr(r, 'text', r))[:1500]}")
    except Exception as e:
        print(f"== {name} {time.time()-t:.2f}s {type(e).__name__}: {str(e)[:500]}")
    print(titles(), flush=True)
tried("apps", "[a for a in c.list_apps() if 'hrom' in str(a)]")
tried("list_windows", "c.list_windows(app_name='Google Chrome')")
tried("title", "c.app(window_title='One - Google Chrome').read(view='tree')")
for name in ("chrome", "google-chrome", "Google Chrome"):
    tried("app " + name, f"c.app({name!r}).read(view='tree')")
tried("key", "c.app('Google Chrome').press_key('ctrl+tab')")
tried("key again", "c.app('Google Chrome').press_key('ctrl+tab')")
tried("full", "c.app('Google Chrome').read(view='tree', full=True)")
