"""이름표: 폴더 안 파일/폴더 이름 일괄 정리 도구. `python app.py`로 실행."""
import ctypes
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import threading
import unicodedata
import urllib.request
import uuid
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
HISTORY = Path.home() / ".nametag_history.json"
LIMIT = 5000  # shortcut: 한 번에 5000개까지, 더 필요하면 목록을 나눠 불러오기
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"{p}{n}" for p in ("COM", "LPT") for n in "123456789¹²³")}
LOCK = threading.Lock()
PORT = 47821  # 고정해야 프리셋·규칙(브라우저 저장소는 주소별)이 다시 켜도 남음
PROFILE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "nametag"


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # Windows에서는 켜 두면 같은 포트에 두 번 뜸


# ---------- 규칙 ----------

def to_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def place(stem, piece, pos, sep):
    if pos == "replace":
        return piece
    return f"{piece}{sep}{stem}" if pos == "prefix" else f"{stem}{sep}{piece}"


def apply_rule(rule, stem, ext, index, mtime):
    kind = rule.get("type")
    if kind == "replace":
        find = rule.get("find", "")
        if not find:
            return stem, ext
        to, regex = rule.get("to", ""), rule.get("regex")
        if regex:
            repl = re.sub(r"\$(\d)", r"\\g<\1>", to)
        else:
            repl = lambda _m: to
        pattern = find if regex else re.escape(find)
        flags = 0 if rule.get("case") else re.IGNORECASE
        if rule.get("ext"):
            return os.path.splitext(re.sub(pattern, repl, stem + ext, flags=flags))
        return re.sub(pattern, repl, stem, flags=flags), ext
    if kind == "add":
        return rule.get("prefix", "") + stem + rule.get("suffix", ""), ext
    if kind == "remove":
        first, last = max(to_int(rule.get("first"), 0), 0), max(to_int(rule.get("last"), 0), 0)
        return stem[first:max(len(stem) - last, first)], ext
    if kind == "case":
        mode = rule.get("mode", "lower")
        if mode == "title":
            return re.sub(r"[A-Za-z]+(?:'[A-Za-z]+)?", lambda m: m[0].capitalize(), stem), ext
        return (stem.upper() if mode == "upper" else stem.lower()), ext
    if kind == "number":
        number = to_int(rule.get("start"), 1) + index * to_int(rule.get("step"), 1)
        digits = str(number).zfill(min(max(to_int(rule.get("pad"), 2), 1), 12))
        return place(stem, digits, rule.get("pos", "suffix"), rule.get("sep", "_")), ext
    if kind == "date":
        text = datetime.fromtimestamp(mtime).strftime(rule.get("format") or "%Y-%m-%d")
        return place(stem, text, rule.get("pos", "prefix"), rule.get("sep", "_")), ext
    if kind == "clean":
        if rule.get("nfc"):
            stem, ext = unicodedata.normalize("NFC", stem), unicodedata.normalize("NFC", ext)
        if rule.get("copies"):
            stem = re.sub(r"(\s*-\s*(복사본|Copy)(\s*\(\d{1,3}\))?|\s*\(\d{1,3}\))+$", "", stem, flags=re.IGNORECASE)
        if rule.get("brackets"):
            stem = re.sub(r"\s*(\[[^\]]*\]|\([^)]*\)|\{[^}]*\}|【[^】]*】)\s*", " ", stem)
        if rule.get("special"):
            stem = re.sub(r"[^\w\s.\-()\[\]]", "", unicodedata.normalize("NFC", stem))
        if rule.get("collapse"):
            stem = re.sub(r"\s+", " ", stem).strip(" _-")
        if rule.get("spaces") in ("_", "-", ""):
            stem = re.sub(r"\s+", rule["spaces"], stem.strip())
        return stem, ext
    if kind == "ext" and ext:
        mode = rule.get("mode", "lower")
        if mode == "set":
            value = rule.get("value", "").strip().lstrip(".")
            return stem, f".{value}" if value else ext
        return stem, (ext.upper() if mode == "upper" else ext.lower())
    return stem, ext


def new_name(item, rules, index):
    stem, ext = (item["name"], "") if item["is_dir"] else os.path.splitext(item["name"])
    number_index = index
    for rule in rules:
        if rule.get("on", True):
            if rule.get("type") == "number" and rule.get("perfolder"):
                number_index = item.get("folder_index", index)
            else:
                number_index = index
            stem, ext = apply_rule(rule, stem, ext, number_index, item["mtime"])
    return stem + ext


