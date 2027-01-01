"""Skill Atlas 本地服务（零依赖，仅标准库）。

启动：
    python service/server.py            # 默认 http://127.0.0.1:8765
    python service/server.py 9000       # 指定端口

接口：
    GET  /                         静态页面（prototype.html）
    GET  /data/seed.js             静态数据
    GET  /service/...              静态资源（技能词典等）
    GET  /api/health               健康检查 + 环境信息
    GET  /api/ai/status            LLM 配置状态（不含 Key 明文）
    POST /api/ai/analyze           趋势 AI 分析（需配置 LLM_BASE_URL/LLM_API_KEY）
    POST /api/crawl                触发爬取（参数 target/keywords/fetch_detail）
    GET  /api/crawl/status         当前爬取任务进度
    GET  /api/batches              独立批次列表
    GET  /api/batch/<id>           某批次完整结果
    GET  /api/batch/latest         最新批次完整结果

爬取结果作为「独立批次」写入 service/data/batches/ 下的 JSON 文件，
与现有 2862 条历史数据（data/seed.js）完全隔离。
"""
from __future__ import annotations

import json
import re
import sys
import threading
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from crawler import crawl
import llm as llm_mod

ROOT = Path(__file__).resolve().parents[1]
SERVICE = Path(__file__).resolve().parent
BATCH_DIR = SERVICE / "data" / "batches"
BATCH_DIR.mkdir(parents=True, exist_ok=True)
INDEX_FILE = BATCH_DIR / "index.json"
MERGED_FILE = ROOT / "data" / "merged.js"  # 归入历史数据的实时爬取岗位集合

# 内存中的爬取任务状态（单实例足够）
TASK: dict = {
    "running": False, "id": "", "stage": "idle", "message": "",
    "kept": 0, "target": 0, "progress": [], "result": None,
    "started_at": "", "finished_at": "", "error": "",
}
TASK_LOCK = threading.Lock()
MERGE_LOCK = threading.Lock()


# ── 批次存储 ────────────────────────────────────────────────────────────
def _load_index() -> list[dict]:
    if INDEX_FILE.exists():
        try:
            return json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []


def _save_index(items: list[dict]) -> None:
    INDEX_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def _save_batch(result: dict) -> dict:
    """把一次爬取结果落盘为独立批次，返回批次摘要。"""
    bid = "batch_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    jobs = result.get("jobs", [])
    summary = {
        "id": bid,
        "source": result.get("source", "shixiseng_live"),
        "started_at": result.get("started_at", ""),
        "finished_at": result.get("finished_at", ""),
        "target": result.get("target", 0),
        "total": len(jobs),
        "stats": result.get("stats", {}),
        "message": result.get("message", ""),
        "keywords": result.get("keywords", []),
        "quarters": sorted({j["quarter"] for j in jobs}),
        "top_positions": _top_counts(jobs, "position_key", 5),
        "top_skills": _top_skills(jobs, 8),
        "file": bid + ".json",
    }
    (BATCH_DIR / (bid + ".json")).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    idx = _load_index()
    idx.insert(0, summary)
    _save_index(idx[:50])
    return summary


def _top_counts(jobs: list[dict], key: str, n: int) -> list[list]:
    from collections import Counter
    return [[str(k), int(v)] for k, v in Counter(j.get(key, "") for j in jobs).most_common(n)]


def _top_skills(jobs: list[dict], n: int) -> list[list]:
    from collections import Counter
    c: Counter = Counter()
    for j in jobs:
        for s in j.get("skills", []):
            c[s] += 1
    return [[str(k), int(v)] for k, v in c.most_common(n)]


def _load_batch(bid: str) -> dict | None:
    path = BATCH_DIR / (bid + ".json")
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


