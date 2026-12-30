# SPDX-License-Identifier: MIT
import math

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from profiles import SIZE, bounded, pressure

# System theme owns controls, focus rings, colors and type size.
CSS = b"""
.muted {opacity:0.80;}
.number {font-size:1.28em; font-weight:bold;}
.title {font-size:1.6em; font-weight:bold;}
.section {font-weight:bold;}
"""
V = Gtk.Orientation.VERTICAL
H = Gtk.Orientation.HORIZONTAL


def style(w, name):
    w.get_style_context().add_class(name)
    return w


def label(text="", css="", wrap=0):
    w = Gtk.Label(label=text, xalign=0)
    if css:
        style(w, css)
    if wrap:
        w.set_max_width_chars(wrap)
        w.set_line_wrap(True)
        w.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    return w


def box(vertical=True, gap=10, css="", pad=0):
    w = Gtk.Box(orientation=V if vertical else H, spacing=gap)
    if css:
        style(w, css)
    if pad:
        w.set_border_width(pad)
    return w


def pack(b, w, grow=False):
    b.pack_start(w, grow, grow, 0)
    return w


def row(*items, gap=9):
    w = box(False, gap)
    for i in items:
        if isinstance(i, tuple):
            pack(w, i[0], True)
        elif i is None:
            pack(w, Gtk.Box(), True)
        else:
            pack(w, i)
    return w


def button(text, callback, css=""):
    w = Gtk.Button(label=text)
    w.connect("clicked", lambda *_: callback())
    if css:
        style(w, css)
    return w


def combo(items=None):
    w = Gtk.ComboBoxText()
    for cell in w.get_cells():
        if isinstance(cell, Gtk.CellRendererText):
            cell.set_property("ellipsize", Pango.EllipsizeMode.END)
            cell.set_property("max-width-chars", 32)
    if items:
        for i, k in items.items():
            w.append(i, k)
        w.set_active(0)
    return w


def spin(lo, hi, n=0, step=1):
    w = Gtk.SpinButton.new_with_range(lo, hi, step)
    w.set_numeric(True)
    w.set_digits(n)
    w.set_width_chars(max(3, len(str(hi)) + n))
    return w


def section(title):
    body = box(gap=10)
    if title:
        pack(body, label(title, "section"))
    return body


def ink(c, s, a=1):
    if isinstance(s, str):
        s = tuple(v / 255.0 for v in bytes.fromhex(s))
    c.set_source_rgba(*s, a)


def mix(first, second, t):
    return tuple(a * (1 - t) + b * t for a, b in zip(first, second, strict=True))


def palette(widget):
    context = widget.get_style_context()

    def rgb(name, default):
        found, v = context.lookup_color(name)
        return (v.red, v.green, v.blue) if found else default

    text = context.get_color(Gtk.StateFlags.NORMAL)
    fg = (text.red, text.green, text.blue)
    fallback = (0.09,) * 3 if sum(fg) > 1.5 else (0.98,) * 3
    bg = rgb("theme_base_color", fallback)
    accent = rgb("theme_selected_bg_color", fg)
    if sum(abs(c - d) for c, d in zip(bg, accent, strict=True)) < 0.65:
        accent = mix(accent, fg, 0.46)
    return bg, fg, accent


def rect(c, x, y, w, h, r=0):
    if not r:
        c.rectangle(x, y, w, h)
        return
    r = min(r, w / 2, h / 2)
    c.new_sub_path()
    for i, (cx, cy) in enumerate(
        ((x + w - r, y + r), (x + w - r, y + h - r), (x + r, y + h - r), (x + r, y + r))
    ):
        c.arc(cx, cy, r, (i - 1) * math.pi / 2, i * math.pi / 2)
    c.close_path()


def line(c, x, y, x1, y1, color, size=1):
    ink(c, color)
    c.set_line_width(size)
    c.move_to(x, y)
    c.line_to(x1, y1)
    c.stroke()


def text(c, s, x, y, color, size=12):
    c.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    c.set_font_size(size)
    ext = c.text_extents(s)
    ink(c, color)
    c.move_to(x - ext.width / 2 - ext.x_bearing, y + ext.height / 2)
    c.show_text(s)
    c.new_path()


class Canvas(Gtk.DrawingArea):
    def __init__(self, width=240, height=170):
        super().__init__()
        self.set_size_request(width, height)
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.connect(
            "draw", lambda w, c: self.paint(c, w.get_allocated_width(), w.get_allocated_height())
        )
        self.connect("button-press-event", self.press)
        self.connect("motion-notify-event", self.move)
        self.connect("button-release-event", self.release)
        self.drag = None

    def press(self, w, e):
        pass

    def move(self, w, e):
        pass

    def release(self, w, e):
        self.drag = None

    def base(self, c, w, h):
        self.bg, self.fg, self.accent = palette(self)
        self.subtle = mix(self.bg, self.fg, 0.16)
        self.dim = mix(self.bg, self.fg, 0.72)
        rect(c, 0.5, 0.5, w - 1, h - 1)
        ink(c, self.bg)
        c.fill_preserve()
        ink(c, self.subtle)
        c.set_line_width(1)
        c.stroke_preserve()
        c.clip()


