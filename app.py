"""이름표: 폴더 안 파일/폴더 이름 일괄 정리 앱. `pythonw app.py`로 실행. 서버·브라우저·인터넷을 쓰지 않음."""
import copy
import csv
import ctypes
import difflib
import json
import os
import re
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, simpledialog, ttk

import engine
import soft
from soft import THEMES

HERE = Path(__file__).resolve().parent
SETTINGS = Path.home() / ".nametag_settings.json"
FONT = "Malgun Gothic"  # 둥근 글꼴이 깔려 있으면 시작할 때 바뀜

POS = [("prefix", "앞에"), ("suffix", "뒤에"), ("replace", "이름 전체를 대체")]
# 규칙 종류: (이름, 기본값, 입력칸[(키, 라벨, 종류)])  종류: None=글자, bool=체크, list=선택
RULES = {
    "replace": ("찾아 바꾸기", {"find": "", "to": ""},
                [("find", "찾을 글자", None), ("to", "바꿀 글자", None), ("regex", "정규식 사용 ($1 가능)", bool),
                 ("case", "대소문자 구분", bool), ("ext", "확장자까지 포함", bool)]),
    "add": ("앞뒤에 붙이기", {"prefix": "", "suffix": ""},
            [("prefix", "앞에 붙일 글자", None), ("suffix", "뒤에 붙일 글자", None)]),
    "number": ("번호 매기기", {"start": "1", "step": "1", "pad": "3", "pos": "suffix", "sep": "_"},
               [("start", "시작 번호", None), ("step", "간격", None), ("pad", "자릿수", None), ("sep", "구분 글자", None),
                ("pos", "위치", POS), ("perfolder", "폴더마다 다시 시작", bool),
                ("split", "동영상은 문자 (A, B, C)", bool)]),
    "date": ("수정 날짜 넣기", {"format": "%Y-%m-%d", "pos": "prefix", "sep": "_"},
             [("format", "날짜 모양", [("%Y-%m-%d", "2026-01-31"), ("%Y%m%d", "20260131"), ("%y%m%d", "260131"),
                                   ("%Y-%m-%d_%H%M", "2026-01-31_1405"), ("%Y년 %m월 %d일", "2026년 01월 31일")]),
              ("sep", "구분 글자", None), ("pos", "위치", POS)]),
    "clean": ("깔끔하게 정리", {"nfc": True, "collapse": True, "spaces": "keep"},
              [("nfc", "한글 자소 분리 합치기", bool), ("collapse", "겹친 공백·앞뒤 기호 정리", bool),
               ("copies", "“(1)”, “- 복사본” 지우기", bool), ("brackets", "괄호와 그 안의 글자 지우기", bool),
               ("special", "특수문자 지우기", bool),
               ("spaces", "공백 처리", [("keep", "그대로"), ("_", "밑줄(_)로"), ("-", "하이픈(-)으로"), ("", "없애기")])]),
    "case": ("대소문자", {"mode": "lower"},
             [("mode", "바꿀 모양", [("lower", "모두 소문자"), ("upper", "모두 대문자"), ("title", "단어 첫 글자만 대문자")])]),
    "remove": ("글자 수로 지우기", {"first": "0", "last": "0"},
               [("first", "앞에서 몇 글자", None), ("last", "뒤에서 몇 글자", None)]),
    "ext": ("확장자", {"mode": "lower", "value": ""},
            [("mode", "처리", [("lower", "소문자로"), ("upper", "대문자로"), ("set", "다른 확장자로")]),
             ("value", "새 확장자", None)]),
}
KINDS = {"파일만": "files", "사진·동영상": "media", "폴더만": "folders", "파일과 폴더": "both"}
SORTS = {"이름순": "name", "수정한 날짜순": "date", "크기순": "size"}


def size_text(n):
    return f"{n} B" if n < 1024 else f"{n / 1024:.1f} KB" if n < 1048576 else f"{n / 1048576:.1f} MB"


def diff(old, new):
    """[(글자, 바뀜 여부)] 두 벌: 지금 이름, 바뀔 이름."""
    left, right = [], []

    def push(parts, text, changed):
        if not text:
            return
        if parts and parts[-1][1] == changed:
            parts[-1] = (parts[-1][0] + text, changed)
        else:
            parts.append((text, changed))

    for tag, a1, a2, b1, b2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        # 한두 글자만 우연히 같은 곳은 바뀐 것으로 묶어야 강조가 조각나지 않음
        changed = tag != "equal" or (a2 - a1 < 3 and old != new)
        push(left, old[a1:a2], changed)
        push(right, new[b1:b2], changed)
    return left, right


