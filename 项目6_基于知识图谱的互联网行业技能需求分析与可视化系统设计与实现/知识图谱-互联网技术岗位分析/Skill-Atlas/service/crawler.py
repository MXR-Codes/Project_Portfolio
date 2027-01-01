"""实习僧校招爬虫（零依赖，仅用 Python 标准库）。

参考自 Skill Atlas 参考项目 backend/crawler/scraper.py 与 backend/etl/skills.py，
用 urllib + re 重写网络层与清洗层，去掉 requests / bs4 / pandas 依赖。

对外接口：
    crawl(target=30, keywords=None, fetch_detail=True, progress=None) -> dict
"""
from __future__ import annotations

import html as _html
import json
import re
import threading
import time
import urllib.parse
import urllib.request
import ssl
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
DICT_PATH = HERE / "skill_dict.json"

# ── 接口常量（与参考项目一致）────────────────────────────────────────────
SEARCH_API = "https://www.shixiseng.com/app/interns/search/v2"
DETAIL_API = (
    "https://resume.shixiseng.com/proxy-prefix/new-intern-api-host"
    "/api/interns/v3.0/interns/info/wxz"
)
MAIN_SITE = "https://www.shixiseng.com"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": MAIN_SITE + "/interns?type=school",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

# 校招扇出关键词（覆盖参考项目六大技术方向 + 产品/运营）
DEFAULT_KEYWORDS = [
    "Java", "Python", "前端", "后端", "测试", "运维",
    "算法", "数据分析", "产品经理", "运营", "Golang", "C++",
]

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE

# 全局限速：请求之间至少间隔 0.12s，降低触发风控概率
_slot_lock = threading.Lock()
_next_slot = 0.0
_min_delay = 0.12


def _wait_slot() -> None:
    global _next_slot
    with _slot_lock:
        now = time.monotonic()
        slot = now if now >= _next_slot else _next_slot
        _next_slot = slot + _min_delay
        wait = slot - now
    if wait > 0:
        time.sleep(wait)


def _get_json(url: str, params: dict[str, Any], timeout: int = 12) -> dict[str, Any]:
    """urllib 版 get_json：带限速 / 重试 / JSON 校验，失败抛 RuntimeError。"""
    full = url + "?" + urllib.parse.urlencode(params)
    last: Exception | None = None
    for attempt in range(3):
        _wait_slot()
        try:
            req = urllib.request.Request(full, headers=HEADERS)
            raw = urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX).read()
            text = raw.decode("utf-8", "replace").lstrip()
            if not text.startswith("{"):
                raise ValueError("响应不是 JSON（可能触发风控/验证码）")
            payload = json.loads(text)
            if "msg" not in payload:
                raise ValueError("响应缺少 msg 字段")
            if payload.get("code") not in (None, 100):
                raise ValueError("接口错误 code=%s" % payload.get("code"))
            return payload
        except Exception as exc:  # noqa: BLE001 - 网络层需要兜底所有异常
            last = exc
            if attempt < 2:
                time.sleep(0.6 * (attempt + 1))
    raise RuntimeError("请求失败 %s: %s" % (url.split("/")[-1], last))


# ── 词典与归一规则 ──────────────────────────────────────────────────────
def _load_dict() -> dict:
    with open(DICT_PATH, encoding="utf-8") as f:
        return json.load(f)


_DICT = _load_dict()
_SKILLS = _DICT["skills"]
_POS_RULES = _DICT["position_rules"]
_IND_MAP = _DICT["industry_map"]

# 预编译技能别名（长词优先，英文用词边界）
_ALIAS_PATTERNS: list[tuple[re.Pattern, str]] = []
for _sk in _SKILLS:
    for _alias in sorted(_sk["aliases"], key=len, reverse=True):
        a = _alias.strip()
        if not a:
            continue
        if re.fullmatch(r"[A-Za-z0-9+.#/\- ]+", a):
            pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(a) + r"(?![A-Za-z0-9])", re.I)
        else:
            pat = re.compile(re.escape(a), re.I)
        _ALIAS_PATTERNS.append((pat, _sk["name"]))
# 名称本身也要能命中
for _sk in _SKILLS:
    name = _sk["name"]
    if re.fullmatch(r"[A-Za-z0-9+.#/\- ]+", name):
        pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9])", re.I)
    else:
        pat = re.compile(re.escape(name), re.I)
    _ALIAS_PATTERNS.append((pat, name))

_INTERN_RE = re.compile(r"实习|实习生|intern", re.I)


def extract_skills(text: str, tags: list[str] | None = None) -> list[str]:
    """技能抽取：优先用列表自带 skill 标签，再用词典别名从文本补充。"""
    out: list[str] = []
    seen: set[str] = set()

    def add(name: str) -> None:
        n = name.strip()
        if n and n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)

    for t in tags or []:
        add(str(t))
    for pat, name in _ALIAS_PATTERNS:
        if pat.search(text or ""):
            add(name)
    return out