class Area(Canvas):
    def __init__(self, tablet, change):
        super().__init__(248, 163)
        self.tablet, self.change = tablet, change
        self.bounds = (1, 1)
        self.region = (0, 0, 1, 1)
        self.fitted = None
        self.monitors = []
        self.xy = None
        self.frame = None
        self.get_accessible().set_name(
            "Выбор области планшета" if tablet else "Выбор области экрана"
        )
        self.set_tooltip_text(
            "Протяните рамку, чтобы задать область. С угла можно менять размер. Двойной щелчок вернёт всю область."
        )

    def paint(self, c, w, h):
        self.base(c, w, h)
        W, H = self.bounds
        a, b = SIZE if self.tablet else self.bounds
        scale = min((w - 74) / a, (h - 67) / b)
        fw, fh = a * scale, b * scale
        x, y = (w - fw) / 2, (h - fh) / 2 - 5
        self.frame = (x, y, fw, fh)
        if self.tablet:
            rect(c, x - 19, y - 16, fw + 38, fh + 38, 10)
            ink(c, self.subtle)
            c.fill_preserve()
            ink(c, self.dim)
            c.set_line_width(1)
            c.stroke()
            line(c, x + 2, y - 8, x + 19, y - 8, self.accent, 3)
            for i in range(3):
                c.arc(x + 29 + i * 6, y - 8, 1.35, 0, 2 * math.pi)
                ink(c, self.dim)
                c.fill()
            line(c, x - 20, y + fh * 0.22, x - 20, y + fh * 0.22 + 15, self.dim, 2)
            line(c, x - 20, y + fh * 0.22 + 22, x - 20, y + fh * 0.22 + 37, self.dim, 2)
        else:
            rect(c, x - 6, y - 6, fw + 12, fh + 15, 4)
            ink(c, self.dim)
            c.fill()
            line(c, w / 2, y + fh + 9, w / 2, y + fh + 21, self.dim, 8)
            line(c, w / 2 - 29, y + fh + 21, w / 2 + 29, y + fh + 21, self.dim, 3)
        rect(c, x, y, fw, fh)
        ink(c, self.bg)
        c.fill()

        def mapped(r):
            u, v, t, j = r
            return x + fw * u / W, y + fh * v / H, fw * (t - u) / W, fh * (j - v) / H

        if self.tablet:
            for i in range(1, 16):
                for j in range(1, 10):
                    c.arc(x + fw * i / 16, y + fh * j / 10, 1, 0, 2 * math.pi)
                    ink(c, self.fg, 0.24)
                    c.fill()
            for u in (x, x + fw):
                line(c, u - 4, y + fh / 2, u + 4, y + fh / 2, self.fg)
            for v in (y, y + fh):
                line(c, x + fw / 2, v - 4, x + fw / 2, v + 4, self.fg)
        if self.fitted and self.region != self.fitted:
            rect(c, *mapped(self.region))
            c.set_dash([4, 4])
            ink(c, self.dim)
            c.stroke()
            c.set_dash([])
        sx, sy, sw, sh = mapped(self.fitted or self.region)
        rect(c, sx, sy, sw, sh)
        ink(c, self.accent, 0.15)
        c.fill_preserve()
        ink(c, self.accent)
        c.set_line_width(2)
        c.stroke()
        left, top, width, height = mapped(self.region)
        for u in (left, left + width):
            for v in (top, top + height):
                rect(c, u - 3, v - 3, 6, 6)
                ink(c, self.bg)
                c.fill_preserve()
                ink(c, self.accent)
                c.set_line_width(1.7)
                c.stroke()
        if self.monitors and not self.tablet:
            for i, m in enumerate(self.monitors):
                a, b, mw, mh = mapped((m.x, m.y, m.x + m.w, m.y + m.h))
                if len(self.monitors) > 1:
                    rect(c, a, b, mw, mh)
                    ink(c, self.dim)
                    c.set_line_width(1)
                    c.stroke()
                if mw > 34 and mh > 20:
                    text(
                        c,
                        str(i + 1) if mw < 105 else m.name,
                        a + mw / 2,
                        b + mh / 2 - (10 if mw > 125 and mh > 55 else 0),
                        self.fg,
                        14,
                    )
                if mw > 125 and mh > 55:
                    text(c, f"{m.w} × {m.h}", a + mw / 2, b + mh / 2 + 11, self.dim)
        elif sw > 104 and sh > 24:
            msg = f"{round(self.region[2] - self.region[0])} × {round(self.region[3] - self.region[1])}"
            if self.tablet:
                msg = f"{100 * sw / fw:.1f} × {100 * sh / fh:.1f} %"
            text(c, msg, sx + sw / 2, sy + sh / 2, self.fg, 13)
        if self.xy and self.tablet:
            u, v = self.xy
            c.new_sub_path()
            c.arc(x + u * fw / W, y + v * fh / H, 5, 0, 2 * math.pi)
            ink(c, self.fg)
            c.fill()

    def point(self, e):
        x, y, w, h = self.frame
        return tuple(
            round(bounded(n, 0.0, 1.0) * z)
            for n, z in zip(((e.x - x) / w, (e.y - y) / h), self.bounds, strict=True)
        )

    def press(self, w, e):
        if not self.frame or e.button != 1:
            return
        if e.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
            self.drag = None
            self.change((0, 0, *self.bounds))
            return
        self.drag = self.point(e)
        x, y, wid, ht = self.frame
        left, t, r, b = self.region
        for u, opposite_u in ((left, r), (r, left)):
            for v, opposite_v in ((t, b), (b, t)):
                if (
                    math.hypot(
                        x + u * wid / self.bounds[0] - e.x, y + v * ht / self.bounds[1] - e.y
                    )
                    < 10
                ):
                    self.drag = (opposite_u, opposite_v)
                    return

    def move(self, w, e):
        if not self.drag or not e.state & Gdk.ModifierType.BUTTON1_MASK:
            return
        x, y = self.drag
        u, v = self.point(e)
        if min(abs(u - x), abs(v - y)) >= (328 if self.tablet else 16):
            self.change((min(x, u), min(y, v), max(x, u), max(y, v)))