# ── 归入历史数据（merged.js）────────────────────────────────────────────
def _load_merged() -> list[dict]:
    """从 data/merged.js 解析 window.__ATLAS_MERGED 数组（平衡括号扫描，兼容字符串）。"""
    if not MERGED_FILE.exists():
        return []
    text = MERGED_FILE.read_text(encoding="utf-8")
    start = text.find("[")
    if start < 0:
        return []
    depth = 0
    in_str = ""
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == in_str:
                in_str = ""
            continue
        if ch in ('"', "'"):
            in_str = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
            if depth == 0:
                try:
                    arr = json.loads(text[start:i + 1])
                    return arr if isinstance(arr, list) else []
                except Exception:
                    return []
    return []


def _save_merged(rows: list[dict]) -> None:
    MERGED_FILE.write_text(
        "window.__ATLAS_MERGED = " + json.dumps(rows, ensure_ascii=False, indent=2) + ";\n",
        encoding="utf-8",
    )


# ── 爬取任务 ────────────────────────────────────────────────────────────
def _run_crawl(target: int, keywords: list[str] | None, fetch_detail: bool) -> None:
    def on_progress(p: dict) -> None:
        with TASK_LOCK:
            TASK["stage"] = p.get("stage", "")
            TASK["message"] = p.get("message", "")
            TASK["kept"] = p.get("kept", 0)
            TASK["target"] = p.get("target", 0)
            TASK["progress"].append({
                "stage": p.get("stage"), "message": p.get("message"),
                "at": datetime.now().strftime("%H:%M:%S"),
            })
            if len(TASK["progress"]) > 200:
                TASK["progress"] = TASK["progress"][-200:]

    try:
        with TASK_LOCK:
            TASK["stage"] = "start"
            TASK["message"] = "正在初始化爬虫…"
        result = crawl(target=target, keywords=keywords,
                       fetch_detail=fetch_detail, progress=on_progress)
        summary = _save_batch(result)
        with TASK_LOCK:
            TASK["result"] = summary
            TASK["stage"] = "done"
            TASK["message"] = result.get("message", "完成")
            TASK["kept"] = summary["total"]
            TASK["finished_at"] = summary["finished_at"]
    except Exception as exc:  # noqa: BLE001
        with TASK_LOCK:
            TASK["stage"] = "error"
            TASK["error"] = str(exc)
            TASK["message"] = "爬取失败：" + str(exc)[:120]
            TASK["finished_at"] = datetime.now().isoformat(timespec="seconds")
    finally:
        with TASK_LOCK:
            TASK["running"] = False