def name_error(name):
    if not name or name in (".", ".."):
        return "이름이 비어 있어요"
    bad = sorted({c for c in name if c in '<>:"/\\|?*' or ord(c) < 32})
    if bad:
        return "쓸 수 없는 문자: " + " ".join(c if c.isprintable() else "제어문자" for c in bad)
    if name[-1] in ". ":
        return "끝에 점이나 공백을 둘 수 없어요"
    if name.split(".")[0].rstrip().upper() in RESERVED:
        return "Windows 예약 이름이에요"
    if len(name.encode("utf-16-le")) // 2 > 255:
        return "이름이 255자를 넘어요"
    return ""


# ---------- 목록과 계획 ----------

def natural_key(text):
    return [(0, int(p), "") if p.isdecimal() else (1, 0, p.casefold()) for p in re.split(r"(\d+)", text) if p]


def is_hidden(entry):
    if entry.name.startswith("."):
        return True
    attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    return bool(attrs & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))


def scan(root, opts):
    kind = opts.get("kind", "files")
    query = unicodedata.normalize("NFC", opts.get("query", "")).casefold()
    exts = {e.lstrip(".").casefold() for e in re.split(r"[,\s]+", opts.get("exts", "")) if e}
    items, stack = [], [root]
    while stack:
        folder = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except PermissionError:
            if folder == root:
                raise
            continue
        for entry in entries:
            if not opts.get("hidden") and is_hidden(entry):
                continue
            is_dir = entry.is_dir(follow_symlinks=False)
            if is_dir and opts.get("recursive"):
                stack.append(entry.path)
            if (kind == "files" and is_dir) or (kind == "folders" and not is_dir):
                continue
            if query and query not in unicodedata.normalize("NFC", entry.name).casefold():
                continue
            if exts and (is_dir or os.path.splitext(entry.name)[1].lstrip(".").casefold() not in exts):
                continue
            info = entry.stat(follow_symlinks=False)
            rel = Path(entry.path).relative_to(root).as_posix()
            items.append({"rel": rel, "name": entry.name, "is_dir": is_dir,
                          "mtime": info.st_mtime, "size": info.st_size})
        if len(items) > LIMIT:
            raise ValueError(f"항목이 {LIMIT}개를 넘어요. 검색어나 확장자로 좁혀 주세요.")
    by = opts.get("sort", "name")
    key = {"name": lambda i: natural_key(i["name"]),
           "date": lambda i: (i["mtime"], natural_key(i["name"])),
           "size": lambda i: (i["size"], natural_key(i["name"]))}.get(by, lambda i: natural_key(i["name"]))
    items.sort(key=key, reverse=bool(opts.get("desc")))
    items.sort(key=lambda i: natural_key(os.path.dirname(i["rel"])))  # 폴더별로 묶기 (stable)
    return items


def check_conflicts(root, rows, autofix):
    """바뀌는 행(status == ok)의 새 이름이 서로 또는 남는 항목과 겹치는지 검사."""
    groups = {}
    for row in rows:
        if row["status"] == "ok":
            groups.setdefault(os.path.dirname(row["rel"]), []).append(row)
    for parent, group in groups.items():
        leaving = {os.path.basename(r["rel"]).casefold() for r in group}
        taken = {n.casefold() for n in os.listdir(os.path.join(root, parent))} - leaving
        if autofix:
            for row in group:
                stem, ext = (row["new"], "") if row["is_dir"] else os.path.splitext(row["new"])
                n = 2
                while row["new"].casefold() in taken:
                    row["new"] = f"{stem} ({n}){ext}"
                    n += 1
                taken.add(row["new"].casefold())
                if error := name_error(row["new"]):
                    row.update(status="error", message=error)
        else:
            counts = {}
            for row in group:
                counts[row["new"].casefold()] = counts.get(row["new"].casefold(), 0) + 1
            for row in group:
                if counts[row["new"].casefold()] > 1:
                    row.update(status="error", message="바뀔 이름이 서로 겹쳐요")
                elif row["new"].casefold() in taken:
                    row.update(status="error", message="같은 이름이 이미 있어요")


def plan(root, rules, opts):
    excluded = set(opts.get("excluded", []))
    rows, index, per_folder = [], 0, {}
    for item in scan(root, opts):
        parent = os.path.dirname(item["rel"])
        row = {"rel": item["rel"], "old": item["name"], "new": item["name"], "is_dir": item["is_dir"],
               "size": item["size"], "mtime": item["mtime"], "status": "off", "message": ""}
        rows.append(row)
        if item["rel"] in excluded:
            continue
        item["folder_index"] = per_folder.get(parent, 0)
        per_folder[parent] = item["folder_index"] + 1
        row["new"] = new_name(item, rules, index)
        index += 1
        if row["new"] == row["old"]:
            row["status"] = "same"
        elif error := name_error(row["new"]):
            row.update(status="error", message=error)
        else:
            row["status"] = "ok"
    check_conflicts(root, rows, opts.get("autofix"))
    for row in rows:
        if row["status"] == "ok" and row["new"] == row["old"]:
            row["status"] = "same"
    return rows