class Curve(Canvas):
    def __init__(self, change):
        super().__init__(250, 212)
        self.change = change
        self.values = (0, 0, 100, 100)
        self.level = 0
        self.get_accessible().set_name("График нажима, X — усилие, Y — отклик")
        self.area = None

    def paint(self, c, w, h):
        self.base(c, w, h)
        x, y, a, b = 42, h - 32, w - 67, h - 53
        self.area = (x, y, a, b)
        for i in range(5):
            ux = x + a * i / 4
            vy = y - b * i / 4
            line(c, ux, y, ux, y - b, self.subtle)
            line(c, x, vy, x + a, vy, self.subtle)
            text(c, str(i * 25), ux, y + 16, self.dim, 11)
            text(c, str(i * 25), x - 20, vy, self.dim, 11)
        line(c, x, y, x + a, y - b, self.subtle, 1.4)
        x1, y1, x2, y2 = self.points()
        c.set_dash([3, 3])
        line(c, x, y, x1, y1, self.dim)
        line(c, x + a, y - b, x2, y2, self.dim)
        c.set_dash([])
        c.move_to(x, y)
        c.curve_to(x1, y1, x2, y2, x + a, y - b)
        ink(c, self.accent)
        c.set_line_width(2.5)
        c.stroke()
        for i, (u, v) in enumerate([(x1, y1), (x2, y2)]):
            c.new_sub_path()
            c.arc(u, v, 10, 0, 2 * math.pi)
            ink(c, self.bg)
            c.fill_preserve()
            ink(c, self.accent)
            c.set_line_width(2)
            c.stroke()
            text(c, str(i + 1), u, v, self.fg, 11)
        if self.level:
            u = x + self.level * a
            v = y - pressure(self.values, self.level) * b
            line(c, u, y, u, v, self.dim)
            c.arc(u, v, 4, 0, 2 * math.pi)
            ink(c, self.fg)
            c.fill()

    def points(self):
        x, y, a, b = self.area
        p, q, r, s = self.values
        return (x + p * a / 100, y - q * b / 100, x + r * a / 100, y - s * b / 100)

    def press(self, w, e):
        if not self.area or e.button != 1:
            return
        u, v, t, s = self.points()
        self.drag = 0 if math.hypot(u - e.x, v - e.y) < math.hypot(t - e.x, s - e.y) else 2
        self.move(w, e, True)

    def move(self, w, e, start=False):
        if self.drag is None or (not start and not e.state & Gdk.ModifierType.BUTTON1_MASK):
            return
        x, y, a, b = self.area
        v = list(self.values)
        v[self.drag : self.drag + 2] = [
            bounded(round(100 * n), 0, 100) for n in ((e.x - x) / a, (y - e.y) / b)
        ]
        self.change(tuple(v))


