"""둥근 모서리 테마. tkinter에는 둥근 위젯이 없어서 작은 그림을 직접 그려 ttk에 늘려 씀."""
import math
import tkinter as tk
from tkinter import font as tkfont, ttk

THEMES = {
    "light": dict(bg="#f4f2fc", surface="#ffffff", sunken="#f3f1fd", ink="#2c2a4a", muted="#7b789b", line="#e4e1f5",
                  accent="#6c5ce7", hover="#5a49db", on_accent="#ffffff", tape="#ffe59a", tape_ink="#4a3500",
                  bad="#d6456b", bad_bg="#ffeef2"),
    "dark": dict(bg="#171529", surface="#221f3a", sunken="#2b2848", ink="#eeecfa", muted="#a5a1c8", line="#3a365e",
                 accent="#a99bff", hover="#bcb1ff", on_accent="#1a1633", tape="#f4d672", tape_ink="#3a2a00",
                 bad="#ff93ac", bad_bg="#43233a"),
}


def pick_font(root):
    installed = set(tkfont.families(root))
    return next((f for f in ("Pretendard", "Pretendard Variable", "NanumSquareRound", "나눔스퀘어라운드")
                 if f in installed), "Malgun Gothic")


def mix(a, b, t):
    return "#" + "".join(f"{round(int(a[i:i + 2], 16) * (1 - t) + int(b[i:i + 2], 16) * t):02x}" for i in (1, 3, 5))


