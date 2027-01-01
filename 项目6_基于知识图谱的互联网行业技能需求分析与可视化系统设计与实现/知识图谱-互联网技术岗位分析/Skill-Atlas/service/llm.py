"""趋势 AI 分析的大模型调用层（零依赖，仅标准库）。

设计原则：
1. Key 只从 service/.env.local 或环境变量读取，绝不硬编码、绝不回传前端。
2. Base URL 由用户配置，本模块不假设任何服务商（OpenAI 兼容 /chat/completions 即可）。
3. 未配置或调用失败时返回结构化降级信号，由前端回退到本地规则分析。
4. 提示词只携带聚合后的统计数字，不发送 JD 原文等敏感文本。
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

SERVICE = Path(__file__).resolve().parent
ENV_FILE = SERVICE / ".env.local"

# 超时（秒）与最大 token，避免演示时长时间卡住
TIMEOUT = 20
MAX_TOKENS = 900

KEYS = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL")


def _read_env_file() -> dict[str, str]:
    """读取 .env.local，格式 KEY=value，支持 # 注释与引号包裹。"""
    out: dict[str, str] = {}
    if not ENV_FILE.exists():
        return out
    try:
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k:
                out[k] = v
    except OSError:
        pass
    return out


def load_config() -> dict[str, str]:
    """环境变量优先，其次 .env.local。"""
    file_cfg = _read_env_file()
    cfg: dict[str, str] = {}
    for k in KEYS:
        cfg[k] = os.environ.get(k) or file_cfg.get(k, "") or ""
    cfg["LLM_MODEL"] = cfg["LLM_MODEL"] or "deepseek-chat"
    return cfg


def config_status() -> dict:
    """对外暴露的配置状态（不含 Key 明文）。"""
    cfg = load_config()
    return {
        "configured": bool(cfg["LLM_BASE_URL"] and cfg["LLM_API_KEY"]),
        "base_url_set": bool(cfg["LLM_BASE_URL"]),
        "api_key_set": bool(cfg["LLM_API_KEY"]),
        "model": cfg["LLM_MODEL"],
        "key_prefix": (cfg["LLM_API_KEY"][:3] + "…") if cfg["LLM_API_KEY"] else "",
    }


def _extract_json(text: str) -> dict | None:
    """从模型回复里稳健提取 JSON（容忍 ```json 包裹与前后废话）。"""
    text = (text or "").strip()
    if not text:
        return None
    candidates = [text]
    if "```" in text:
        parts = text.split("```")
        candidates.extend(p.strip() for p in parts[1::2])
    for cand in candidates:
        c = cand.strip()
        if c.startswith("json"):
            c = c[4:].strip()
        try:
            obj = json.loads(c)
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    return None


def build_prompt(payload: dict) -> tuple[str, str]:
    """把前端传来的结构化统计转成系统/用户提示词。"""
    system = (
        "你是技术趋势分析师，面向互联网岗位技能图谱做数据解读。"
        "只依据给定的聚合数字说话，禁止编造未提供的数值、岗位或结论。"
        "输出严格的 JSON，结构为："
        '{"summary":"120字以内的总体判断","points":[{"title":"小标题","text":"分点解读"}]}。'
        "points 给 3-5 条，每条 60 字以内，聚焦趋势形态、异常波动、结构性变化。"
        "不要输出 Markdown 代码块标记，只输出 JSON 本身。"
    )
    sample = payload.get("series") or []
    lines = []
    for s in sample[:12]:
        nm = str(s.get("name", "?"))[:40]
        vals = s.get("vals") or []
        lines.append(
            "- %s：起点=%s，末期=%s，峰值=%s，变动=%s"
            % (nm, s.get("v0"), s.get("v1"), s.get("peak"), s.get("delta"))
        )
    user = (
        "分析口径：%s\n"
        "筛选范围：%s\n"
        "时间跨度：%s → %s\n"
        "序列数量：%d\n"
        "各序列聚合数据（数值含义按口径）：\n%s\n"
        "请生成 JSON 分析结果。"
        % (
            payload.get("modeName", "提及次数"),
            payload.get("scope", "—"),
            payload.get("first", "—"),
            payload.get("last", "—"),
            len(sample),
            "\n".join(lines) or "（无有效序列）",
        )
    )
    return system, user


def analyze(payload: dict) -> dict:
    """调用大模型。返回 {"ok": bool, "answer"?: dict, "reason"?: str}。"""
    cfg = load_config()
    if not cfg["LLM_BASE_URL"] or not cfg["LLM_API_KEY"]:
        return {"ok": False, "reason": "not_configured"}

    system, user = build_prompt(payload)
    endpoint = cfg["LLM_BASE_URL"].rstrip("/") + "/chat/completions"
    body = {
        "model": cfg["LLM_MODEL"],
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.3,
        "max_tokens": MAX_TOKENS,
        "stream": False,
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + cfg["LLM_API_KEY"],
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        content = data["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        return {"ok": False, "reason": "http_%d" % exc.code, "detail": detail}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "reason": "network", "detail": str(exc)[:200]}
    except (KeyError, IndexError, json.JSONDecodeError, TypeError) as exc:
        return {"ok": False, "reason": "bad_response", "detail": str(exc)[:200]}

    parsed = _extract_json(content)
    if not parsed or not isinstance(parsed.get("points"), list):
        return {"ok": False, "reason": "bad_json", "detail": str(content)[:200]}
    return {"ok": True, "answer": parsed, "model": cfg["LLM_MODEL"]}