def load_settings():
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class App:
    def __init__(self, root):
        self.root = root
        saved = load_settings()
        self.theme = saved.get("theme") if saved.get("theme") in THEMES else "light"
        self.rules = [r for r in saved.get("rules", []) if r.get("type") in RULES]
        self.presets = saved.get("presets", {})
        self.folder = tk.StringVar(value=saved.get("folder", ""))
        self.query, self.exts, self.preset = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.kind, self.sort = tk.StringVar(value=saved.get("kind") if saved.get("kind") in KINDS else "파일만"), tk.StringVar(value=saved.get("sort") if saved.get("sort") in SORTS else "이름순")
        self.flags = {k: tk.BooleanVar(value=bool(saved.get("flags", {}).get(k)))
                      for k in ("desc", "recursive", "leaf", "hidden", "autofix")}
        for var in (self.folder, self.query, self.exts, self.kind, self.sort, *self.flags.values()):
            var.trace_add("write", lambda *_: self.changed())
        self.rows, self.excluded, self.shown_folder, self.cursor = [], set(), "", 0
        self.message = ("", "")
        self.timer = self.toast_timer = None
        self.scale = root.winfo_fpixels("1i") / 96
        global FONT
        FONT = soft.pick_font(root)
        self.soft = soft.Soft(root, self.px, FONT)
        self.lines, self.folder_rows = [], {}
        root.title("이름표 - 파일 이름 정리")
        root.geometry(f"{min(self.px(1280), root.winfo_screenwidth())}x{min(self.px(820), root.winfo_screenheight() - self.px(80))}")
        root.minsize(self.px(940), self.px(560))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.unbind_class("TCombobox", "<MouseWheel>")  # 스크롤하다 값이 바뀌는 것 방지
        root.bind("<Control-Return>", lambda _e: self.apply())
        root.bind("<Control-z>", self.undo_key)
        root.bind("<slash>", self.search_key)
        self.build()
        self.preview()

    def px(self, n):
        return int(n * self.scale)

    # ---------- 화면 ----------
    def frame(self, parent, bg="bg", **kw):
        return tk.Frame(parent, bg=self.colors[bg], **kw)

    def card(self, parent, pad=8):
        """둥근 카드. 안에 넣는 위젯은 흰 바탕(surface) 위에 놓임."""
        return ttk.Frame(parent, style="Soft.TFrame", padding=self.px(pad))

    def label(self, parent, text="", bg="bg", fg="ink", size=10, bold=False, **kw):
        return tk.Label(parent, text=text, bg=self.colors[bg], fg=self.colors[fg],
                        font=(FONT, size, "bold") if bold else (FONT, size), **kw)

    def check(self, parent, text, var, bg="bg", command=None):
        return ttk.Checkbutton(parent, text=text, variable=var, command=command,
                               style="Card.TCheckbutton" if bg == "surface" else "TCheckbutton")

    def build(self):
        if self.toast_timer:  # 지워질 알림창을 나중에 건드리지 않게
            self.root.after_cancel(self.toast_timer)
            self.toast_timer = None
        for child in self.root.winfo_children():
            child.destroy()
        c, px = self.colors, self.px
        self.soft.apply(self.theme)
        self.root.configure(bg=c["bg"])
        self.build_header()

        body = self.frame(self.root)
        body.pack(fill="both", expand=True, padx=px(20), pady=(px(4), px(16)))
        left = self.frame(body, width=px(330))
        left.pack(side="left", fill="y", padx=(0, px(16)))
        left.pack_propagate(False)
        right = self.frame(body)
        right.pack(side="left", fill="both", expand=True)
        self.build_rules(left)
        self.build_table(right)
        self.toast_label = self.label(self.root, size=10, padx=px(18), pady=px(9))

    def build_header(self):
        c, px = self.colors, self.px
        inner = self.frame(self.root)
        inner.pack(fill="x", padx=px(20), pady=px(14))
        tape = tk.Canvas(inner, width=px(96), height=px(36), bg=c["bg"], highlightthickness=0)
        self.pill(tape, px(2), px(2), px(94), px(34), c["tape"])
        tape.create_oval(px(13), px(14), px(21), px(22), fill=c["bg"], outline="")
        tape.create_text(px(56), px(18), text="이름표", fill=c["tape_ink"], font=(FONT, 13, "bold"))
        tape.pack(side="left", padx=(0, px(14)))
        for text, command in (("🌙 밝게/어둡게", self.toggle_theme), ("🗂 작업 기록", self.show_history),
                              ("🔄 새로고침", self.changed), ("📂 폴더 선택", self.pick)):
            ttk.Button(inner, text=text, command=command).pack(side="right", padx=(px(8), 0))
        ttk.Entry(inner, textvariable=self.folder, font=(FONT, 10)).pack(side="left", fill="x", expand=True)

    def pill(self, canvas, x1, y1, x2, y2, fill):
        r = min((y2 - y1) / 2, self.px(9), max((x2 - x1) / 2, 1))
        points = (x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2,
                  x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1)
        canvas.create_polygon(points, smooth=True, fill=fill, outline="")

    def build_rules(self, parent):
        c, px = self.colors, self.px
        ttk.Button(parent, text="✨ 사진·동영상 한 번에 정리", style="Primary.TButton", command=self.tidy_media).pack(fill="x")
        self.label(parent, "최하위 폴더마다 사진은 2026-01-31_001,\n동영상은 2026-01-31_A 로 지어요.",
                   fg="muted", size=8, justify="left").pack(anchor="w", pady=(px(4), px(10)))
        self.label(parent, "규칙", size=12, bold=True).pack(anchor="w")
        chips = self.frame(parent)
        chips.pack(fill="x", pady=(px(4), px(8)))
        chips.columnconfigure((0, 1), weight=1)
        for i, (kind, (title, _, _)) in enumerate(RULES.items()):
            ttk.Button(chips, text="+ " + title, style="Chip.TButton", command=lambda k=kind: self.add_rule(k)).grid(
                row=i // 2, column=i % 2, sticky="ew", padx=px(2), pady=px(2))

        presets = self.frame(parent)
        presets.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.preset_box = ttk.Combobox(presets, textvariable=self.preset, state="readonly", values=list(self.presets), width=12)
        self.preset_box.pack(side="left", fill="x", expand=True)
        self.preset_box.bind("<<ComboboxSelected>>", self.load_preset)
        for text, command in (("저장", self.save_preset), ("삭제", self.delete_preset)):
            ttk.Button(presets, text=text, command=command, width=5).pack(side="left", padx=(px(6), 0))
        self.label(parent, "프리셋 (자주 쓰는 규칙 묶음)", fg="muted", size=9).pack(side="bottom", anchor="w")

        area = self.frame(parent)
        area.pack(fill="both", expand=True)
        self.rule_canvas = tk.Canvas(area, bg=c["bg"], highlightthickness=0)
        bar = ttk.Scrollbar(area, orient="vertical", command=self.rule_canvas.yview)
        self.rule_canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.rule_canvas.pack(side="left", fill="both", expand=True)
        self.rule_list = self.frame(self.rule_canvas)
        window = self.rule_canvas.create_window(0, 0, window=self.rule_list, anchor="nw")
        self.rule_canvas.bind("<Configure>", lambda e: self.rule_canvas.itemconfigure(window, width=e.width))
        self.rule_list.bind("<Configure>", lambda _e: self.rule_canvas.configure(
            scrollregion=(0, 0, 0, max(self.rule_list.winfo_reqheight(), self.rule_canvas.winfo_height()))))
        area.bind("<Enter>", lambda _e: self.root.bind_all("<MouseWheel>", self.wheel_rules))
        area.bind("<Leave>", lambda _e: self.root.unbind_all("<MouseWheel>"))
        self.render_rules()

    def wheel_rules(self, event):
        self.rule_canvas.yview_scroll(-event.delta // 120, "units")

    def render_rules(self):
        px = self.px
        for child in self.rule_list.winfo_children():
            child.destroy()
        self.rule_vars = []  # tk 변수는 참조를 잡고 있지 않으면 사라짐
        if not self.rules:
            self.label(self.rule_list, "위 버튼으로 규칙을 추가하세요.\n위에서부터 차례로 적용돼요.", fg="muted", size=9,
                       justify="left").pack(anchor="w", pady=px(8))
        for i, rule in enumerate(self.rules):
            title, _, fields = RULES[rule["type"]]
            card = self.card(self.rule_list, 10)
            card.pack(fill="x", pady=(0, px(10)), padx=(0, px(4)))
            head = self.frame(card, "surface")
            head.pack(fill="x", pady=(0, px(4)))
            on = tk.BooleanVar(value=rule.get("on", True))
            self.bind_rule(rule, "on", on)
            box = self.check(head, title, on, "surface")
            box.pack(side="left")
            for text, command, enabled in (("✕", lambda i=i: self.drop_rule(i), True),
                                           ("↓", lambda i=i: self.move_rule(i, 1), i < len(self.rules) - 1),
                                           ("↑", lambda i=i: self.move_rule(i, -1), i > 0)):
                ttk.Button(head, text=text, style="Card.Icon.TButton", command=command, width=2,
                           state="normal" if enabled else "disabled").pack(side="right", padx=px(1))
            grid = self.frame(card, "surface")
            grid.pack(fill="x")
            grid.columnconfigure((0, 1), weight=1, uniform="f")
            row, col = 0, 0
            for key, text, kind in fields:
                if kind is bool:
                    row, col = row + (col > 0), 0
                    var = tk.BooleanVar(value=bool(rule.get(key)))
                    self.bind_rule(rule, key, var)
                    self.check(grid, text, var, "surface").grid(row=row, column=0, columnspan=2, sticky="w")
                    row += 1
                    continue
                cell = self.frame(grid, "surface")
                wide = key in ("format", "spaces", "pos")
                if wide:
                    row, col = row + (col > 0), 0
                cell.grid(row=row, column=col, columnspan=2 if wide else 1, sticky="ew", padx=px(2), pady=px(2))
                self.label(cell, text, "surface", "muted", 8).pack(anchor="w")
                if isinstance(kind, list):
                    labels = dict(kind)
                    var = tk.StringVar(value=labels.get(rule.get(key), kind[0][1]))
                    self.bind_rule(rule, key, var, {t: v for v, t in kind})
                    ttk.Combobox(cell, textvariable=var, values=list(labels.values()), state="readonly", width=8,
                                 style="Card.TCombobox").pack(fill="x")
                else:
                    var = tk.StringVar(value=rule.get(key, ""))
                    self.bind_rule(rule, key, var)
                    ttk.Entry(cell, textvariable=var, width=8, style="Card.TEntry", font=(FONT, 10)).pack(fill="x")
                if wide or col == 1:
                    row, col = row + 1, 0
                else:
                    col = 1

    def bind_rule(self, rule, key, var, values=None):
        self.rule_vars.append(var)

        def update(*_):
            rule[key] = values[var.get()] if values else var.get()
            self.changed()

        var.trace_add("write", update)

    def add_rule(self, kind):
        self.rules.append({"type": kind, "on": True, **RULES[kind][1]})
        self.render_rules()
        self.changed()

    def tidy_media(self):
        """최하위 폴더마다 사진은 날짜_번호, 동영상은 날짜_문자. 오래된 것부터."""
        self.kind.set("사진·동영상")
        self.sort.set("수정한 날짜순")
        self.query.set("")
        self.exts.set("")
        for key, value in (("desc", False), ("recursive", True), ("leaf", True)):
            self.flags[key].set(value)
        self.excluded.clear()
        self.rules = [{"type": "number", "on": True, **RULES["number"][1], "pos": "replace", "perfolder": True, "split": True},
                      {"type": "date", "on": True, **RULES["date"][1]},
                      {"type": "ext", "on": True, **RULES["ext"][1]}]
        self.render_rules()
        self.preview()
        if not self.rows:
            self.toast("최하위 폴더에 사진·동영상이 없어요" if self.shown_folder else "먼저 정리할 폴더를 골라 주세요")

    def drop_rule(self, i):
        del self.rules[i]
        self.render_rules()
        self.changed()

    def move_rule(self, i, step):
        self.rules[i], self.rules[i + step] = self.rules[i + step], self.rules[i]
        self.render_rules()
        self.changed()

    def build_table(self, parent):
        c, px = self.colors, self.px
        line = self.frame(parent)
        line.pack(fill="x")
        for text, var, choices, width, grow in (("이름 검색 ( / )", self.query, None, 14, True),
                                                ("확장자 (예: jpg, png)", self.exts, None, 16, False),
                                                ("대상", self.kind, list(KINDS), 12, False),
                                                ("정렬", self.sort, list(SORTS), 13, False)):
            cell = self.frame(line)
            cell.pack(side="left", fill="x", expand=grow, padx=(0, px(8)))
            self.label(cell, text, fg="muted", size=8).pack(anchor="w")
            if choices:
                ttk.Combobox(cell, textvariable=var, values=choices, state="readonly", width=width).pack(fill="x")
            else:
                entry = ttk.Entry(cell, textvariable=var, width=width)
                entry.pack(fill="x")
                if var is self.query:
                    self.search_entry = entry
        checks = self.frame(parent)
        checks.pack(fill="x", pady=(px(6), px(8)))
        for key, text in (("desc", "역순"), ("recursive", "하위 폴더"), ("leaf", "최하위 폴더만"), ("hidden", "숨김 항목"),
                          ("autofix", "겹치면 번호 붙이기")):
            self.check(checks, text, self.flags[key]).pack(side="left", padx=(0, px(14)))

        actions = self.frame(parent)
        actions.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.apply_button = ttk.Button(actions, text="이름 바꾸기", style="Primary.TButton", command=self.apply, state="disabled")
        self.apply_button.pack(side="right")
        ttk.Button(actions, text="되돌리기", command=self.undo).pack(side="right", padx=px(8))
        ttk.Button(actions, text="목록 CSV 저장", command=self.save_csv).pack(side="right")
        self.summary = self.label(actions, bold=True, anchor="w")
        self.summary.pack(side="left", fill="x", expand=True)
        self.detail = self.label(parent, fg="muted", size=9, anchor="w", width=1)
        self.detail.pack(side="bottom", fill="x", pady=(px(4), 0))

        box = self.card(parent, 10)
        box.pack(fill="both", expand=True)
        self.head_canvas = tk.Canvas(box, height=px(32), bg=c["surface"], highlightthickness=0)
        self.head_canvas.pack(fill="x")
        self.head_canvas.bind("<Button-1>", self.click_head)
        bar = ttk.Scrollbar(box, orient="vertical", command=self.scroll)
        bar.pack(side="right", fill="y")
        self.table = tk.Canvas(box, bg=c["surface"], highlightthickness=1, highlightbackground=c["surface"],
                               highlightcolor=c["accent"], yscrollcommand=bar.set, takefocus=1,
                               yscrollincrement=px(24))
        self.table.pack(fill="both", expand=True)
        self.table.bind("<Configure>", lambda _e: self.draw())
        self.table.bind("<Button-1>", self.click_row)
        self.table.bind("<MouseWheel>", lambda e: self.scroll("scroll", -e.delta // 60, "units"))
        self.table.bind("<Up>", lambda _e: self.move_cursor(-1))
        self.table.bind("<Down>", lambda _e: self.move_cursor(1))
        self.table.bind("<space>", lambda _e: self.toggle(self.cursor))
        self.fonts = {name: tkfont.Font(family=FONT, size=size, weight=weight, overstrike=strike) for name, size, weight, strike in
                      (("name", 10, "normal", 0), ("new", 10, "bold", 0), ("gone", 10, "normal", 1), ("small", 8, "normal", 0))}
        self.show_summary()

    # ---------- 표 ----------
    def columns(self):
        width = max(self.table.winfo_width(), self.px(500))
        check, status = self.px(40), self.px(190)
        name = (width - check - status) // 2
        return [0, check, check + name, check + 2 * name, width]

    def scroll(self, *args):
        self.table.yview(*args)
        self.draw()

    def segments(self, x, y, limit, parts):
        """[(글자, 글꼴, 글자색, 배경색)]을 이어 그림. 넘치면 …로 자름."""
        for text, name, fg, bg in parts:
            font = self.fonts[name]
            cut = False
            if x + font.measure(text) > limit:
                cut = True
                while text and x + font.measure(text + "…") > limit:
                    text = text[:-1]
                text += "…"
            width = font.measure(text)
            if bg:
                self.pill(self.table, x - self.px(1), y - self.px(11), x + width + self.px(1), y + self.px(11), bg)
            self.table.create_text(x, y, text=text, anchor="w", font=font, fill=fg)
            x += width
            if cut:
                return

    def mark(self, canvas, x, y, on, partial=False):
        c, size, r = self.colors, self.px(18), self.px(6)
        if partial:
            canvas.create_image(x, y, image=self.soft.image(size, r, c["accent"], c["surface"]))
            canvas.create_line(x - self.px(4), y, x + self.px(4), y, fill=c["on_accent"], width=self.px(2))
            return
        image = (self.soft.image(size, r, c["accent"], c["surface"], check=c["on_accent"]) if on
                 else self.soft.image(size, r, c["surface"], c["surface"], edge=c["muted"]))
        canvas.create_image(x, y, image=image)

    def make_lines(self):
        """화면 줄 목록. 하위 폴더가 섞이면 폴더 제목 줄을 끼움: (폴더, None) 또는 (None, 행 번호)."""
        self.folder_rows = {}
        for i, row in enumerate(self.rows):
            self.folder_rows.setdefault(os.path.dirname(row["rel"]), []).append(i)
        self.lines = []
        for folder, indexes in self.folder_rows.items():
            if len(self.folder_rows) > 1 or folder:
                self.lines.append((folder, None))
            self.lines += [(None, i) for i in indexes]

    def draw(self):
        c, px, table = self.colors, self.px, self.table
        cols, height = self.columns(), px(46)
        view = table.winfo_height()
        table.configure(scrollregion=(0, 0, 0, max(len(self.lines) * height, view)))
        table.delete("all")
        self.head_canvas.delete("all")
        off = sum(r["status"] == "off" for r in self.rows)
        self.pill(self.head_canvas, cols[1], px(3), cols[-1] - px(2), px(30), c["sunken"])
        self.mark(self.head_canvas, px(21), px(16), bool(self.rows) and not off, 0 < off < len(self.rows))
        for i, text in enumerate(("지금 이름", "바뀔 이름", "상태"), 1):
            self.head_canvas.create_text(cols[i] + px(10), px(16), text=text, anchor="w", fill=c["muted"], font=(FONT, 9, "bold"))
        if not self.rows:
            title, text = self.message
            middle = max(table.winfo_width(), px(500)) // 2
            table.create_text(middle, px(64), text="🗂", fill=c["accent"], font=(FONT, 28))
            table.create_text(middle, px(112), text=title, fill=c["ink"], font=(FONT, 13, "bold"))
            table.create_text(middle, px(142), text=text, fill=c["muted"], font=(FONT, 10), width=px(520), justify="center")
            return
        # 보이는 줄만 그리므로 항목이 많아도 버벅이지 않음
        first = max(int(table.canvasy(0)) // height, 0)
        for line in range(first, min(first + view // height + 2, len(self.lines))):
            folder, i = self.lines[line]
            top = line * height
            mid = top + px(23)
            if i is None:
                members = [self.rows[j] for j in self.folder_rows[folder]]
                kinds = [engine.category(r["old"]) for r in members if not r["is_dir"]]
                self.pill(table, px(6), top + px(10), cols[-1] - px(6), top + height - px(4), c["sunken"])
                self.segments(px(16), top + px(26), cols[-1] - px(12), [
                    ("📁 " + (folder or "(고른 폴더)"), "new", c["ink"], None),
                    (f"    사진 {kinds.count('image')}  동영상 {kinds.count('video')}  전체 {len(members)}", "small", c["muted"], None)])
                continue
            row = self.rows[i]
            status = row["status"]
            if status == "error":
                self.pill(table, px(4), top + px(3), cols[-1] - px(4), top + height - px(3), c["bad_bg"])
            if i == self.cursor:
                self.pill(table, 0, top + px(12), px(5), top + height - px(12), c["accent"])
            table.create_line(cols[1], top + height, cols[-1] - px(8), top + height, fill=c["line"])
            self.mark(table, px(21), mid, status != "off")
            ink = "muted" if status in ("off", "same") else "ink"
            before, after = diff(row["old"], row["new"]) if status in ("ok", "error") else ([(row["old"], False)], [(row["new"], False)])
            media = "📁 " if row["is_dir"] else {"image": "🖼 ", "video": "🎬 "}.get(engine.category(row["old"]), "")
            self.segments(cols[1] + px(8), mid, cols[2] - px(8), [(media, "name", c["muted"], None)] + [
                (t, "gone" if changed else "name", c["bad"] if changed else c[ink], None) for t, changed in before])
            self.segments(cols[2] + px(8), mid, cols[3] - px(8), [
                (t, "new", c["tape_ink"] if changed else c[ink], c["tape"] if changed else None) for t, changed in after])
            state = {"ok": "변경", "same": "그대로", "off": "제외", "error": row["message"]}[status]
            self.segments(cols[3] + px(8), top + px(15), cols[4] - px(6),
                          [(state, "small", c["bad" if status == "error" else "accent"], None)])
            info = f"{'폴더' if row['is_dir'] else size_text(row['size'])}, {datetime.fromtimestamp(row['mtime']):%Y-%m-%d}"
            self.segments(cols[3] + px(8), top + px(32), cols[4] - px(6), [(info, "small", c["muted"], None)])

    def show_detail(self):
        if 0 <= self.cursor < len(self.rows):
            row = self.rows[self.cursor]
            self.detail.configure(text=f"{row['old']}  →  {row['new']}" + (f"   ({row['message']})" if row["message"] else ""))
        else:
            self.detail.configure(text="")

    def click_row(self, event):
        self.table.focus_set()
        line = int(self.table.canvasy(event.y)) // self.px(46)
        if 0 <= line < len(self.lines) and self.lines[line][1] is not None:
            self.cursor = self.lines[line][1]
            if event.x < self.px(40):
                self.toggle(self.cursor)
            self.draw()
            self.show_detail()

    def move_cursor(self, step):
        if not self.rows:
            return
        self.cursor = min(max(self.cursor + step, 0), len(self.rows) - 1)
        height, top, view = self.px(46), self.table.canvasy(0), self.table.winfo_height()
        total = max(len(self.lines) * height, view)
        line = self.lines.index((None, self.cursor))
        if line * height < top:
            self.table.yview_moveto(line * height / total)
        elif (line + 1) * height > top + view:
            self.table.yview_moveto(((line + 1) * height - view) / total)
        self.draw()
        self.show_detail()

    def toggle(self, i):
        if 0 <= i < len(self.rows):
            self.excluded ^= {self.rows[i]["rel"]}
            self.cursor = i
            self.changed()

    def click_head(self, event):
        if event.x < self.px(40):
            self.excluded = set() if any(r["status"] == "off" for r in self.rows) else {r["rel"] for r in self.rows}
            self.changed()

    # ---------- 미리보기 ----------
    @property
    def colors(self):
        return THEMES[self.theme]

    def options(self):
        return {"kind": KINDS[self.kind.get()], "sort": SORTS[self.sort.get()], "query": self.query.get(),
                "exts": self.exts.get(), "excluded": list(self.excluded),
                **{k: v.get() for k, v in self.flags.items()}}

    def changed(self):
        if not hasattr(self, "apply_button"):
            return
        self.apply_button.configure(state="disabled")  # 새 미리보기 전에는 적용 금지
        if self.timer:
            self.root.after_cancel(self.timer)
        self.timer = self.root.after(200, self.preview)

    def preview(self):
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
        folder = self.folder.get().strip().strip('"')
        if folder != self.shown_folder:
            self.excluded.clear()
            self.cursor = 0
            self.table.yview_moveto(0)
        self.shown_folder, self.rows = folder, []
        try:
            if not folder:
                self.message = ("정리할 폴더를 골라 주세요", "‘폴더 선택’을 누르거나 위 칸에 경로를 붙여넣으세요.")
            elif not os.path.isabs(folder) or not os.path.isdir(folder):
                self.message = ("폴더를 찾을 수 없어요", "전체 경로를 확인해 주세요.")
            else:
                self.root.configure(cursor="watch")
                self.root.update_idletasks()
                self.rows = engine.plan(folder, self.rules, self.options())
                self.message = ("해당하는 항목이 없어요", "검색어, 확장자, 대상 설정을 확인해 보세요.")
        except re.error as error:
            self.message = ("정규식이 잘못됐어요", str(error))
        except Exception as error:  # 화면 경계: 모든 오류를 알려줌
            self.message = ("미리보기를 만들 수 없어요", str(error))
        self.root.configure(cursor="")
        self.cursor = min(self.cursor, max(len(self.rows) - 1, 0))
        self.make_lines()
        self.draw()
        self.show_summary()
        self.show_detail()
        self.save_settings()

    def show_summary(self):
        ok = sum(r["status"] == "ok" for r in self.rows)
        errors = sum(r["status"] == "error" for r in self.rows)
        text = (f"{errors}개에 문제가 있어요. 고치거나 선택을 해제하세요." if errors
                else f"전체 {len(self.rows)}개 중 {ok}개 변경" if self.rows else "")
        self.summary.configure(text=text, fg=self.colors["bad" if errors else "ink"])
        self.apply_button.configure(text=f"{ok}개 이름 바꾸기" if ok else "이름 바꾸기",
                                    state="normal" if ok and not errors else "disabled")

    # ---------- 동작 ----------
    def toast(self, text):
        if self.toast_timer:
            self.root.after_cancel(self.toast_timer)
        self.toast_label.configure(text=text, bg=self.colors["ink"], fg=self.colors["surface"])
        self.toast_label.place(relx=0.5, rely=1, y=-self.px(70), anchor="s")
        self.toast_label.lift()
        self.toast_timer = self.root.after(3500, self.toast_label.place_forget)

    def pick(self):
        if folder := filedialog.askdirectory(parent=self.root, title="정리할 폴더"):
            self.folder.set(os.path.normpath(folder))
            self.preview()

    def apply(self):
        if str(self.apply_button["state"]) == "disabled":
            return
        folder = self.shown_folder
        items = [{"rel": r["rel"], "new": r["new"]} for r in self.rows if r["status"] == "ok"]
        pairs = [(i["rel"], i["new"]) for i in items]
        folders = len({os.path.dirname(rel) for rel, _ in pairs})
        if not self.report("이렇게 바꿀까요?", f"폴더 {folders}곳, {len(items)}개\n{folder}", pairs, "이름 바꾸기"):
            return
        try:
            self.root.configure(cursor="watch")
            self.toast("이름을 바꾸는 중이에요")
            self.root.update_idletasks()
            count = engine.apply(folder, items)
        except Exception as error:
            messagebox.showerror("바꾸지 못했어요", str(error), parent=self.root)
            return self.preview()
        finally:
            self.root.configure(cursor="")
        self.excluded.clear()
        self.preview()
        self.toast(f"{count}개의 이름을 바꿨어요")
        self.report("정리를 마쳤어요 🎉", f"폴더 {folders}곳, {count}개를 바꿨어요. 마음에 안 들면 ‘되돌리기’를 누르세요.", pairs)

    def report(self, title, note, pairs, ok_text=None):
        """폴더별 '지금 이름 → 새 이름' 창. ok_text가 있으면 묻는 창이고, 그 버튼을 누르면 True."""
        px = self.px
        window = self.report_window = tk.Toplevel(self.root, bg=self.colors["bg"])
        window.title(title)
        window.geometry(f"{px(720)}x{px(520)}")
        window.transient(self.root)
        answer = [False]

        def done(value):
            answer[0] = value
            window.destroy()

        window.bind("<Escape>", lambda _e: done(False))
        self.label(window, title, size=14, bold=True).pack(anchor="w", padx=px(20), pady=(px(16), 0))
        self.label(window, note, fg="muted", size=9, justify="left", wraplength=px(670)).pack(
            anchor="w", padx=px(20), pady=(px(2), px(10)))
        buttons = self.frame(window)
        buttons.pack(side="bottom", fill="x", padx=px(20), pady=px(14))
        if ok_text:
            ttk.Button(buttons, text=ok_text, style="Primary.TButton", command=lambda: done(True)).pack(side="right")
            ttk.Button(buttons, text="취소", command=lambda: done(False)).pack(side="right", padx=px(8))
        else:
            ttk.Button(buttons, text="확인", style="Primary.TButton", command=lambda: done(True)).pack(side="right")
        card = self.card(window, 10)
        card.pack(fill="both", expand=True, padx=px(20))
        tree = self.report_tree = ttk.Treeview(card, show="tree", selectmode="browse")
        bar = ttk.Scrollbar(card, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        groups = {}
        for rel, new in pairs:
            groups.setdefault(os.path.dirname(rel), []).append((os.path.basename(rel), new))
        for folder, names in groups.items():
            node = tree.insert("", "end", open=len(pairs) <= 300, text=f"📁 {folder or '(고른 폴더)'}   {len(names)}개")
            for old, new in names[:500]:
                tree.insert(node, "end", text=f"{old}  →  {new}")
            if len(names) > 500:
                tree.insert(node, "end", text=f"외 {len(names) - 500}개")
        window.wait_visibility()
        window.grab_set()
        window.focus_set()
        self.root.wait_window(window)
        return answer[0]

    def undo(self):
        try:
            history = engine.load_history()
            if not history:
                return self.toast("되돌릴 작업이 없어요")
            batch = history[-1]
            if not messagebox.askyesno("되돌리기", f"마지막 작업을 되돌릴까요?\n\n{batch['folder']}\n{batch['count']}개 "
                                       f"({batch['time'].replace('T', ' ')})", parent=self.root):
                return
            count = engine.undo()
            self.excluded.clear()
            self.toast(f"{count}개를 되돌렸어요")
        except Exception as error:
            messagebox.showerror("되돌리지 못했어요", str(error), parent=self.root)
        self.preview()

    def undo_key(self, event):
        if not isinstance(event.widget, ttk.Entry):
            self.undo()

    def search_key(self, event):
        if not isinstance(event.widget, ttk.Entry):
            self.search_entry.focus_set()
            return "break"

    def show_history(self):
        px = self.px
        window = self.history_window = tk.Toplevel(self.root, bg=self.colors["bg"])
        window.title("작업 기록")
        window.geometry(f"{px(760)}x{px(480)}")
        window.transient(self.root)
        window.bind("<Escape>", lambda _e: window.destroy())
        self.label(window, "기록을 지워도 파일 이름은 그대로예요. 대신 그 작업은 되돌릴 수 없어요. 최근 50건까지 보관해요.",
                   "bg", "muted", 9).pack(anchor="w", padx=px(14), pady=(px(12), px(8)))
        buttons = self.frame(window)
        buttons.pack(side="bottom", fill="x", padx=px(14), pady=px(12))
        area = self.card(window, 10)
        area.pack(fill="both", expand=True, padx=px(14))
        tree = self.history_tree = ttk.Treeview(area, show="tree", selectmode="extended")
        bar = ttk.Scrollbar(area, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        ttk.Button(buttons, text="선택한 기록 삭제", command=self.delete_selected).pack(side="left")
        ttk.Button(buttons, text="전체 삭제", command=self.delete_all).pack(side="left", padx=px(8))
        ttk.Button(buttons, text="닫기", command=window.destroy).pack(side="right")
        self.fill_history()

    def fill_history(self):
        tree = self.history_tree
        tree.delete(*tree.get_children())
        try:
            batches = [engine.describe(b) for b in reversed(engine.load_history())]
        except Exception as error:
            return messagebox.showerror("기록을 읽지 못했어요", str(error), parent=self.history_window)
        for b in batches:
            state = "" if b["done"] else " (중단됨)"
            node = tree.insert("", "end", iid=b["id"],
                               text=f"{b['time'].replace('T', ' ')},  {b['count']}개{state},  {b['folder']}")
            for before, after in b["changes"][:500]:
                tree.insert(node, "end", text=f"{before}  →  {after}")
            if len(b["changes"]) > 500:
                tree.insert(node, "end", text=f"외 {len(b['changes']) - 500}개")
        if not batches:
            tree.insert("", "end", text="남아 있는 기록이 없어요.")

    def delete_selected(self):
        tree = self.history_tree
        ids = {tree.parent(i) or i for i in tree.selection()}  # 안쪽 줄을 골라도 그 작업 전체
        ids = [i for i in ids if not i.startswith("I")]  # "I001"은 안내 줄
        if not ids:
            return messagebox.showinfo("작업 기록", "지울 기록을 먼저 골라 주세요.", parent=self.history_window)
        if messagebox.askyesno("기록 삭제", f"기록 {len(ids)}건을 지울까요?", parent=self.history_window):
            for batch_id in ids:
                engine.delete_history(batch_id)
            self.fill_history()

    def delete_all(self):
        if messagebox.askyesno("기록 삭제", "기록을 전부 지울까요?", parent=self.history_window):
            engine.delete_history()
            self.fill_history()

    def save_csv(self):
        if not self.rows:
            return self.toast("저장할 목록이 없어요")
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension=".csv", initialfile="이름표_목록.csv",
                                            filetypes=[("CSV", "*.csv")])
        if not path:
            return
        safe = lambda v: f"'{v}" if str(v).startswith(("=", "+", "-", "@")) else v  # Excel 수식 실행 방지
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as file:
                writer = csv.writer(file)
                writer.writerow(["경로", "지금 이름", "바뀔 이름", "상태"])
                writer.writerows([safe(v) for v in (r["rel"], r["old"], r["new"], r["message"] or r["status"])] for r in self.rows)
            self.toast("목록을 저장했어요")
        except OSError as error:
            messagebox.showerror("저장하지 못했어요", str(error), parent=self.root)

    def load_preset(self, _event=None):
        if preset := self.presets.get(self.preset.get()):
            self.rules = copy.deepcopy(preset)
            self.render_rules()
            self.changed()

    def save_preset(self):
        if not self.rules:
            return self.toast("먼저 규칙을 추가하세요")
        name = simpledialog.askstring("프리셋 저장", "이름 (예: 여행 사진 정리)", initialvalue=self.preset.get(), parent=self.root)
        if name and name.strip():
            self.presets[name.strip()] = copy.deepcopy(self.rules)
            self.preset.set(name.strip())
            self.preset_box.configure(values=list(self.presets))
            self.save_settings()
            self.toast("프리셋을 저장했어요")

    def delete_preset(self):
        name = self.preset.get()
        if name not in self.presets:
            return self.toast("삭제할 프리셋을 먼저 골라 주세요")
        del self.presets[name]
        self.preset.set("")
        self.preset_box.configure(values=list(self.presets))
        self.save_settings()
        self.toast("프리셋을 삭제했어요")

    def toggle_theme(self):
        self.theme = "dark" if self.theme == "light" else "light"
        del self.apply_button
        self.build()
        self.preview()

    def save_settings(self):
        data = {"theme": self.theme, "rules": self.rules, "presets": self.presets, "folder": self.folder.get(), "sort": self.sort.get(),
                "kind": self.kind.get(), "flags": {k: v.get() for k, v in self.flags.items()}}
        temp = SETTINGS.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, SETTINGS)
        except OSError:
            self.toast("설정을 저장하지 못했어요")

    def close(self):
        self.save_settings()
        self.root.destroy()


def main():
    if os.name == "nt":
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # 흐릿하게 보이지 않게
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("nametag")  # 작업 표시줄 아이콘
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW(None, False, "nametag-app")
        if ctypes.get_last_error() == 183:  # 두 창이 기록 파일을 동시에 쓰지 않게
            ctypes.windll.user32.MessageBoxW(None, "이름표가 이미 켜져 있어요.", "이름표", 0x40)
            return
    root = tk.Tk()
    try:
        root.iconbitmap(default=str(HERE / "icon.ico"))
    except tk.TclError:
        pass
    root.report_callback_exception = lambda _t, error, _tb: messagebox.showerror("이름표 오류", str(error))
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