def classify_position(title: str, extra: str = "") -> str:
    """岗位归一：命中 position_rules 返回 pos 键，否则按标题关键词兜底。"""
    text = (title + " " + extra).lower()
    for rule in _POS_RULES:
        for p in rule["patterns"]:
            if p.lower() in text:
                return rule["pos"]
    # 标题兜底
    if "前端" in title or "h5" in text or "vue" in text or "react" in text:
        return "fe"
    if any(x in text for x in ("后端", "java", "golang", "spring", "php")):
        return "be"
    if "测试" in title:
        return "qa"
    if any(x in text for x in ("运维", "sre", "devops")):
        return "ops"
    if any(x in text for x in ("算法", "机器学习", "nlp")):
        return "alg"
    if any(x in text for x in ("数据", "数仓", "etl")):
        return "dt"
    if any(x in text for x in ("产品", "pm")):
        return "pm"
    if any(x in text for x in ("运营",)):
        return "op"
    if any(x in text for x in ("开发", "研发", "程序员", "软件", "嵌入式")):
        return "be"
    return "other"


def classify_industry(domain: str) -> str:
    d = domain or ""
    for name, keys in _IND_MAP.items():
        for k in keys:
            if k.lower() in d.lower():
                return name
    return d.strip() or "其他"


_TAG_RE = re.compile(r"<[^>]+>")


def clean_html(value: Any) -> str:
    if not value:
        return ""
    if isinstance(value, list):
        return "\n".join(clean_html(v) for v in value)
    text = _TAG_RE.sub(" ", str(value))
    text = _html.unescape(text)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()