# ── HTTP 服务 ───────────────────────────────────────────────────────────
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        # 精简日志
        if "/api/" in self.path:
            print("  [http] " + (fmt % args))

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj: dict, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/api/health":
            return self._json({
                "ok": True, "service": "skill-atlas-local",
                "time": datetime.now().isoformat(timespec="seconds"),
                "crawler": "shixiseng_live (stdlib)",
                "running": TASK["running"],
                "ai": llm_mod.config_status(),
            })
        if path == "/api/ai/status":
            return self._json({"ok": True, **llm_mod.config_status()})
        if path == "/api/crawl/status":
            with TASK_LOCK:
                snap = {k: TASK[k] for k in (
                    "running", "id", "stage", "message", "kept", "target",
                    "progress", "result", "started_at", "finished_at", "error")}
            return self._json(snap)
        if path == "/api/batches":
            return self._json({"ok": True, "batches": _load_index()})
        if path.startswith("/api/batch/"):
            bid = path[len("/api/batch/"):].strip("/")
            if bid == "latest":
                idx = _load_index()
                bid = idx[0]["id"] if idx else ""
            data = _load_batch(bid) if bid else None
            if data is None:
                return self._json({"ok": False, "error": "批次不存在"}, 404)
            return self._json({"ok": True, "batch": bid, "data": data})
        if path == "/api/history/merged":
            merged = _load_merged()
            return self._json({"ok": True, "total": len(merged), "rows": merged})

        # 静态文件
        rel = path.lstrip("/") or "prototype.html"
        if rel.startswith("service/"):
            target = ROOT / rel
        elif rel.startswith("data/"):
            target = ROOT / rel
        else:
            target = ROOT / rel
        try:
            target = target.resolve()
            if ROOT not in target.parents and target != ROOT:
                return self._json({"ok": False, "error": "forbidden"}, 403)
            if not target.is_file():
                return self._json({"ok": False, "error": "not found"}, 404)
            body = target.read_bytes()
            if target.suffix.lower() in (".html", ".js", ".json", ".css"):
                ctype = "text/html; charset=utf-8" if target.suffix.lower() == ".html" else (
                    "application/json; charset=utf-8" if target.suffix.lower() == ".json"
                    else "text/javascript; charset=utf-8")
            else:
                ctype = "application/octet-stream"
            return self._send(200, body, ctype)
        except Exception as exc:  # noqa: BLE001
            return self._json({"ok": False, "error": str(exc)}, 500)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            body = {}

        if path == "/api/ai/analyze":
            result = llm_mod.analyze(body)
            return self._json({"ok": True, **result})
        if path == "/api/crawl":
            with TASK_LOCK:
                if TASK["running"]:
                    return self._json({"ok": False, "error": "已有爬取任务在运行"}, 409)
                target = int(body.get("target") or 30)
                target = max(1, min(target, 500))
                keywords = body.get("keywords") or None
                if isinstance(keywords, str):
                    keywords = [k.strip() for k in re.split(r"[,，、\s]+", keywords) if k.strip()]
                fetch_detail = body.get("fetch_detail", True) is not False
                TASK.update({
                    "running": True, "id": uuid.uuid4().hex[:8],
                    "stage": "queued", "message": "任务已提交，等待启动…",
                    "kept": 0, "target": target, "progress": [], "result": None,
                    "started_at": datetime.now().isoformat(timespec="seconds"),
                    "finished_at": "", "error": "",
                })
            th = threading.Thread(target=_run_crawl, args=(target, keywords, fetch_detail),
                                  daemon=True)
            th.start()
            return self._json({"ok": True, "task_id": TASK["id"],
                               "message": "爬取任务已启动"})
        if path == "/api/batch/delete":
            bid = body.get("id", "")
            idx = _load_index()
            new = [b for b in idx if b.get("id") != bid]
            if len(new) == len(idx):
                return self._json({"ok": False, "error": "批次不存在"}, 404)
            _save_index(new)
            f = BATCH_DIR / (bid + ".json")
            if f.exists():
                f.unlink()
            return self._json({"ok": True})
        if path == "/api/history/merge":
            rows = body.get("rows")
            if not isinstance(rows, list):
                return self._json({"ok": False, "error": "缺少 rows"}, 400)
            with MERGE_LOCK:
                existing = _load_merged()
                seen = {r.get("source_uid") for r in existing if r.get("source_uid")}
                added, skipped = 0, 0
                for r in rows:
                    if not isinstance(r, dict):
                        skipped += 1
                        continue
                    uid = r.get("source_uid")
                    if not uid or uid in seen or r.get("position_key") == "unclassified" \
                            or r.get("industry_key") == "unclassified":
                        skipped += 1
                        continue
                    seen.add(uid)
                    existing.append(r)
                    added += 1
                if added:
                    _save_merged(existing)
            return self._json({"ok": True, "added": added, "skipped": skipped,
                               "total": len(existing)})
        return self._json({"ok": False, "error": "unknown endpoint"}, 404)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print("=" * 56)
    print(" Skill Atlas 本地服务已启动")
    print(" 打开: http://127.0.0.1:%d/" % port)
    print(" 爬取: POST /api/crawl  {target, keywords, fetch_detail}")
    print(" 批次: GET  /api/batches")
    print(" 停止: Ctrl+C")
    print("=" * 56)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
        srv.shutdown()


if __name__ == "__main__":
    main()
