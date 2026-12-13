"""python test_app.py — 임시 폴더에서만 동작."""
import os
import tempfile
import tkinter as tk
import unicodedata
from datetime import datetime
from pathlib import Path

import app
import engine as eng


def make(root, *names):
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")


def tree(root):
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8") if p.is_file() else None
            for p in root.rglob("*")}


def fails(fn, *args):
    try:
        fn(*args)
    except (ValueError, OSError):
        return True
    return False


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    eng.HISTORY = base / "history.json"
    root = base / "work"
    make(root, "a.txt", "b.txt", "IMG 10.JPG", "IMG 2.JPG", "sub/c (1).txt", "sub/deep/d.txt")
    original = tree(root)

    # 번호: 자연 정렬(2 다음 10), 자릿수
    rows = eng.plan(str(root), [{"type": "number", "pad": 3}], {"exts": "jpg"})
    assert [r["new"] for r in rows] == ["IMG 2_001.JPG", "IMG 10_002.JPG"], rows

    # 충돌, 자동 번호, 예약 이름
    same = [{"type": "replace", "find": "^.*$", "to": "same", "regex": True}]
    assert all(r["status"] == "error" for r in eng.plan(str(root), same, {}))
    assert [r["new"] for r in eng.plan(str(root), same, {"autofix": True, "exts": "txt"})] == ["same.txt", "same (2).txt"]
    assert eng.name_error("con.txt") and eng.name_error("a?") and eng.name_error("x.") and not eng.name_error("a.txt")

    # 정리 규칙과 NFD 한글
    nfd = unicodedata.normalize("NFD", "한글  파일 (1)")
    assert eng.apply_rule({"type": "clean", "nfc": True, "copies": True, "spaces": "_"}, nfd, "", 0, 0)[0] == "한글_파일"
    assert eng.apply_rule({"type": "clean", "copies": True}, "결산 (2024)", "", 0, 0)[0] == "결산 (2024)"

    # 날짜 규칙 (한글 형식 포함)
    ts = datetime(2026, 1, 31, 12).timestamp()
    assert eng.apply_rule({"type": "date", "format": "%Y년 %m월 %d일"}, "a", "", 0, ts)[0] == "2026년 01월 31일_a"

    # 맞바꾸기 + 대소문자 + 상위/하위 폴더 동시 변경, 그리고 되돌리기
    eng.apply(str(root), [
        {"rel": "a.txt", "new": "b.txt"}, {"rel": "b.txt", "new": "a.txt"},
        {"rel": "IMG 2.JPG", "new": "img 2.jpg"}, {"rel": "sub", "new": "SUB2"},
        {"rel": "sub/deep", "new": "deeper"}, {"rel": "sub/deep/d.txt", "new": "e.txt"}])
    after = tree(root)
    assert after["a.txt"] == "b.txt" and after["b.txt"] == "a.txt"
    assert "img 2.jpg" in after and "SUB2/deeper/e.txt" in after, after
    info = eng.describe(eng.load_history()[-1])
    assert ["sub/deep/d.txt", "e.txt"] in info["changes"] and len(info["changes"]) == 6, info
    eng.undo()
    assert tree(root) == original

    # 기록 삭제: 고른 것만, 그다음 전부. 파일은 그대로
    eng.apply(str(root), [{"rel": "a.txt", "new": "k.txt"}])
    eng.apply(str(root), [{"rel": "k.txt", "new": "a.txt"}])
    first, second = (eng.describe(b)["id"] for b in eng.load_history())
    eng.delete_history(first)
    assert [eng.describe(b)["id"] for b in eng.load_history()] == [second]
    eng.delete_history()
    assert eng.load_history() == [] and tree(root) == original

    # 도중에 꺼진 작업(done=False)도 되돌리기
    ops = eng.build_ops(str(root), [{"rel": "a.txt", "new": "b.txt"}, {"rel": "b.txt", "new": "a.txt"}])
    eng.save_history([{"count": 2, "ops": ops, "done": False}])
    for src, dst in ops[:3]:
        eng.move(src, dst)
    eng.undo()
    assert tree(root) == original

    # 거부: 기존 파일 덮어쓰기, 폴더 밖 경로
    assert fails(eng.apply, str(root), [{"rel": "a.txt", "new": "b.txt"}])
    assert fails(eng.apply, str(root), [{"rel": "../history.json", "new": "x"}])
    assert fails(eng.apply, str(root), [{"rel": "a.txt", "new": "..\\x"}])
    assert tree(root) == original

    # 중간에 실패하면 전부 원상복구
    real, calls = eng.os.rename, []
    def flaky(src, dst):
        calls.append(1)
        if len(calls) == 3:
            raise PermissionError("locked")
        real(src, dst)
    eng.os.rename = flaky
    assert fails(eng.apply, str(root), [{"rel": "a.txt", "new": "x.txt"}, {"rel": "b.txt", "new": "y.txt"}])
    eng.os.rename = real
    assert tree(root) == original and eng.load_history() == []

    # 화면: 규칙 추가 → 미리보기 → 바꾸기 → 되돌리기 → 기록 삭제 → 테마 전환
    app.SETTINGS = base / "settings.json"
    app.messagebox.askyesno = lambda *_a, **_k: True
    errors = []
    app.messagebox.showerror = lambda *a, **_k: errors.append(a)
    window = tk.Tk()
    window.report_callback_exception = lambda _t, error, _tb: errors.append(error)
    ui = app.App(window)
    ui.folder.set(str(root))
    for kind in app.RULES:
        ui.add_rule(kind)
    ui.rules = []
    ui.add_rule("add")
    ui.rules[0]["prefix"] = "new_"
    ui.preview()
    window.update()
    assert str(ui.apply_button["state"]) == "normal", ui.summary["text"]
    ui.toggle(0)
    ui.preview()
    assert ui.rows[0]["status"] == "off"
    ui.click_head(type("E", (), {"x": 1})())
    ui.preview()
    ui.apply()
    assert "new_a.txt" in tree(root)
    ui.undo()
    assert tree(root) == original
    ui.apply()
    ui.show_history()
    ui.history_tree.selection_set(ui.history_tree.get_children()[0])
    ui.delete_selected()
    assert eng.load_history() == []
    # 새 이름으로 통일: 오래된 것부터 '날짜_번호', 확장자는 소문자
    fresh = base / "fresh"
    for day, name in enumerate(("IMG 10.JPG", "b.txt", "a.txt", "IMG 2.JPG"), 1):
        make(fresh, name)
        stamp = datetime(2026, 1, day, 12).timestamp()
        os.utime(fresh / name, (stamp, stamp))
    ui.folder.set(str(fresh))
    ui.rename_fresh()
    assert [r["new"] for r in ui.rows] == ["2026-01-01_001.jpg", "2026-01-02_002.txt",
                                          "2026-01-03_003.txt", "2026-01-04_004.jpg"], ui.rows
    ui.toggle_theme()
    window.update()
    assert app.load_settings()["theme"] == "dark" and app.load_settings()["sort"] == "수정한 날짜순"
    assert not errors, errors
    window.destroy()

print("OK")