class Sketch(Canvas):
    def __init__(self, level):
        super().__init__(250, 160)
        self.level = level
        self.get_accessible().set_name("Поле для пробных штрихов")
        self.traces = []
        self.connect("leave-notify-event", self.release)

    def clear(self):
        self.traces.clear()
        self.drag = None
        self.queue_draw()

    def paint(self, c, w, h):
        self.base(c, w, h)
        if not self.traces:
            text(c, "Попробуйте несколько штрихов", w / 2, h / 2, self.dim, 12)
        c.set_line_cap(cairo.LINE_CAP_ROUND)
        for stroke in self.traces:
            last = stroke[0]
            for p in stroke:
                line(c, last[0] * w, last[1] * h, p[0] * w, p[1] * h, self.fg, 1 + 16 * p[2])
                last = p

    def press(self, w, e):
        if e.button != 1:
            return
        self.drag = []
        self.traces.append(self.drag)
        self.traces = self.traces[-80:]
        self.move(w, e, True)

    def move(self, w, e, start=False):
        if self.drag is None or (not start and not e.state & Gdk.ModifierType.BUTTON1_MASK):
            return
        if len(self.drag) >= 1800:
            self.drag = [self.drag[-1]]
            self.traces.append(self.drag)
            self.traces = self.traces[-80:]
        self.drag.append(
            (e.x / self.get_allocated_width(), e.y / self.get_allocated_height(), self.level(e))
        )
        self.queue_draw()


class ScreenPicker(Gtk.Window):
    """Translucent selection overlay. Does not read the desktop or grab other devices."""

    def __init__(self, parent, screen, callback):
        super().__init__(transient_for=parent, modal=True, decorated=False)
        self.target = screen
        self.done = callback
        self.anchor = self.end = None
        self.set_skip_taskbar_hint(True)
        self.set_keep_above(True)
        self.set_app_paintable(True)
        self.set_type_hint(Gdk.WindowTypeHint.SPLASHSCREEN)
        visual = self.get_screen().get_rgba_visual()
        self.alpha = bool(visual and self.get_screen().is_composited())
        if self.alpha:
            self.set_visual(visual)
        else:
            Gtk.Widget.set_opacity(self, 0.45)
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        self.connect("key-press-event", self.key)
        self.connect("button-press-event", self.begin)
        self.connect("motion-notify-event", self.update)
        self.connect("button-release-event", self.finish)
        self.connect("draw", self.draw_box)
        self.move(screen.x, screen.y)
        self.set_default_size(screen.w, screen.h)
        self.show_all()
        self.present()
        self.move(screen.x, screen.y)
        self.get_window().set_cursor(Gdk.Cursor.new_from_name(self.get_display(), "crosshair"))
        self.timer = GLib.timeout_add_seconds(45, self.expire)
        self.connect("destroy", self.clean)

    def clean(self, *a):
        if self.timer:
            GLib.source_remove(self.timer)

    def expire(self):
        self.timer = 0
        self.destroy()
        return False

    def key(self, w, e):
        if e.keyval == Gdk.KEY_Escape:
            self.destroy()
            return True
        return False

    def point(self, e):
        t = self.target
        return (bounded(round(e.x_root - t.x), 0, t.w), bounded(round(e.y_root - t.y), 0, t.h))

    def begin(self, w, e):
        if e.button != 1:
            self.destroy()
            return
        self.anchor = self.end = self.point(e)
        self.queue_draw()

    def update(self, w, e):
        if self.anchor:
            self.end = self.point(e)
            self.queue_draw()

    def region(self):
        x, y = self.anchor
        u, v = self.end
        return min(x, u), min(y, v), max(x, u), max(y, v)

    def finish(self, w, e):
        if not self.anchor:
            return
        self.end = self.point(e)
        x, y, r, b = self.region()
        if r - x >= 16 and b - y >= 16:
            self.done((x, y, r, b))
        self.destroy()

    def draw_box(self, w, c):
        bg, fg, accent = palette(self)
        c.set_operator(cairo.OPERATOR_SOURCE)
        ink(c, (0, 0, 0), 0.50 if self.alpha else 1)
        c.paint()
        msg = "Выделите участок экрана. Esc для отмены"
        if self.anchor:
            x, y, r, b = self.region()
            msg = f"{r - x} × {b - y}    ·    Esc для отмены"
            rect(c, x, y, r - x, b - y)
            ink(c, accent, 0.08 if self.alpha else 0.8)
            c.fill_preserve()
            ink(c, accent)
            c.set_line_width(3)
            c.stroke()
        mid = w.get_allocated_width() / 2
        rect(c, mid - 220, 25, 440, 48, 10)
        ink(c, bg)
        c.fill()
        text(c, msg, mid, 49, fg, 15)
        return True
