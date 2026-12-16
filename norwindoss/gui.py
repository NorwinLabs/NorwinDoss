"""Doss's Tk shell: owns the Tk main loop, the right-click menu, calibration and other
windows, and a thread-safe queue for the rest of the app.

Doss's on-screen presence is the liquid-glass island at the top of the screen
(`island.py`); the shell itself stays invisible. Where the island can't run (not
Windows, or turned off in Settings) the shell shows a plain little chat window
instead, so Doss is always reachable by typing.
"""

import queue
import tkinter as tk
from typing import Optional

STATUS = {
    "sleeping": 'Say "Hey Doss"',
    "listening": "Listening…",
    "thinking": "Thinking…",
    "speaking": "Speaking…",
    "idle": "",
}


class Shell(tk.Tk):
    def __init__(self, on_submit, on_reset=None, on_quit=None, voice=False, menu_items=()):
        super().__init__()
        self.on_submit, self.on_reset, self.on_quit = on_submit, on_reset, on_quit
        self.voice = voice
        self.state_name = "sleeping" if voice else "idle"
        self.state_listeners = []    # called on the Tk thread with each new state
        self.view = None             # the island (thread-safe say/append/set_state/set_badge)
        self._q: "queue.Queue" = queue.Queue()
        self._chat: Optional["_ChatWindow"] = None
        self.title("NorwinDoss")
        self.withdraw()

        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="Type to Doss", command=self.start_typing)
        self.menu.add_command(label="Clear conversation", command=self._reset)
        for label, cmd in menu_items:
            self.menu.add_command(label=label, command=cmd)
        self.menu.add_separator()
        self.menu.add_command(label="Quit Doss", command=self.quit_app)
        self.after(30, self._pump)

    # ---- thread-safe API (call from any thread) -------------------------
    def set_state(self, state: str):
        if self.view:
            self.view.set_state(state)
        self._q.put(("state", state))

    def say(self, text: str):
        """Show a message (replaces the current one)."""
        if self.view:
            self.view.say(text)
        self._q.put(("say", text))

    def append(self, text: str):
        """Add to the current message (streaming replies)."""
        if self.view:
            self.view.append(text)
        self._q.put(("append", text))

    def set_badge(self, text: str):
        if self.view:
            self.view.set_badge(text)
        self._q.put(("badge", text))

    def post(self, fn):
        self._q.put(("call", fn))

    def popup_menu(self):
        """Show the menu at the mouse pointer (Tk thread)."""
        x, y = self.winfo_pointerxy()
        try:
            self.menu.tk_popup(x, y)
        finally:
            self.menu.grab_release()

    def start_typing(self):
        if self.view:
            self.view.start_typing()
        elif self._chat:
            self._chat.focus_entry()

    def show_chat_window(self, note: str = ""):
        """Plain fallback UI for when the glass island isn't available."""
        if self._chat is None:
            self._chat = _ChatWindow(self)
            if note:
                self._chat.set_text(note)

    # ---- internals -------------------------------------------------------
    def _pump(self):
        try:
            while True:
                kind, val = self._q.get_nowait()
                if kind == "state":
                    self.state_name = val
                    for fn in self.state_listeners:
                        fn(val)
                    if self._chat:
                        self._chat.set_status(STATUS.get(val, ""))
                elif kind == "say" and self._chat:
                    self._chat.set_text(val)
                elif kind == "append" and self._chat:
                    self._chat.add_text(val)
                elif kind == "badge" and self._chat:
                    self._chat.set_badge(val)
                elif kind == "call":
                    val()
        except queue.Empty:
            pass
        self.after(30, self._pump)

    def _reset(self):
        if self.on_reset:
            self.on_reset()
        self.say("Conversation cleared.")

    def quit_app(self):
        if self.on_quit:
            self.on_quit()
        if self.view:
            self.view.close()
        self.destroy()


class _ChatWindow(tk.Toplevel):
    def __init__(self, shell: Shell):
        super().__init__(shell)
        self.shell = shell
        self.title("Doss")
        self.configure(bg="#111826")
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", shell.quit_app)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"360x240+{sw - 390}+{sh - 320}")
        top = tk.Frame(self, bg="#111826")
        top.pack(fill="x", padx=12, pady=(10, 0))
        self.status = tk.Label(top, bg="#111826", fg="#7fdcff", font=("Segoe UI", 9))
        self.status.pack(side="left")
        self.badge = tk.Label(top, bg="#111826", fg="#38d9ff", font=("Segoe UI", 9, "bold"))
        self.badge.pack(side="right")
        self.text = tk.Label(self, bg="#111826", fg="#e8eefc", font=("Segoe UI", 10),
                             justify="left", anchor="nw", wraplength=330)
        self.text.pack(fill="both", expand=True, padx=12, pady=8)
        self.entry = tk.Entry(self, font=("Segoe UI", 10), relief="flat", bg="#1d2a44",
                              fg="#ffffff", insertbackground="#7fdcff")
        self.entry.pack(fill="x", padx=12, pady=(0, 12), ipady=5)
        self.entry.bind("<Return>", self._submit)
        for w in (self, self.text, self.status):
            w.bind("<Button-3>", lambda e: shell.popup_menu())
        self.set_status(STATUS.get(shell.state_name, ""))
        self._buf = ""

    def _submit(self, _e=None):
        t = self.entry.get().strip()
        if t:
            self.entry.delete(0, "end")
            self.shell.on_submit(t)

    def focus_entry(self):
        self.deiconify()
        self.entry.focus_force()

    def set_status(self, s):
        self.status.configure(text=s)

    def set_badge(self, s):
        self.badge.configure(text=s)

    def set_text(self, s):
        self._buf = s
        self.text.configure(text=s[-600:])

    def add_text(self, s):
        self.set_text(self._buf + s)
