# SPDX-License-Identifier: MIT
import copy
import dataclasses as dc
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import deco_bt as bt
import mapping as m
import profiles
from runtime import Runtime
from widgets import (
    CSS,
    Area,
    Curve,
    Gdk,
    GLib,
    Gtk,
    Pango,
    Sketch,
    box,
    button,
    combo,
    label,
    pack,
    row,
    section,
    spin,
    style,
)

PAGES = ("_Область", "_Нажим", "_Кнопки и ввод", "_Профили", "_Bluetooth")
HELPER = Path("/usr/libexec/xppen-deco-bt/deco-link")


class Studio(Gtk.ApplicationWindow):
    def __init__(self, app, mode):
        super().__init__(application=app, title="Deco Studio")
        Gdk.set_program_class("Deco-Studio")
        self.set_default_size(902, 672)
        self.set_icon_name("input-tablet")
        self.set_position(Gtk.WindowPosition.CENTER)
        self.rt = app.rt
        self.saved = copy.deepcopy(self.rt.config)
        self.draft = copy.deepcopy(self.saved)
        self.edit = self.draft.current
        self.dirty = False
        self.busy = False
        self.dead = False
        self.mute = True
        self.last_note = ""
        self.last_init = self.rt.initialized
        self.screens = self.rt.screens
        self.page = 0
        self.tip = bt.Pen()
        self.driver = bt.Driver("monitor")
        self.last = 0
        self.connect("delete-event", self.close_requested)
        self.connect("destroy", self.finish)
        main = box(gap=12, pad=14)
        self.add(main)
        self.badge = label("Bluetooth", "muted")
        self.badge.set_ellipsize(Pango.EllipsizeMode.END)
        self.selector = combo()
        self.selector.set_size_request(162, -1)
        self.selector.set_tooltip_text("Профиль для редактирования")
        self.selector.connect("changed", self.select)
        self.selector.get_accessible().set_name("Профиль")
        self.active = label("", "muted")
        self.active.set_ellipsize(Pango.EllipsizeMode.END)
        self.active.set_max_width_chars(28)
        top = row(
            Gtk.Image.new_from_icon_name("input-tablet", Gtk.IconSize.LARGE_TOOLBAR),
            label(bt.MODEL, "section"),
            (self.badge,),
            label("Профиль"),
            self.selector,
        )
        pack(main, top)
        self.stack = pack(main, Gtk.Notebook(), True)
        self.stack.set_scrollable(True)
        builders = (
            self.display_page,
            self.pressure_page,
            self.input_page,
            self.profile_page,
            self.link_page,
        )
        for name, build in zip(PAGES, builders, strict=True):
            page = Gtk.ScrolledWindow()
            page.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            child = build()
            child.set_border_width(15)
            page.add(child)
            tab = Gtk.Label.new_with_mnemonic(name)
            tab.set_mnemonic_widget(page)
            self.stack.append_page(page, tab)
            if self.rt.readonly and name != PAGES[-1]:
                page.set_no_show_all(True)
        self.stack.connect("switch-page", self.switched)
        self.info = label("", "muted", 50)
        self.info.set_ellipsize(Pango.EllipsizeMode.END)
        self.info.set_lines(2)
        self.info.set_max_width_chars(40)
        self.apply_btn = style(button("Применить", self.apply), "suggested-action")
        self.apply_btn.set_sensitive(not self.rt.readonly)
        self.undo_btn = button("Отменить", self.cancel)
        self.reset_btn = button("Сбросить…", self.reset)
        self.reset_btn.set_tooltip_text("Вернуть базовые параметры редактируемого профиля")
        footer = row(self.reset_btn, (self.info,), self.undo_btn, self.apply_btn)
        pack(main, footer)
        self.connect("key-press-event", self.key_pressed)
        self.refresh_picker()
        self.render_profile()
        self.mute = False
        self.show_all()
        self.go(4 if self.rt.readonly else 0)
        self.note("Только диагностика" if self.rt.readonly else "")
        if mode in ("standard", "native") and not self.rt.readonly:
            self.preset(mode == "native")
        if self.rt.readonly:
            for control in (self.reset_btn, self.undo_btn, self.apply_btn, self.selector):
                control.set_sensitive(False)
        self.update_visible()
        self.source = GLib.timeout_add(45, self.tick)
        self.tick()

    @property
    def p(self):
        return self.draft.profiles[self.edit]

    def note(self, text):
        self.undo_btn.set_sensitive(self.dirty and not self.rt.readonly)
        self.info.set_text(text)
        self.info.set_tooltip_text(text)

    def key_pressed(self, widget, event):
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            if (
                event.keyval in (Gdk.KEY_s, Gdk.KEY_Cyrillic_yeru)
                and self.apply_btn.get_sensitive()
            ):
                self.apply()
                return True
            if event.keyval in (Gdk.KEY_w, Gdk.KEY_Cyrillic_tse):
                self.close()
                return True
        return False

    def go(self, i):
        if self.stack.get_current_page() != i:
            self.stack.set_current_page(i)
        else:
            self.switched(self.stack, None, i)

    def switched(self, notebook, page, i):
        if self.mute:
            return
        self.page = i
        if i in (0, 1, 2, 4) and not self.busy:
            if not self.driver.check_id:
                self.driver.start()
        else:
            self.driver.stop()
        if i == 3:
            self.update_classes()
        if i == 0:
            self.repaint()

    def change(self, *a):
        if self.mute:
            return
        self.dirty = True
        self.note("Изменения не сохранены")
        self.repaint()

    def display_page(self):
        outer = box(gap=13)
        self.area_controls = pack(outer, box(gap=12), True)
        self.monitor = combo()
        self.monitor.get_accessible().set_name("Монитор")
        self.monitor.connect("changed", self.monitor_changed)
        self.rotate = combo(profiles.ROTATIONS)
        self.rotate.get_accessible().set_name("Поворот")
        self.aspect = combo(profiles.ASPECTS)
        self.aspect.get_accessible().set_name("Пропорции")
        for w in [self.rotate, self.aspect]:
            w.connect("changed", self.change)
        pack(
            self.area_controls,
            row(
                label("Монитор"),
                (self.monitor,),
                button("Номера", self.numbers),
                button("Выделить на экране", self.pick_screen),
                button("Обновить", self.update_screens),
            ),
        )
        both = pack(self.area_controls, box(False, 24), True)
        both.set_homogeneous(True)
        self.regions = []
        for tab in (False, True):
            c = section("")
            pack(both, c, True)
            head = "Планшет" if tab else "Экран"
            pack(
                c,
                row(
                    label(head, "section"),
                    label("исходная область, %" if tab else "пиксели", "muted"),
                    None,
                    button("Весь планшет" if tab else "Весь экран", lambda t=tab: self.complete(t)),
                ),
            )
            preview = pack(c, Area(tab, lambda coords, t=tab: self.dragged(t, coords)), True)
            grid = Gtk.Grid(column_spacing=8, row_spacing=7, column_homogeneous=False)
            inputs = []
            for n, name in enumerate(("X", "Y", "Ширина", "Высота")):
                s = spin(0, 100, 1, 0.1) if tab else spin(0, 8192)
                s.connect("value-changed", self.change)
                inputs.append(s)
                s.get_accessible().set_name(head + " / " + name)
                grid.attach(label(name), 2 * (n % 2), n // 2, 1, 1)
                grid.attach(s, 2 * (n % 2) + 1, n // 2, 1, 1)
                s.set_hexpand(True)
            pack(c, grid)
            self.regions.append((preview, inputs))
        pack(
            self.area_controls,
            row(label("Пропорции"), (self.aspect,), label("Поворот"), self.rotate),
        )
        self.area_detail = pack(outer, label("", "muted", 96))

        return outer

    def pick_screen(self):
        from widgets import ScreenPicker

        if not any(s.name == self.monitor.get_active_id() for s in self.screens):
            self.note("Сначала выберите подключённый монитор.")
            return
        self.picker = ScreenPicker(self, self.screen(), lambda r: self.dragged(False, r))

    def numbers(self):
        for i, s in enumerate(self.screens[1:] or self.screens):
            win = Gtk.Window(type=Gtk.WindowType.POPUP)
            win.set_transient_for(self)
            content = box(pad=28)
            a = label(str(i + 1), "title")
            a.set_xalign(0.5)
            pack(content, a)
            pack(content, label(s.title))
            win.add(content)
            win.show_all()
            w, h = win.get_size()
            win.move(s.x + (s.w - w) // 2, s.y + (s.h - h) // 2)
            GLib.timeout_add(2300, lambda w=win: w.destroy() or False)

    def screen(self):
        return next(
            (s for s in self.screens if s.name == self.monitor.get_active_id()), self.screens[0]
        )

    def update_screens(self):
        try:
            self.rt.screens = self.rt.displays()
            self.refresh_screens(self.rt.screens)
        except Exception as e:
            self.note(str(e))

    def refresh_screens(self, screens):
        self.capture()
        self.screens = screens
        self.render_profile()
        self.note("Список мониторов обновлён")

    def monitor_changed(self, *a):
        if self.mute:
            return
        self.complete(False)

    def complete(self, tab):
        self.dragged(tab, profiles.FULL if tab else (0, 0, self.screen().w, self.screen().h))

    def dragged(self, tab, r, loading=False):
        preview, fields = self.regions[int(tab)]
        dims = (32767, 32767) if tab else (self.screen().w, self.screen().h)
        prev = self.mute
        self.mute = True
        for i, (v, s) in enumerate(
            zip((r[0], r[1], r[2] - r[0], r[3] - r[1]), fields, strict=True)
        ):
            end = dims[i % 2]
            s.set_range(
                (1 if tab else 16) if i >= 2 else 0, 100 if tab else max(end, v) if loading else end
            )
            s.set_value(100 * v / end if tab else v)
        self.mute = prev
        if not loading:
            self.change()

    def rectangle(self, tab):
        a, b, c, d = [s.get_value() for s in self.regions[int(tab)][1]]
        if tab:
            return tuple(round(x * 32767 / 100) for x in (a, b, a + c, b + d))
        return tuple(round(x) for x in (a, b, c, d))

    def area_profile(self):
        monitor = self.monitor.get_active_id() or ""
        s = self.screen()
        r = self.rectangle(False)
        if r == (0, 0, s.w, s.h):
            r = ()
        return {
            "monitor": monitor,
            "screen": r,
            "area": self.rectangle(True),
            "aspect": self.aspect.get_active_id(),
            "rotation": self.rotate.get_active_id(),
        }

    def repaint(self):
        if self.mute:
            return
        self.update_visible()
        p = profiles.Profile(**self.area_profile())
        scr, tab = [r[0] for r in self.regions]
        s = self.screen()
        tab.bounds = (32767, 32767)
        tab.region = p.area
        tab.fitted = None
        scr.bounds = (s.w, s.h)
        scr.monitors = self.screens[1:] if not p.monitor else []
        x, y, w, h = p.screen or (0, 0, s.w, s.h)
        scr.region = x, y, x + w, y + h
        try:
            p.validate()
            t = p.target(self.screens)
            a, b, u, v = tab.fitted = p.effective(t)
            width, height = profiles.SIZE[0] * (u - a) / 32767, profiles.SIZE[1] * (v - b) / 32767
            msg = f"{width:.1f} × {height:.1f} мм  →  {w} × {h} пикс."
            if tab.fitted != tab.region:
                msg = "После подгонки по центру   " + msg
            if (
                p.aspect == "free"
                and abs(
                    (width / height if p.rotation not in profiles.ROT else height / width) / (w / h)
                    - 1
                )
                > 0.02
            ):
                msg += "   Масштаб по осям различается."
        except ValueError as ex:
            msg = str(ex)
        if self.mouse.get_active():
            msg = "Включён режим мыши. Для привязки к экрану перейдите в «Кнопки и ввод»."
        self.area_detail.set_text(msg)
        scr.queue_draw()
        tab.queue_draw()

    def pressure_page(self):
        outer = box(gap=12)
        both = pack(outer, box(False, 12), True)
        both.set_homogeneous(True)
        c = section("")
        pack(
            c,
            row(
                label("Кривая нажима, %", "section"), None, label("X — усилие, Y — отклик", "muted")
            ),
        )
        pack(both, c, True)
        self.preset_choice = pack(
            c, combo({**{n: n for n in profiles.CURVES}, "other": "Своя кривая"})
        )
        self.preset_choice.get_accessible().set_name("Кривая нажима")
        self.preset_choice.connect("changed", self.curve_preset)
        self.curve = pack(c, Curve(self.set_curve), True)
        self.curve.set_tooltip_text("Потяните круглые точки или введите их координаты ниже")
        self.cp = []
        for i in range(2):
            x, y = spin(0, 100), spin(0, 100)
            x.get_accessible().set_name(f"Точка {i + 1}, X")
            y.get_accessible().set_name(f"Точка {i + 1}, Y")
            for s in (x, y):
                s.connect("value-changed", self.point_change)
                self.cp.append(s)
            pack(
                c,
                row(
                    label(str(i + 1), "section"),
                    None,
                    label("X", "muted"),
                    x,
                    label("Y", "muted"),
                    y,
                ),
            )
        c = section("Проба пера")
        pack(both, c, True)
        self.raw = pack(c, label("0 / 16 383", "number"))
        self.level = pack(c, Gtk.ProgressBar())
        self.response = pack(c, label("Отклик по кривой  0 %", "muted"))
        self.sketch = pack(c, Sketch(self.force), True)
        pack(c, row(label("Без сохранения", "muted"), None, button("Очистить", self.sketch.clear)))
        self.eraser = combo({"": "Как у пера", **{k: k for k in profiles.CURVES}})
        self.eraser.connect("changed", self.change)
        pack(outer, row(label("Нажим ластика", "section"), self.eraser, None))
        self.threshold = spin(0, 2047)
        self.threshold.get_accessible().set_name("Порог касания")
        self.threshold.connect("value-changed", self.change)
        pack(
            outer,
            row(
                label("Порог касания X11", "section"),
                self.threshold,
                (
                    label(
                        "0 — исходное значение при подключении. Минимальный ручной порог — 1.",
                        "muted",
                        52,
                    ),
                ),
            ),
        )
        return outer

    def preview_curve(self):
        return (
            profiles.CURVES.get(self.eraser.get_active_id(), self.curve.values)
            if self.tip.eraser
            else self.curve.values
        )

    def force(self, e):
        if self.tip.inside:
            v = self.tip.pressure / bt.MAX_P
        else:
            has, x = e.get_axis(Gdk.AxisUse.PRESSURE)
            v = x if has else 0.38
        return profiles.pressure(self.preview_curve(), v)

    def curve_preset(self, w):
        if not self.mute and w.get_active_id() in profiles.CURVES:
            self.set_curve(profiles.CURVES[w.get_active_id()])

    def point_change(self, *a):
        if not self.mute:
            self.set_curve(tuple(s.get_value_as_int() for s in self.cp))

    def set_curve(self, values):
        was = self.mute
        self.mute = True
        self.curve.values = values
        for w, n in zip(self.cp, values, strict=True):
            w.set_value(n)
        self.preset_choice.set_active_id(
            next((n for n, v in profiles.CURVES.items() if v == values), "other")
        )
        self.curve.queue_draw()
        self.mute = was
        self.change()

    def input_page(self):
        outer = box(gap=12)
        c = section("Боковые кнопки пера")
        pack(outer, c)
        self.bindings = []
        for i in range(2):
            pick = combo(profiles.ACTIONS)
            field = Gtk.Entry()
            field.set_placeholder_text("Ctrl+Shift+S")
            field.set_width_chars(13)
            field.set_max_length(48)
            pick.connect("changed", self.change)
            field.connect("changed", self.change)
            light = label("○", "number")
            self.bindings.append((pick, field, light))
            pack(c, row(light, label("Кнопка " + str(i + 1), "section"), (pick,), field))
        self.tiponly = pack(
            c, Gtk.CheckButton(label="Боковые кнопки срабатывают только при касании")
        )
        both = pack(outer, box(False, 12))
        both.set_homogeneous(True)
        c = section("Движение")
        pack(both, c, True)
        self.mouse = pack(c, Gtk.CheckButton(label="Режим мыши"))
        self.speed = spin(25, 100)
        pack(c, row(label("Скорость мыши, %"), None, self.speed))
        pack(
            c,
            label(
                "В режиме мыши перо сдвигает курсор с текущей позиции. Привязка к монитору отключена.",
                "muted",
                42,
            ),
        )
        c = section("Фильтры пера")
        pack(both, c, True)
        self.samples = spin(1, 20)
        self.suppression = spin(0, 100)
        pack(c, row(label("Усреднение, точек"), None, self.samples))
        pack(c, row(label("Подавление дрожания"), None, self.suppression))
        self.recal = pack(c, Gtk.CheckButton(label="Автокалибровка нажима"))
        pack(c, label("Чем больше точек, тем плавнее движение и выше задержка.", "muted", 38))
        pack(
            outer,
            row(
                label("Быстрая настройка"),
                None,
                button("Рисование · Krita", lambda: self.preset(True)),
                button("Стандарт Mint", lambda: self.preset(False)),
            ),
        )
        for w in (self.mouse, self.recal, self.tiponly):
            w.connect("toggled", self.change)
        for w in (self.speed, self.samples, self.suppression):
            w.connect("value-changed", self.change)
        return outer

    def preset(self, fast):
        self.samples.set_value(1 if fast else 4)
        self.suppression.set_value(0 if fast else 2)
        self.recal.set_active(not fast)
        self.threshold.set_value(3 if fast else 26)
        self.note("Новые фильтры и порог " + ("3" if fast else "26") + " готовы к применению")

    def profile_page(self):
        outer = box(gap=12)
        c = section("")
        pack(outer, c)
        pack(c, self.active)
        self.profile_name = label("", "section")
        self.profile_name.set_ellipsize(Pango.EllipsizeMode.END)
        pack(
            c,
            row(
                (self.profile_name,),
                button("Создать копию", self.duplicate),
                button("Переименовать", self.rename),
                button("Удалить", self.remove),
            ),
        )
        self.program = Gtk.ComboBoxText.new_with_entry()
        self.program.get_child().set_placeholder_text("Без привязки")
        self.program.get_child().set_max_length(90)
        self.program.get_child().connect("changed", self.change)
        pack(
            c,
            row(
                label("Приложение  ·  WM_CLASS"),
                (self.program,),
                button("Отвязать", lambda: self.program.get_child().set_text("")),
            ),
        )
        pack(
            c,
            label(
                "Выберите открытое приложение или введите его класс. Для Krita укажите «krita».",
                "muted",
                85,
            ),
        )
        self.switch = pack(c, Gtk.CheckButton(label="Переключать профиль по активному приложению"))
        self.auto = pack(
            c, Gtk.CheckButton(label="Восстанавливать при входе и переподключении в фоне")
        )
        self.auto.connect("toggled", self.change)
        self.switch.connect("toggled", self.change)
        pack(
            c, label("Без фонового режима переключение действует, пока окно открыто.", "muted", 85)
        )
        c = section("Копии настроек")
        pack(outer, c)
        pack(
            c,
            row(
                button("Экспорт…", lambda: self.file_dialog(False)),
                button("Импорт…", lambda: self.file_dialog(True)),
                None,
                button("Предыдущее сохранение", self.previous),
            ),
        )
        pack(c, label("После импорта проверьте настройки и нажмите «Применить».", "muted", 90))
        return outer

    def update_classes(self):
        self.mute = True
        field = self.program.get_child()
        prev = field.get_text()
        self.program.remove_all()
        try:
            for name in m.window_classes(self.rt.x):
                self.program.append_text(name)
        finally:
            field.set_text(prev)
            self.mute = False

    def ask_name(self, title):
        d = Gtk.Dialog(title=title, transient_for=self, modal=True)
        d.add_buttons("Отмена", Gtk.ResponseType.CANCEL, "Сохранить", Gtk.ResponseType.OK)
        d.set_default_response(Gtk.ResponseType.OK)
        text = Gtk.Entry()
        text.set_activates_default(True)
        text.set_width_chars(34)
        text.set_max_length(48)
        d.get_content_area().set_border_width(18)
        d.get_content_area().add(text)
        d.show_all()
        ok = d.run() == Gtk.ResponseType.OK
        name = text.get_text().strip()
        d.destroy()
        if not ok:
            return
        if not profiles.valid_name(name) or name in self.draft.profiles:
            self.notice("Введите новое уникальное название.")
            return
        return name

    def duplicate(self):
        name = self.ask_name("Название копии")
        if not name:
            return
        self.capture()
        self.draft.profiles[name] = dc.replace(self.p, window="")
        self.edit = name
        self.rebuild()

    def rename(self):
        name = self.ask_name("Новое название")
        if not name:
            return
        self.capture()
        self.draft.profiles[name] = self.draft.profiles.pop(self.edit)
        if self.draft.current == self.edit:
            self.draft.current = name
        self.edit = name
        self.rebuild()

    def remove(self):
        if len(self.draft.profiles) == 1:
            self.note("Оставьте хотя бы один профиль.")
            return
        if self.confirm("Удалить профиль «" + self.edit + "» из списка?"):
            del self.draft.profiles[self.edit]
            self.edit = next(iter(self.draft.profiles))
            if self.draft.current not in self.draft.profiles:
                self.draft.current = self.edit
            self.rebuild()

    def file_dialog(self, loading):
        d = Gtk.FileChooserDialog(
            title="Профили XP-Pen",
            transient_for=self,
            action=Gtk.FileChooserAction.OPEN if loading else Gtk.FileChooserAction.SAVE,
        )
        d.add_buttons(
            "Отмена",
            Gtk.ResponseType.CANCEL,
            "Открыть" if loading else "Сохранить",
            Gtk.ResponseType.OK,
        )
        if not loading:
            d.set_do_overwrite_confirmation(True)
            d.set_current_name("deco-profiles.json")
        f = Gtk.FileFilter()
        f.add_pattern("*.json")
        f.set_name("JSON")
        d.add_filter(f)
        ok = d.run() == Gtk.ResponseType.OK
        path = d.get_filename()
        d.destroy()
        if not ok or not path:
            return
        try:
            path = Path(path)
            if loading:
                self.import_config(path)
            else:
                if path.suffix != ".json" or path.resolve() == profiles.CONFIG.resolve():
                    raise ValueError("Выберите другой файл с расширением .json")
                self.capture()
                self.draft.save(path)
                self.note("Профили экспортированы")
        except Exception as e:
            self.notice(str(e))

    def previous(self):
        try:
            self.import_config(profiles.CONFIG.with_suffix(".previous.json"))
        except Exception as e:
            self.notice(str(e))

    def import_config(self, path):
        if not path.is_file():
            raise ValueError("Нет предыдущего сохранения.")
        current = profiles.Settings.load(path)
        current.auto = self.auto.get_active()
        self.draft = current
        self.edit = current.current
        self.rebuild()

    def link_page(self):
        outer = box(gap=12)
        c = section("")
        pack(outer, c)
        self.connection = label("Bluetooth", "section", 48)
        self.again = button("Переподключить", self.reconnect)
        pack(c, row((self.connection,), self.again, button("Настройки Bluetooth", self.bluetooth)))
        c = section("Интервал Bluetooth LE")
        pack(outer, c)
        self.interval = combo({"7.5": "7,5 мс", "10": "10 мс", "15": "15 мс"})
        self.interval.set_active_id("15")
        self.request = button("Запросить", lambda: self.request_interval(False))
        self.forget = button("Сбросить", lambda: self.request_interval(True))
        pack(c, row(self.interval, self.request, self.forget, None))
        self.remember = pack(
            c, Gtk.CheckButton(label="Повторять выбранный интервал после переподключения")
        )
        pack(
            c,
            label(
                "Для работы с наушниками попробуйте 15 мс. Это запрос, а не измеренный интервал. Его применение требует системного подтверждения."
                if HELPER.is_file()
                else "Для изменения интервала требуется установка системного пакета .deb.",
                "muted",
                88,
            ),
        )
        c = section("Сигнал Bluetooth")
        pack(outer, c)
        self.pressure = pack(c, label("", "number"))
        self.progress = pack(c, Gtk.ProgressBar())
        self.detail = pack(c, label("", "muted", 86))
        self.summary = pack(c, label("", "muted", 86))
        self.stats = label("", "muted")
        pack(c, row((self.stats,), button("Сбросить замер", self.reset_stats)))
        return outer

    def reset_stats(self):
        self.driver.stats = bt.Stats()

    def bluetooth(self):
        try:
            subprocess.Popen(["/usr/bin/blueman-manager"])
        except OSError:
            self.notice("Откройте настройки Bluetooth через меню Mint.")

    def worker(self, func, reconnecting=False):
        if self.busy:
            return
        self.busy = True
        self.update_visible()
        if reconnecting:
            self.driver.stop()

        def done(result):
            self.busy = False
            if self.dead:
                return False
            self.remember.set_active(False)
            if reconnecting:
                self.rt.applied = None
                self.rt.sync_at = 0
                self.driver.next_check = 0
                if self.page != 3:
                    self.driver.start()
            self.update_visible()
            if result:
                self.notice(result)
            return False

        def task():
            try:
                result = func()
            except Exception as e:
                result = str(e)
            GLib.idle_add(done, result)

        threading.Thread(target=task, daemon=True).start()

    def reconnect(self):
        self.worker(lambda: bt.reconnect(self.driver.blue), True)

    def request_interval(self, forget):
        val = self.interval.get_active_id()
        args = (
            ["--forget"] if forget else ["--remember", val] if self.remember.get_active() else [val]
        )

        def request():
            p = subprocess.run(
                ["/usr/bin/pkexec", str(HELPER), *args], capture_output=True, timeout=120, text=True
            )
            return (p.stdout or p.stderr).strip() or "Запрос отменён."

        self.worker(request)

    def message(self, msg, ask):
        d = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.QUESTION if ask else Gtk.MessageType.INFO,
            buttons=Gtk.ButtonsType.YES_NO if ask else Gtk.ButtonsType.OK,
            text=msg,
        )
        response = d.run()
        d.destroy()
        return response == Gtk.ResponseType.YES

    def confirm(self, msg):
        return self.message(msg, True)

    def notice(self, msg):
        self.message(msg, False)

    def select(self, w):
        value = w.get_active_id()
        if self.mute or not value or value == self.edit:
            return
        self.capture()
        self.edit = value
        self.render_profile()
        self.change()
        self.note("Нажмите «Применить», чтобы включить выбранный профиль.")

    def rebuild(self):
        self.refresh_picker()
        self.render_profile()
        self.change()

    def refresh_picker(self):
        self.mute = True
        self.selector.remove_all()
        for name in self.draft.profiles:
            self.selector.append(name, name)
        self.selector.set_active_id(self.edit)
        self.mute = False

    def render_profile(self):
        p = self.p
        self.mute = True
        self.profile_name.set_text(self.edit)
        self.monitor.remove_all()
        for s in self.screens:
            self.monitor.append(s.name, s.title)
        if not self.monitor.set_active_id(p.monitor):
            self.monitor.append(p.monitor, p.monitor + "  ·  отключён")
            self.monitor.set_active_id(p.monitor)
        x, y, a, b = p.screen or (0, 0, self.screen().w, self.screen().h)
        self.dragged(False, (x, y, x + a, y + b), True)
        self.dragged(True, p.area, True)
        self.aspect.set_active_id(p.aspect)
        self.rotate.set_active_id(p.rotation)
        self.eraser.set_active_id(p.eraser)
        self.set_curve(p.curve)
        for w, n in [
            (self.speed, p.speed),
            (self.threshold, p.threshold),
            (self.samples, p.samples),
            (self.suppression, p.suppress),
        ]:
            w.set_value(n)
        for w, flag in [
            (self.recal, p.recalibrate),
            (self.mouse, p.mouse),
            (self.tiponly, p.require_tip),
            (self.auto, self.draft.auto),
            (self.switch, self.draft.switch),
        ]:
            w.set_active(flag)
        for (picker, field, _), val in zip(self.bindings, (p.lower, p.upper), strict=True):
            picker.set_active_id("custom" if val.startswith("@") else val)
            field.set_text(val[1:] if val.startswith("@") else "")
        self.program.get_child().set_text(p.window)
        self.mute = False
        self.repaint()

    def capture(self):
        def read(btn):
            box, field, _ = btn
            return (
                "@" + field.get_text().strip()
                if box.get_active_id() == "custom"
                else box.get_active_id()
            )

        self.draft.profiles[self.edit] = profiles.Profile(
            **self.area_profile(),
            speed=self.speed.get_value_as_int(),
            threshold=self.threshold.get_value_as_int(),
            eraser=self.eraser.get_active_id(),
            samples=self.samples.get_value_as_int(),
            suppress=self.suppression.get_value_as_int(),
            curve=self.curve.values,
            mouse=self.mouse.get_active(),
            recalibrate=self.recal.get_active(),
            require_tip=self.tiponly.get_active(),
            lower=read(self.bindings[0]),
            upper=read(self.bindings[1]),
            window=self.program.get_child().get_text().strip(),
        )
        self.draft.auto = self.auto.get_active()
        self.draft.switch = self.switch.get_active()
        self.draft.select(self.edit)

    def update_visible(self):
        self.area_controls.set_sensitive(not self.mouse.get_active() and not self.rt.readonly)
        self.speed.set_sensitive(self.mouse.get_active())
        self.again.set_sensitive(not self.busy)
        self.apply_btn.set_sensitive(not self.rt.readonly and not self.busy)
        for w in [self.interval, self.request, self.forget, self.remember]:
            w.set_sensitive(HELPER.is_file() and not self.busy)
        for pick, f, _ in self.bindings:
            f.set_visible(pick.get_active_id() == "custom")

    def cancel(self):
        self.draft = copy.deepcopy(self.saved)
        self.edit = self.saved.current
        self.rebuild()
        self.dirty = False
        self.note("Изменения отменены")

    def reset(self):
        if not self.confirm(
            "Вернуть базовые параметры профиля «"
            + self.edit
            + "»? Изменения можно отменить до применения."
        ):
            return
        self.draft.profiles[self.edit] = profiles.Profile(window=self.p.window)
        self.rebuild()
        self.note("Выбран профиль рисования с полной областью и порогом 3. Нажмите «Применить».")

    def apply(self):
        try:
            self.capture()
            self.rt.apply(copy.deepcopy(self.draft), self.edit)
            self.saved = copy.deepcopy(self.draft)
            self.dirty = False
            self.note(self.rt.note)
            self.last_note = self.rt.note
        except Exception as e:
            self.notice(str(e))

    def tick(self):
        if self.dead:
            return False
        d = self.driver
        now = time.monotonic()
        old = self.tip
        s = self.tip = d.sample if d.sid and now - d.last_packet < 0.75 else bt.Pen()
        if self.page == 1:
            raw = s.pressure / bt.MAX_P
            self.level.set_fraction(raw)
            self.raw.set_text(f"{s.pressure:,} / 16 383".replace(",", " "))
            self.response.set_text(
                ("Ластик" if s.eraser else "Перо")
                + f"   ·   Отклик {profiles.pressure(self.preview_curve(), raw) * 100:.0f} %"
            )
            if self.curve.level != raw:
                self.curve.level = raw
                self.curve.queue_draw()
        elif self.page == 0 and old != s:
            area = self.regions[1][0]
            area.xy = (s.x, s.y) if s.inside else None
            area.queue_draw()
        elif self.page == 2:
            for (_, _, led), on in zip(self.bindings, (s.first, s.second), strict=True):
                led.set_text("●" if on else "○")
        elif self.page == 4:
            self.connection.set_text("Выполняется запрос…" if self.busy else d.state())
            self.pressure.set_text(f"Нажим   {s.pressure} / {bt.MAX_P}")
            self.progress.set_fraction(s.pressure / bt.MAX_P)
            desc = "Ластик" if s.eraser else "Касание" if s.touch else "Наведение"
            self.detail.set_text(
                f"{desc}   ·   X {s.x}   Y {s.y}   ·   Наклон {s.tx}° / {s.ty}°   ·   Кнопки {'●' if s.first else '○'} {'●' if s.second else '○'}"
                if s.inside
                else "Поднесите перо к планшету"
            )
        if now - self.last > 0.4:
            self.last = now
            if self.page == 4:
                self.summary.set_text(d.stats.summary())
                self.stats.set_text(
                    f"Пик {d.stats.peak}     ·     Отчётов {d.stats.count}     ·     Ошибок {d.stats.invalid}"
                )
            if not self.last_init and self.rt.initialized:
                self.last_init = True
                if not self.dirty:
                    self.saved = copy.deepcopy(self.rt.config)
                    self.cancel()
                    self.note("Настройки считаны с планшета")
            if self.screens != self.rt.screens:
                self.refresh_screens(self.rt.screens)
            active = self.rt.tablet is not None
            self.badge.set_text("Подключён по Bluetooth" if active else "Нет подключения")
            self.active.set_text(
                ("Применён профиль «" + self.rt.applied[-1] + "»")
                if active and self.rt.applied
                else "Используются настройки X11"
                if active
                else "Ожидаю планшет"
            )
            if self.rt.note != self.last_note:
                self.last_note = self.rt.note
                if self.last_note and not self.dirty:
                    self.note(self.last_note)
        return True

    def close_requested(self, *a):
        if self.dirty and not self.confirm("Закрыть без сохранения изменений?"):
            return True
        return False

    def finish(self, *a):
        if self.dead:
            return
        self.dead = True
        GLib.source_remove(self.source)
        self.driver.stop()
        app = self.get_application()
        if app:
            app.finished()


class Application(Gtk.Application):
    def __init__(self, mode, watch):
        super().__init__(
            application_id="io.local.DecoStudio" + ("Monitor" if mode == "monitor" else "")
        )
        self.mode, self.watch = mode, watch
        self.rt = self.win = None
        self.held = False

    def do_startup(self):
        Gtk.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        try:
            self.rt = Runtime(self.mode == "monitor")
        except Exception as e:
            d = Gtk.MessageDialog(
                message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.OK, text=str(e)
            )
            d.run()
            d.destroy()
            return

        def update_geometry(*args):
            self.rt.geometry_at = 0

        Gdk.Screen.get_default().connect("monitors-changed", update_geometry)
        Gdk.Screen.get_default().connect("size-changed", update_geometry)
        GLib.timeout_add(700, self.rt.tick)
        for sig in (signal.SIGINT, signal.SIGTERM):
            bt.signal_add(GLib.PRIORITY_DEFAULT, sig, self.quit)

    def do_activate(self):
        if not self.rt:
            return
        if self.watch:
            self.watch = False
            if self.rt.config.auto and not self.rt.readonly:
                self.hold()
                self.held = True
            return
        if not self.win or self.win.dead:
            self.win = Studio(self, self.mode)
        self.win.present()

    def finished(self):
        self.win = None
        if self.rt.config.auto and not self.rt.readonly:
            if not self.held:
                self.hold()
                self.held = True
        elif self.held:
            self.release()
            self.held = False

    def do_shutdown(self):
        if self.win and not self.win.dead:
            self.win.driver.stop()
        if self.rt:
            self.rt.close()
        Gtk.Application.do_shutdown(self)


def gui(mode, watch=False):
    GLib.set_prgname("deco-studio")
    return Application(mode, watch).run([sys.argv[0]])