# ---------- 실행과 되돌리기 ----------

def load_history():
    try:
        return json.loads(HISTORY.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []


def save_history(batches):
    temp = HISTORY.with_suffix(".tmp")
    temp.write_text(json.dumps(batches[-50:], ensure_ascii=False), encoding="utf-8")
    os.replace(temp, HISTORY)


def move(src, dst):
    if os.path.lexists(dst):
        raise FileExistsError(f"이미 있는 이름이라 멈췄어요: {dst}")
    os.rename(src, dst)


def run_ops(ops, skip_missing=False):
    """순서대로 이름을 바꾸고, 하나라도 실패하면 전부 원래대로."""
    done = []
    try:
        for src, dst in ops:
            if skip_missing and not os.path.lexists(src):
                continue
            move(src, dst)
            done.append((src, dst))
    except OSError as error:
        for src, dst in reversed(done):
            try:
                move(dst, src)
            except OSError as again:
                raise OSError(f"복구하지 못한 항목이 있어요. '되돌리기'를 눌러 주세요. ({again})") from error
        raise OSError(f"바꾸지 못해서 모두 원래대로 돌렸어요. ({error})") from error


def build_ops(root, items):
    """[{rel, new}] 검증 후 (src, dst) 목록. 깊은 곳부터, 임시 이름을 거쳐 맞바꾸기/대소문자 변경 처리."""
    root = Path(root).resolve()
    rows = []
    for item in items:
        rel, name = item["rel"], item["new"]
        path = root / rel
        if Path(rel).is_absolute() or ".." in Path(rel).parts or not path.parent.resolve().is_relative_to(root):
            raise ValueError(f"선택한 폴더 밖의 경로예요: {rel}")
        if not os.path.lexists(path):
            raise ValueError(f"파일이 사라졌어요. 새로고침해 주세요: {rel}")
        if error := name_error(name):
            raise ValueError(f"{rel}: {error}")
        rows.append({"rel": Path(rel).as_posix(), "new": name, "is_dir": path.is_dir(),
                     "status": "ok", "message": ""})
    if len({r["rel"].casefold() for r in rows}) != len(rows):
        raise ValueError("같은 항목이 두 번 들어왔어요")
    check_conflicts(str(root), rows, False)
    if bad := next((r for r in rows if r["status"] == "error"), None):
        raise ValueError(f"{bad['rel']}: {bad['message']}")
    ops = []
    for depth in sorted({r["rel"].count("/") for r in rows}, reverse=True):
        temps = []
        for row in (r for r in rows if r["rel"].count("/") == depth):
            src = root / row["rel"]
            temp = src.parent / f".__rename_{uuid.uuid4().hex}"
            ops.append((str(src), str(temp)))
            temps.append((str(temp), str(src.parent / row["new"])))
        ops += temps
    return ops


def apply(root, items):
    if not items:
        raise ValueError("바꿀 항목이 없어요")
    ops = build_ops(root, items)
    history = load_history()
    batch = {"time": datetime.now().isoformat(timespec="seconds"), "folder": str(root),
             "count": len(items), "ops": ops, "done": False}
    save_history(history + [batch])  # 도중에 꺼져도 되돌릴 수 있게 먼저 기록
    try:
        run_ops(ops)
    except OSError as error:
        if "복구하지 못한" not in str(error):
            save_history(history)
        raise
    batch["done"] = True
    save_history(history + [batch])
    return len(items)


def undo():
    history = load_history()
    if not history:
        raise ValueError("되돌릴 작업이 없어요")
    batch = history[-1]
    run_ops([(dst, src) for src, dst in reversed(batch["ops"])], skip_missing=not batch["done"])
    save_history(history[:-1])
    return batch["count"]


# ---------- 작업 기록 ----------

def describe(batch):
    """화면용 요약. 임시 이름을 건너뛰고 '원래 경로 → 새 이름'으로 되돌려 보여줌."""
    ops = batch.get("ops", [])
    final = {src: dst for src, dst in ops if os.path.basename(src).startswith(".__rename_")}
    changes = [[Path(os.path.relpath(src, batch["folder"])).as_posix(), os.path.basename(final[temp])]
               for src, temp in ops if temp in final]
    return {"id": ops[0][1] if ops else "", "changes": changes,
            **{k: batch[k] for k in ("time", "folder", "count", "done")}}


def delete_history(batch_id=None):
    """기록만 지움(파일은 그대로). batch_id가 없으면 전부."""
    save_history([] if batch_id is None else
                 [b for b in load_history() if describe(b)["id"] != batch_id])


# ---------- 서버 ----------

def pick_folder():
    code = ("import sys,tkinter as tk\nfrom tkinter import filedialog\n"
            "r=tk.Tk();r.withdraw();r.attributes('-topmost',True)\n"
            "sys.stdout.buffer.write(filedialog.askdirectory(parent=r).encode())")
    return subprocess.run([sys.executable, "-c", code], capture_output=True, check=True).stdout.decode()


def handle_api(path, body):
    if path == "/api/pick":
        return {"folder": pick_folder()}
    with LOCK:
        if path == "/api/history":
            return {"batches": [describe(b) for b in reversed(load_history())]}
        if path == "/api/delete":
            if not body.get("all") and not body.get("id"):
                raise ValueError("지울 기록을 골라 주세요")
            delete_history(None if body.get("all") else body["id"])
            return {}
        if path == "/api/undo":
            return {"count": undo()}
        folder = str(body.get("folder", "")).strip().strip('"')
        if not folder or not os.path.isabs(folder) or not os.path.isdir(folder):
            raise ValueError("폴더를 찾을 수 없어요. 전체 경로를 확인해 주세요.")
        if path == "/api/preview":
            return {"rows": plan(folder, body.get("rules", []), body.get("options", {}))}
        if path == "/api/apply":
            return {"count": apply(folder, body.get("items", []))}
    raise ValueError("알 수 없는 요청")


def make_server(port=0):
    token = secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, code, data, kind="application/json"):
            payload = data.encode() if isinstance(data, str) else json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def local_host(self):  # DNS rebinding 차단
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        def do_GET(self):
            if not self.local_host() or self.path != "/":
                return self.send(404, {"error": "not found"})
            html = (HERE / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", token)
            self.send(200, html, "text/html")

        def do_POST(self):
            # 다른 웹페이지는 토큰을 읽을 수 없으므로 이름 변경 요청을 위조할 수 없음
            if not self.local_host() or self.headers.get("X-Token") != token:
                return self.send(403, {"error": "페이지를 새로고침해 주세요."})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                self.send(200, handle_api(self.path, body))
            except re.error as error:
                self.send(400, {"error": f"정규식이 잘못됐어요: {error}"})
            except Exception as error:  # 요청 경계: 모든 오류를 화면에 알려줌
                self.send(400, {"error": str(error)})

    server = Server(("127.0.0.1", port), Handler)
    server.token = token
    return server


def open_window(url):
    """Edge 앱 창(주소창 없는 전용 창)으로 열기. Edge가 없으면 기본 브라우저를 쓰고 None."""
    for base in ("PROGRAMFILES(X86)", "PROGRAMFILES"):
        edge = Path(os.environ.get(base, ""), "Microsoft/Edge/Application/msedge.exe")
        if edge.is_file():
            return subprocess.Popen([str(edge), f"--app={url}", f"--user-data-dir={PROFILE}", "--no-first-run",
                                     "--disable-background-mode", "--window-size=1280,860"])
    webbrowser.open(url)


def is_ours(url):
    try:
        with urllib.request.urlopen(url, timeout=3) as res:
            return "<title>이름표" in res.read().decode()
    except OSError:
        return False


def main():
    url = f"http://127.0.0.1:{PORT}/"
    headless = "--no-browser" in sys.argv
    try:
        server = make_server(PORT)
    except OSError as error:
        if is_ours(url):  # 이미 켜져 있으면 창만 하나 더
            open_window(url)
            return
        message = f"이름표를 켤 수 없어요. 포트 {PORT}를 다른 프로그램이 쓰고 있어요.\n{error}"
        print(message)
        if os.name == "nt":
            ctypes.windll.user32.MessageBoxW(None, message, "이름표", 0x10)
        return
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"이름표 실행 중: {url}\n끝내려면 창을 닫거나 Ctrl+C를 누르세요.", flush=True)
    window = None if headless else open_window(url)
    try:
        if window:
            window.wait()  # 창을 닫으면 프로그램도 끝
        else:
            threading.Event().wait()
    except KeyboardInterrupt:
        pass
    server.shutdown()
    LOCK.acquire()  # 이름을 바꾸는 중이면 끝날 때까지 기다림


if __name__ == "__main__":
    main()
