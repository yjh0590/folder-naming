"""python test_app.py — 임시 폴더에서만 동작."""
import json
import tempfile
import threading
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import app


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
    app.HISTORY = base / "history.json"
    root = base / "work"
    make(root, "a.txt", "b.txt", "IMG 10.JPG", "IMG 2.JPG", "sub/c (1).txt", "sub/deep/d.txt")
    original = tree(root)

    # 번호: 자연 정렬(2 다음 10), 자릿수
    rows = app.plan(str(root), [{"type": "number", "pad": 3}], {"exts": "jpg"})
    assert [r["new"] for r in rows] == ["IMG 2_001.JPG", "IMG 10_002.JPG"], rows

    # 충돌, 자동 번호, 예약 이름
    same = [{"type": "replace", "find": "^.*$", "to": "same", "regex": True}]
    assert all(r["status"] == "error" for r in app.plan(str(root), same, {}))
    assert [r["new"] for r in app.plan(str(root), same, {"autofix": True, "exts": "txt"})] == ["same.txt", "same (2).txt"]
    assert app.name_error("con.txt") and app.name_error("a?") and app.name_error("x.") and not app.name_error("a.txt")

    # 정리 규칙과 NFD 한글
    nfd = unicodedata.normalize("NFD", "한글  파일 (1)")
    assert app.apply_rule({"type": "clean", "nfc": True, "copies": True, "spaces": "_"}, nfd, "", 0, 0)[0] == "한글_파일"
    assert app.apply_rule({"type": "clean", "copies": True}, "결산 (2024)", "", 0, 0)[0] == "결산 (2024)"

    # 날짜 규칙 (한글 형식 포함)
    ts = datetime(2026, 1, 31, 12).timestamp()
    assert app.apply_rule({"type": "date", "format": "%Y년 %m월 %d일"}, "a", "", 0, ts)[0] == "2026년 01월 31일_a"

    # 맞바꾸기 + 대소문자 + 상위/하위 폴더 동시 변경, 그리고 되돌리기
    app.apply(str(root), [
        {"rel": "a.txt", "new": "b.txt"}, {"rel": "b.txt", "new": "a.txt"},
        {"rel": "IMG 2.JPG", "new": "img 2.jpg"}, {"rel": "sub", "new": "SUB2"},
        {"rel": "sub/deep", "new": "deeper"}, {"rel": "sub/deep/d.txt", "new": "e.txt"}])
    after = tree(root)
    assert after["a.txt"] == "b.txt" and after["b.txt"] == "a.txt"
    assert "img 2.jpg" in after and "SUB2/deeper/e.txt" in after, after
    info = app.describe(app.load_history()[-1])
    assert ["sub/deep/d.txt", "e.txt"] in info["changes"] and len(info["changes"]) == 6, info
    app.undo()
    assert tree(root) == original

    # 기록 삭제: 고른 것만, 그다음 전부. 파일은 그대로
    app.apply(str(root), [{"rel": "a.txt", "new": "k.txt"}])
    app.apply(str(root), [{"rel": "k.txt", "new": "a.txt"}])
    first, second = (app.describe(b)["id"] for b in app.load_history())
    app.delete_history(first)
    assert [app.describe(b)["id"] for b in app.load_history()] == [second]
    app.delete_history()
    assert app.load_history() == [] and tree(root) == original

    # 도중에 꺼진 작업(done=False)도 되돌리기
    ops = app.build_ops(str(root), [{"rel": "a.txt", "new": "b.txt"}, {"rel": "b.txt", "new": "a.txt"}])
    app.save_history([{"count": 2, "ops": ops, "done": False}])
    for src, dst in ops[:3]:
        app.move(src, dst)
    app.undo()
    assert tree(root) == original

    # 거부: 기존 파일 덮어쓰기, 폴더 밖 경로
    assert fails(app.apply, str(root), [{"rel": "a.txt", "new": "b.txt"}])
    assert fails(app.apply, str(root), [{"rel": "../history.json", "new": "x"}])
    assert fails(app.apply, str(root), [{"rel": "a.txt", "new": "..\\x"}])
    assert tree(root) == original

    # 중간에 실패하면 전부 원상복구
    real, calls = app.os.rename, []
    def flaky(src, dst):
        calls.append(1)
        if len(calls) == 3:
            raise PermissionError("locked")
        real(src, dst)
    app.os.rename = flaky
    assert fails(app.apply, str(root), [{"rel": "a.txt", "new": "x.txt"}, {"rel": "b.txt", "new": "y.txt"}])
    app.os.rename = real
    assert tree(root) == original and app.load_history() == []

    # 서버: 토큰 없으면 거부, 있으면 동작
    server = app.make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/api/preview"
    def post(headers):
        data = json.dumps({"folder": str(root), "rules": []}).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data, headers)) as res:
                return res.status
        except urllib.error.HTTPError as error:
            return error.code
    assert post({}) == 403
    assert post({"X-Token": server.token, "Host": "evil.example"}) == 403
    assert post({"X-Token": server.token}) == 200
    server.shutdown()
    server.server_close()

print("OK")
