"""On-screen desktop companion: a small animated character in a borderless,
always-on-top window with a speech bubble and a text box. Pure Tkinter."""

import math
import queue
import tkinter as tk

BG = "#010101"  # colour made see-through on Windows
BODY, BODY_DK, ACCENT = "#5b8def", "#3d6bd1", "#ffd166"
W, H = 320, 360

# state -> (status label shown under character)
STATES = {
    "sleeping": 'Zzz... say "Hey Doss"',
    "listening": "Listening...",
    "thinking": "Thinking...",
    "speaking": "",
    "idle": "",
}


class Companion(tk.Tk):
    def __init__(self, on_submit, on_reset=None, on_quit=None, voice=False, menu_items=()):
        super().__init__()
        self.on_submit, self.on_reset, self.on_quit = on_submit, on_reset, on_quit
        self.state_name = "idle" if not voice else "sleeping"
        self.bubble_text = "Hi! I'm Doss. Type below" + (' or say "Hey Doss".' if voice else ".")
        self.badge = ""              # small status line, e.g. eye control on
        self.state_listeners = []    # called on the Tk thread with each new state
        self.t = 0
        self._q: "queue.Queue" = queue.Queue()
        self._drag = (0, 0)

        self.title("NorwinDoss")
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(bg=BG)
        try:
            self.attributes("-transparentcolor", BG)  # Windows only
        except tk.TclError:
            pass
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{W}x{H}+{sw - W - 30}+{sh - H - 70}")

        self.canvas = tk.Canvas(self, width=W, height=H - 36, bg=BG, highlightthickness=0)
        self.canvas.pack()
        self.entry = tk.Entry(self, font=("Segoe UI", 10), relief="flat", bg="#ffffff")
        self.entry.pack(fill="x", padx=14, pady=(0, 8), ipady=4)
        self.entry.bind("<Return>", self._submit)

        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="Clear conversation", command=self._reset)
        for label, cmd in menu_items:
            self.menu.add_command(label=label, command=cmd)
        self.menu.add_separator()
        self.menu.add_command(label="Quit", command=self.quit_app)
        for w in (self.canvas,):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)
            w.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))
        self.bind("<Escape>", lambda e: self.quit_app())

        self.after(40, self._tick)
        self.after(50, self._pump)

    # ---- thread-safe API (call from any thread) -------------------------
    def set_state(self, state: str):
        self._q.put(("state", state))

    def say(self, text: str):
        """Replace the speech bubble text."""
        self._q.put(("say", text))

    def append(self, text: str):
        """Add to the speech bubble (for streaming replies)."""
        self._q.put(("append", text))

    def set_badge(self, text: str):
        self._q.put(("badge", text))

    def post(self, fn):
        self._q.put(("call", fn))

    # ---- internals -------------------------------------------------------
    def _pump(self):
        try:
            while True:
                kind, val = self._q.get_nowait()
                if kind == "state":
                    self.state_name = val
                    for fn in self.state_listeners:
                        fn(val)
                elif kind == "badge":
                    self.badge = val
                elif kind == "say":
                    self.bubble_text = val
                elif kind == "append":
                    self.bubble_text += val
                elif kind == "call":
                    val()
        except queue.Empty:
            pass
        self.after(50, self._pump)

    def _submit(self, _e=None):
        text = self.entry.get().strip()
        if text:
            self.entry.delete(0, "end")
            self.on_submit(text)

    def _reset(self):
        if self.on_reset:
            self.on_reset()
        self.say("Conversation cleared.")

    def quit_app(self):
        if self.on_quit:
            self.on_quit()
        self.destroy()

    def _drag_start(self, e):
        self._drag = (e.x_root - self.winfo_x(), e.y_root - self.winfo_y())

    def _drag_move(self, e):
        self.geometry(f"+{e.x_root - self._drag[0]}+{e.y_root - self._drag[1]}")

    def _tick(self):
        self.t += 1
        self.draw()
        self.after(40, self._tick)

    # ---- drawing -------------------------------------------------------
    def draw(self):
        c, t, st = self.canvas, self.t, self.state_name
        c.delete("all")
        self._draw_bubble()

        cx, base = W // 2, H - 36 - 30
        bob = 0 if st == "sleeping" else math.sin(t / 8) * 3
        cy = base - 60 + bob
        # shadow, body, belly
        c.create_oval(cx - 42, base - 6, cx + 42, base + 6, fill="#000000", stipple="gray25", outline="")
        c.create_oval(cx - 52, cy - 52, cx + 52, cy + 56, fill=BODY, outline=BODY_DK, width=3)
        c.create_oval(cx - 30, cy + 4, cx + 30, cy + 48, fill="#8fb2f7", outline="")
        # antenna with a glowing tip
        c.create_line(cx, cy - 52, cx + 8, cy - 74, fill=BODY_DK, width=3)
        glow = ACCENT if st in ("listening", "speaking") else "#9aa7c7"
        r = 7 + (2 * math.sin(t / 3) if st == "listening" else 0)
        c.create_oval(cx + 8 - r, cy - 74 - r, cx + 8 + r, cy - 74 + r, fill=glow, outline=BODY_DK, width=2)
        self._draw_eyes(cx, cy - 12)
        self._draw_mouth(cx, cy + 22)
        if st == "thinking":
            for i in range(3):
                on = (t // 6) % 3 == i
                c.create_oval(cx + 40 + i * 12, cy - 60, cx + 48 + i * 12, cy - 52,
                              fill="#333" if on else "#bbb", outline="")
        label = STATES.get(st, "")
        if label:
            c.create_text(cx, H - 36 - 10, text=label, font=("Segoe UI", 8), fill="#ffffff")
        if self.badge:
            c.create_text(14, H - 36 - 10, text=self.badge, anchor="w",
                          font=("Segoe UI", 8, "bold"), fill="#38d9ff")

    def _draw_eyes(self, cx, y):
        c, t, st = self.canvas, self.t, self.state_name
        for dx in (-20, 20):
            x = cx + dx
            if st == "sleeping" or (t % 120) < 4:  # asleep, or a blink
                c.create_line(x - 9, y, x + 9, y, fill="#1d2a4a", width=3)
                continue
            big = 13 if st == "listening" else 11
            c.create_oval(x - big, y - big, x + big, y + big, fill="white", outline="#1d2a4a", width=2)
            look = 5 * math.sin(t / 10) if st == "thinking" else 0
            c.create_oval(x - 5 + look, y - 5, x + 5 + look, y + 5, fill="#1d2a4a", outline="")

    def _draw_mouth(self, cx, y):
        c, st = self.canvas, self.state_name
        if st == "speaking":
            h = 4 + abs(math.sin(self.t / 2)) * 9
            c.create_oval(cx - 11, y - h / 2, cx + 11, y + h / 2, fill="#1d2a4a", outline="")
        elif st == "sleeping":
            c.create_line(cx - 8, y, cx + 8, y, fill="#1d2a4a", width=2)
        else:
            c.create_arc(cx - 14, y - 12, cx + 14, y + 8, start=200, extent=140,
                         style="arc", outline="#1d2a4a", width=3)

    def _draw_bubble(self):
        text = self.bubble_text[-420:]
        if not text:
            return
        c = self.canvas
        item = c.create_text(W // 2, 14, text=text, width=W - 56, anchor="n",
                             font=("Segoe UI", 10), fill="#222")
        x0, y0, x1, y1 = c.bbox(item)
        y1 = min(y1, 170)
        c.create_rectangle(x0 - 12, y0 - 8, x1 + 12, y1 + 8, fill="#fffbe6",
                           outline="#555", width=2, tags="bub")
        c.create_polygon(W // 2 - 10, y1 + 8, W // 2 + 10, y1 + 8, W // 2, y1 + 24,
                         fill="#fffbe6", outline="#555", width=2)
        c.create_line(W // 2 - 8, y1 + 8, W // 2 + 8, y1 + 8, fill="#fffbe6", width=3)
        c.tag_lower("bub")
        c.tag_raise(item)
