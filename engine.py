"""이름 바꾸기 엔진: 규칙 적용, 충돌 검사, 실행, 되돌리기, 작업 기록. 화면은 app.py."""
import json
import os
import re
import stat
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path

HISTORY = Path.home() / ".nametag_history.json"
LIMIT = 50000  # shortcut: 미리보기를 화면 스레드에서 만듦. 느려지면 백그라운드 스레드로
IMAGE = set("jpg jpeg png gif bmp webp heic heif tif tiff avif raw cr2 cr3 nef arw dng".split())
VIDEO = set("mp4 mov avi mkv wmv webm m4v flv mpg mpeg mts m2ts 3gp".split())
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"{p}{n}" for p in ("COM", "LPT") for n in "123456789¹²³")}


# ---------- 규칙 ----------

def to_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def category(name):
    ext = os.path.splitext(name)[1][1:].lower()
    return "video" if ext in VIDEO else "image" if ext in IMAGE else "other"


def place(stem, piece, pos, sep):
    if pos == "replace":
        return piece
    return f"{piece}{sep}{stem}" if pos == "prefix" else f"{stem}{sep}{piece}"


def apply_rule(rule, stem, ext, index, mtime, size=1, video=False):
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
        start, step = to_int(rule.get("start"), 1), to_int(rule.get("step"), 1)
        if video:  # A, B … Z. 26개를 넘으면 AA, AB … (자릿수를 맞춰야 이름순이 유지됨)
            width = 1
            while 26 ** width < size:
                width += 1
            digits = "".join(chr(65 + index // 26 ** k % 26) for k in reversed(range(width)))
        else:
            last = start + (size - 1) * step
            pad = min(max(to_int(rule.get("pad"), 2), 1), 12)
            digits = str(start + index * step).zfill(max(pad, len(str(abs(start))), len(str(abs(last)))))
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


def new_name(item, rules):
    stem, ext = (item["name"], "") if item["is_dir"] else os.path.splitext(item["name"])
    for rule in rules:
        if rule.get("on", True):
            split = bool(rule.get("split"))
            index, size = item["pos"][bool(rule.get("perfolder")), split]
            video = split and not item["is_dir"] and category(item["name"]) == "video"
            stem, ext = apply_rule(rule, stem, ext, index, item["mtime"], size, video)
    return stem + ext


def count_positions(items):
    """번호 규칙용: (폴더별?, 사진·동영상 따로?) 조합마다 몇 번째인지와 그 묶음의 크기."""
    for item in items:
        item["pos"] = {}
    for perfolder in (False, True):
        for split in (False, True):
            groups = {}
            for item in items:
                key = (os.path.dirname(item["rel"]) if perfolder else "",
                       category(item["name"]) if split and not item["is_dir"] else "")
                groups.setdefault(key, []).append(item)
            for group in groups.values():
                for i, item in enumerate(group):
                    item["pos"][perfolder, split] = (i, len(group))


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
    items, stack, occupied = [], [root], set()
    while stack:
        folder = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except PermissionError:
            if folder == root:
                raise
            continue
        if not opts.get("hidden"):
            entries = [e for e in entries if not is_hidden(e)]
        for entry in entries:
            is_dir = entry.is_dir(follow_symlinks=False)
            if is_dir and (opts.get("recursive") or opts.get("leaf")):
                stack.append(entry.path)
            if (kind in ("files", "media") and is_dir) or (kind == "folders" and not is_dir):
                continue
            if kind == "media" and category(entry.name) == "other":
                continue
            rel = Path(entry.path).relative_to(root).as_posix()
            occupied.add(os.path.dirname(rel))  # 검색·확장자 필터와 상관없이 '내용이 있는 폴더'
            if query and query not in unicodedata.normalize("NFC", entry.name).casefold():
                continue
            if exts and (is_dir or os.path.splitext(entry.name)[1].lstrip(".").casefold() not in exts):
                continue
            info = entry.stat(follow_symlinks=False)
            items.append({"rel": rel, "name": entry.name, "is_dir": is_dir,
                          "mtime": info.st_mtime, "size": info.st_size})
        if len(items) > LIMIT:
            raise ValueError(f"항목이 {LIMIT}개를 넘어요. 검색어나 확장자로 좁혀 주세요.")
    if opts.get("leaf"):
        # 최하위 = 대상 파일이 있는 폴더 중 그 아래에는 더 없는 곳 (빈 폴더·메모만 든 폴더는 무시)
        parents = {""} if occupied - {""} else set()
        for folder in occupied:
            while "/" in folder:
                folder = folder.rsplit("/", 1)[0]
                parents.add(folder)
        items = [i for i in items if os.path.dirname(i["rel"]) not in parents]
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
    items = scan(root, opts)
    count_positions([i for i in items if i["rel"] not in excluded])
    rows = []
    for item in items:
        row = {"rel": item["rel"], "old": item["name"], "new": item["name"], "is_dir": item["is_dir"],
               "size": item["size"], "mtime": item["mtime"], "status": "off", "message": ""}
        rows.append(row)
        if item["rel"] in excluded:
            continue
        row["new"] = new_name(item, rules)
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