def parse_publish(raw: str, fallback: date | None = None) -> str:
    """把实习僧的时间字段解析成 YYYY-MM-DD；相对时间按采集日回推。"""
    s = (raw or "").strip()
    if not s:
        return (fallback or date.today()).isoformat()
    m = re.search(r"(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            pass
    m = re.search(r"(\d+)\s*天前", s)
    if m:
        d = (fallback or date.today()) - timedelta(days=int(m.group(1)))
        return d.isoformat()
    if "今天" in s:
        return (fallback or date.today()).isoformat()
    if "昨天" in s:
        return ((fallback or date.today()) - timedelta(days=1)).isoformat()
    return (fallback or date.today()).isoformat()


def salary_text(item: dict, detail: dict | None = None) -> str:
    d = detail or {}
    lo = item.get("minsal") or d.get("minsalary") or d.get("minsal") or 0
    hi = item.get("maxsal") or d.get("maxsalary") or d.get("maxsal") or 0
    try:
        lo, hi = int(lo), int(hi)
    except (TypeError, ValueError):
        lo = hi = 0
    month = item.get("month_num") or d.get("month_num")
    if lo <= 0 and hi <= 0:
        return "面议"
    if lo == hi:
        return "%d/月" % lo
    return "%d-%d/月" % (lo, hi) if lo and hi else ("%d/月起" % max(lo, hi))


def normalize(item: dict, detail: dict | None, idx: int, collected: str) -> dict | None:
    """列表项 + 详情 → 统一岗位结构（字段对齐 data.xlsx / data_final.xlsx）。"""
    title = str(item.get("name") or "").strip()
    if not title:
        return None
    if _INTERN_RE.search(title):  # 排除实习岗，只保留校招/全职
        return None

    d = detail or {}
    skills = [str(s).strip() for s in (item.get("skill") or []) if str(s).strip()]
    desc = clean_html(d.get("info"))
    req = clean_html(d.get("job_requirements"))
    tag_line = "、".join(skills)
    extra = " ".join([tag_line, str(item.get("industry") or ""), desc[:600], req[:600]])
    skill_list = extract_skills(title + " " + extra, skills)
    pos = classify_position(title, extra)
    if pos == "other":
        return None  # 只保留可归类的技术/产品/运营岗

    if d.get("iname"):
        title = str(d["iname"]).strip()
    city = str(d.get("city") or item.get("city") or "").strip()
    degree = str(d.get("degree") or item.get("degree") or "").strip()
    industry = str(d.get("industry") or item.get("industry") or "").strip()
    hope = d.get("hope_you") or item.get("hope_you") or []
    if isinstance(hope, list):
        hope = "、".join(str(h).strip() for h in hope if str(h).strip())
    else:
        hope = str(hope)
    uuid = str(item.get("uuid") or "").strip()
    pub = parse_publish(str(d.get("refresh") or item.get("refresh") or item.get("day") or ""))
    quarter = "%dQ%d" % (int(pub[:4]), (int(pub[5:7]) - 1) // 3 + 1)

    return {
        "id": idx,
        "title": title,
        "company": str(item.get("cname") or d.get("cname") or "").strip(),
        "city": city,
        "salary": salary_text(item, detail),
        "degree": degree,
        "industry": industry,
        "industry_key": classify_industry(industry),
        "position_key": pos,
        "skills": skill_list,
        "tags": tag_line,
        "description": desc[:2000],
        "requirements": req[:2000],
        "hope_you": hope,
        "publish_date": pub,
        "quarter": quarter,
        "url": MAIN_SITE + "/intern/" + uuid if uuid else "",
        "uuid": uuid,
        "crawler": "crawl_shixiseng_live",
        "collected_at": collected,
    }


def fetch_list(keyword: str, page: int = 1) -> tuple[list[dict], int]:
    msg = _get_json(SEARCH_API, {
        "page": page, "keyword": keyword, "city": "全国", "intern_type": "xz",
    })["msg"]
    if not isinstance(msg, dict) or not isinstance(msg.get("data"), list):
        return [], 0
    return msg["data"], int(msg.get("total") or 0)


def fetch_detail_api(uuid: str) -> dict | None:
    if not uuid:
        return None
    try:
        msg = _get_json(DETAIL_API, {"uuid": uuid}, timeout=10).get("msg")
        return msg if isinstance(msg, dict) else None
    except Exception:  # noqa: BLE001 - 详情失败时用列表信息兜底
        return None


def crawl(
    target: int = 30,
    keywords: list[str] | None = None,
    fetch_detail: bool = True,
    progress: Callable[[dict], None] | None = None,
) -> dict[str, Any]:
    """主流程：关键词扇出 → uuid 去重 → 详情增强 → 归一清洗 → 返回岗位 + 统计。"""
    started = datetime.now()
    collected = started.isoformat(timespec="seconds")
    kws = keywords or DEFAULT_KEYWORDS
    cap = max(1, int(target or 30))
    seen_uuid: set[str] = set()
    jobs: list[dict] = []
    stats = {
        "requested": cap, "keywords": len(kws), "list_fetched": 0,
        "unique": 0, "detail_ok": 0, "kept": 0, "filtered": 0,
        "errors": 0, "keyword_breakdown": {},
    }

    def emit(stage: str, msg: str, **extra: Any) -> None:
        if progress:
            payload = {"stage": stage, "message": msg, "kept": len(jobs), "target": cap}
            payload.update(extra)
            try:
                progress(payload)
            except Exception:  # noqa: BLE001
                pass

    emit("start", "开始爬取实习僧校招：目标 %d 条，%d 个岗位关键词扇出。" % (cap, len(kws)))

    for ki, kw in enumerate(kws):
        if len(jobs) >= cap:
            break
        kept_before = len(jobs)
        try:
            items, total = fetch_list(kw, 1)
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            emit("error", "关键词「%s」列表失败：%s" % (kw, str(exc)[:60]))
            continue
        stats["list_fetched"] += len(items)
        emit("list", "关键词「%s」列表返回 %d 条（该词共 %d 条）。" % (kw, len(items), total),
             keyword=kw, page_total=total)

        for item in items:
            if len(jobs) >= cap:
                break
            uuid = str(item.get("uuid") or "").strip()
            if not uuid or uuid in seen_uuid:
                continue
            seen_uuid.add(uuid)
            stats["unique"] += 1

            detail = None
            if fetch_detail:
                detail = fetch_detail_api(uuid)
                if detail:
                    stats["detail_ok"] += 1
            job = normalize(item, detail, len(jobs) + 1, collected)
            if job:
                jobs.append(job)
            else:
                stats["filtered"] += 1

        stats["keyword_breakdown"][kw] = len(jobs) - kept_before
        emit("keyword", "关键词「%s」完成：新增 %d 条，累计 %d/%d。" % (
            kw, len(jobs) - kept_before, len(jobs), cap))

    # 按Uuid再做一次最终去重（保险）
    uniq: dict[str, dict] = {}
    for j in jobs:
        if j["uuid"]:
            uniq.setdefault(j["uuid"], j)
        else:
            uniq["_noid_%d" % len(uniq)] = j
    jobs = list(uniq.values())
    for i, j in enumerate(jobs, 1):
        j["id"] = i

    stats["kept"] = len(jobs)
    finished = datetime.now()
    msg = (
        "实习僧互联网IT校招完成：关键词 %d 个，列表 %d 条，uuid 去重 %d，"
        "详情成功 %d，清洗后 %d 条（过滤 %d，异常 %d）。含产品/运营/技术岗，已排除实习岗。"
    ) % (len(kws), stats["list_fetched"], stats["unique"], stats["detail_ok"],
         len(jobs), stats["filtered"], stats["errors"])
    emit("done", msg)

    return {
        "ok": bool(jobs),
        "source": "shixiseng_live",
        "jobs": jobs,
        "stats": stats,
        "message": msg,
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": finished.isoformat(timespec="seconds"),
        "keywords": kws,
        "target": cap,
        "fetch_detail": fetch_detail,
    }


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="实习僧校招爬虫（零依赖）")
    ap.add_argument("--target", type=int, default=30, help="抓取目标条数")
    ap.add_argument("--no-detail", action="store_true", help="不抓详情，仅用列表字段")
    ap.add_argument("--out", default="", help="结果输出 JSON 路径")
    args = ap.parse_args()

    def cli_progress(p: dict) -> None:
        print("[%s] %s" % (p["stage"], p["message"]))

    res = crawl(target=args.target, fetch_detail=not args.no_detail, progress=cli_progress)
    out = args.out or str(HERE / "data" / "crawl_latest.json")
    Path(out).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n完成：%d 条 → %s" % (res["stats"]["kept"], out))