def rounded(root, size, radius, fill, outside, edge=None, check=None):
    """모서리를 부드럽게(안티앨리어싱) 그린 정사각 그림. check는 체크 표시 색."""
    image = tk.PhotoImage(master=root, width=size, height=size)
    half = size / 2
    stroke = [(.27, .52), (.43, .68), (.73, .34)]
    band = range(size)
    if not check and size > radius * 2 + 4:  # 큰 배경 그림: 곧은 부분은 한 번에 칠하고 모서리만 점 단위로
        r = math.ceil(radius) + 2
        image.put(fill, to=(r, r, size - r, size - r))
        for i in range(r):
            color = edge if edge and i == 0 else fill  # 모서리와 같은 1px
            for box in ((r, i, size - r, i + 1), (r, size - 1 - i, size - r, size - i),
                        (i, r, i + 1, size - r), (size - 1 - i, r, size - i, size - r)):
                image.put(color, to=box)
        band = [*range(r), *range(size - r, size)]
    for y in band:
        for x in band:
            dx = max(abs(x + .5 - half) - (half - radius), 0)
            dy = max(abs(y + .5 - half) - (half - radius), 0)
            distance = math.hypot(dx, dy) - radius
            cover = min(max(.5 - distance, 0), 1)
            if not cover:
                continue
            color = edge if edge and distance > -1.3 else fill
            if check:
                px, py = (x + .5) / size, (y + .5) / size
                for (ax, ay), (bx, by) in zip(stroke, stroke[1:]):
                    t = min(max(((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2), 0), 1)
                    ink = min(max(size * .075 + .5 - math.hypot(px - ax - t * (bx - ax), py - ay - t * (by - ay)) * size, 0), 1)
                    color = mix(color, check, ink)
            image.put(mix(outside, color, cover), (x, y))
    return image


TILE = 256


class Soft:
    """테마 하나의 ttk 스타일. 요소 이름은 다시 만들 수 없어서 테마마다 한 번만 만듦."""

    def __init__(self, root, px, font):
        self.root, self.px, self.font = root, px, font
        self.images = {}  # 참조를 잡아 두지 않으면 그림이 사라짐
        self.made = set()

    def image(self, *key, **kw):
        cache = (key, tuple(sorted(kw.items())))
        if cache not in self.images:
            self.images[cache] = rounded(self.root, *key, **kw)
        return self.images[cache]

    def element(self, name, radius, outside, normal, **states):
        """normal과 states는 (채움색, 테두리색). 9칸으로 늘려 쓰는 배경 요소."""
        if name not in self.made:
            corner = radius * 2 + 4
            size = corner + TILE  # 가운데가 작으면 큰 카드를 수만 번 나눠 그려서 창이 버벅임
            draw = lambda pair: self.image(size, radius, pair[0], outside, edge=pair[1])
            ttk.Style(self.root).element_create(
                name, "image", draw(normal), *[(state, draw(pair)) for state, pair in states.items()],
                border=radius, sticky="nsew", width=corner, height=corner)
            self.made.add(name)
        return name

    def apply(self, theme):
        c, px, s = THEMES[theme], self.px, ttk.Style(self.root)
        s.theme_use("clam")
        s.configure(".", background=c["surface"], foreground=c["ink"], font=(self.font, 10), focuscolor=c["accent"],
                    bordercolor=c["line"], lightcolor=c["surface"], darkcolor=c["surface"])
        radius = px(11)

        def button(style, outside, fill, edge, text, hover, padding, size=10, bold="normal"):
            name = self.element(f"{theme}.{style}.bg", radius, outside, (fill, edge), disabled=(c["line"], c["line"]),
                                pressed=(hover, c["accent"]), active=(hover, c["accent"]), focus=(fill, c["accent"]))
            s.layout(style, [(name, {"sticky": "nsew", "children": [
                ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})]})])
            s.configure(style, foreground=text, font=(self.font, size, bold), padding=padding, anchor="center", background=outside)
            s.map(style, foreground=[("disabled", c["muted"])], background=[("active", outside)])

        for suffix, outside in (("", c["bg"]), ("Card.", c["surface"])):
            button(f"{suffix}TButton", outside, c["surface"], c["line"], c["ink"], c["sunken"], (px(12), px(3)))
            button(f"{suffix}Chip.TButton", outside, c["surface"], c["line"], c["ink"], c["sunken"], (px(8), 0), 9)
            button(f"{suffix}Icon.TButton", outside, c["sunken"], c["sunken"], c["muted"], c["line"], (px(2), 0), 9)
            button(f"{suffix}Primary.TButton", outside, c["accent"], c["accent"], c["on_accent"], c["hover"],
                   (px(20), px(7)), 11, "bold")
            for base, area in (("TEntry", "Entry"), ("TCombobox", "Combobox")):
                style = f"{suffix}{base}"
                # 배경 위에서는 흰 칸 + 테두리, 카드 안에서는 옅게 채운 칸
                fill, edge = (c["sunken"], c["sunken"]) if suffix else (c["surface"], c["line"])
                field = self.element(f"{theme}.{style}.bg", radius, outside, (fill, edge), focus=(fill, c["accent"]))
                children = [(f"{area}.padding", {"expand": "1", "sticky": "nsew", "children": [
                    (f"{area}.textarea", {"sticky": "nsew"})]})]
                if base == "TCombobox":
                    children.insert(0, ("Combobox.downarrow", {"side": "right", "sticky": "ns"}))
                s.layout(style, [(field, {"sticky": "nsew", "children": children})])
                s.configure(style, foreground=c["ink"], insertcolor=c["ink"], padding=(px(9), px(4)),
                            arrowcolor=c["muted"], background=fill, bordercolor=fill,
                            lightcolor=fill, darkcolor=fill, arrowsize=px(12))
                s.map(style, foreground=[("readonly", c["ink"])], background=[("active", fill)],
                      selectbackground=[("readonly", fill)], selectforeground=[("readonly", c["ink"])])

            box = px(18)
            indicator = f"{theme}.{suffix}check"
            if indicator not in self.made:
                off = self.image(box, px(6), c["surface"], outside, edge=c["muted"])
                on = self.image(box, px(6), c["accent"], outside, check=c["on_accent"])
                s.element_create(indicator, "image", off, ("selected", on), width=box + px(7), sticky="w")
                self.made.add(indicator)
            style = f"{suffix}TCheckbutton"
            s.layout(style, [("Checkbutton.padding", {"sticky": "nsew", "children": [
                (indicator, {"side": "left", "sticky": ""}),
                ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
                    ("Checkbutton.label", {"sticky": "nsew"})]})]})])
            s.configure(style, background=outside, foreground=c["ink"], font=(self.font, 9), padding=(0, px(2)))
            s.map(style, background=[("active", outside)])

            card = self.element(f"{theme}.{suffix}card", px(16), outside,
                                (c["surface"] if not suffix else c["sunken"], c["line"]))
            s.layout(f"{suffix}Soft.TFrame", [(card, {"sticky": "nsew"})])
            s.configure(f"{suffix}Soft.TFrame", background=outside)

        s.configure("Treeview", background=c["surface"], fieldbackground=c["surface"], rowheight=px(28), borderwidth=0)
        s.layout("Treeview", [("Treeview.treearea", {"sticky": "nsew"})])
        s.map("Treeview", background=[("selected", c["accent"])], foreground=[("selected", c["on_accent"])])
        s.configure("Vertical.TScrollbar", background=c["line"], troughcolor=c["surface"], bordercolor=c["surface"],
                    lightcolor=c["line"], darkcolor=c["line"], arrowsize=px(10))
        s.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nsew"})]})])
        for key, value in (("background", c["surface"]), ("foreground", c["ink"]),
                           ("selectBackground", c["accent"]), ("selectForeground", c["on_accent"])):
            self.root.option_add(f"*TCombobox*Listbox.{key}", value)
