"""The window the person is "using" while the agent works: one text field that reports, a JSON line each, its process, its text,
its keyboard focus and the mouse pointer. Tk, so it is the same on macOS, Windows and Linux and needs no permission.

  python background_front.py WIDTHxHEIGHT+X+Y
"""
import json
import os
import socket
import sys
import tkinter


def main() -> None:
    root = tkinter.Tk()
    root.title("Background test: front window")
    if root.tk.call("tk", "windowingsystem") == "x11":
        root.wm_client(socket.gethostname())  # only with it does Tk name the window's process, which the front reader needs
    root.geometry(sys.argv[1])
    text = tkinter.StringVar(root)
    entry = tkinter.Entry(root, textvariable=text, font=("TkDefaultFont", 18))
    entry.pack(fill="x", padx=20, pady=20)
    pointer = root.winfo_pointerxy()

    def say(kind: str, value: object) -> None:
        print(json.dumps({kind: value}), flush=True)

    def watch_pointer() -> None:
        nonlocal pointer
        now = root.winfo_pointerxy()
        if now != pointer:
            pointer = now
            say("pointer", now)
        root.after(50, watch_pointer)

    say("pid", os.getpid())  # a Windows venv's python.exe starts another process, so the caller's pid is not this one
    text.trace_add("write", lambda *_: say("text", text.get()))
    entry.bind("<FocusIn>", lambda _: say("focus", True))
    entry.bind("<FocusOut>", lambda _: say("focus", False))
    root.lift()
    root.after(300, entry.focus_force)
    watch_pointer()
    root.mainloop()


if __name__ == "__main__":
    main()
