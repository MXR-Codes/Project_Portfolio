# Skill Atlas 本地服务

真实抓取实习僧**互联网IT 校招**岗位（独立批次，与 2862 条历史数据隔离），并为趋势曲线 AI 分析提供大模型调用代理。

## 特性

- **零依赖**：仅用 Python 标准库（urllib / re / json / sqlite 无 / http.server），无需 pip install。
- **真实数据**：调用实习僧校招列表接口 + 详情接口，关键词扇出、UUID 去重、详情增强。
- **清洗归一**：复用参考项目的技能词典（`skill_dict.json`）做技能抽取、岗位/行业映射；过滤实习岗、不可归类岗。
- **独立批次**：每次爬取写入 `service/data/batches/`，不改动 `data/seed.js` 的历史口径。
- **进度可视**：前端弹窗轮询进度、滚动日志、完成后展示该批次岗位表格。

## 启动

双击 `启动爬取服务.bat`，或命令行：

```bash
python service/server.py          # 默认 8765 端口
python service/server.py 9000     # 指定端口
```

然后浏览器打开 **http://127.0.0.1:8765/**（注意：必须通过服务访问，直接双击 `prototype.html` 的 file:// 模式无法调用接口，会显示离线提示）。

在「数据来源」栏点击 **爬取实习僧校招** → 设置目标条数 → **开始爬取**。

## 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/health` | 健康检查 |
| POST | `/api/crawl` | 提交爬取：`{"target":30,"keywords":["Java"],"fetch_detail":true}` |
| GET | `/api/crawl/status` | 进度轮询（stage/message/kept/progress） |
| GET | `/api/batches` | 批次列表 |
| GET | `/api/batch/latest` | 最新批次完整结果 |
| GET | `/api/batch/<id>` | 指定批次 |
| POST | `/api/batch/delete` | 删除批次 `{"id":...}` |
| GET | `/api/ai/status` | 大模型配置状态（Key 仅回传前 3 位，不泄露明文） |
| POST | `/api/ai/analyze` | 趋势 AI 分析：发送聚合数字，返回 `{"ok":true,"answer":{summary,points}}`；未配置时返回 `not_configured` |

## 趋势 AI 分析（可选，需自有 API Key）

默认使用**本地规则分析**（离线可用）。要启用真实大模型：

1. 复制配置模板并填写（Key 绝不会写进源码或回传前端）：

```bash
cp service/.env.local.example service/.env.local
```

2. 编辑 `service/.env.local`，填入与 Key 归属平台一致的 OpenAI 兼容端点：

```ini
LLM_BASE_URL=https://api.deepseek.com/v1   # 不要带 /chat/completions
LLM_API_KEY=你的Key
LLM_MODEL=deepseek-chat
```

3. 重启服务。用 `GET /api/ai/status` 确认 `configured:true`，再打开趋势曲线 → AI 分析。

**安全边界**：只把聚合后的统计数字发给模型，**不发送 JD 原文**；`.env.local` 已被 `.gitignore` 排除；未配置或调用失败时前端自动降级到规则分析，不会卡住或报错。

**当前配置（已实测）**：硅基流动中国区 —— `LLM_BASE_URL=https://api.siliconflow.cn/v1`、`LLM_MODEL=deepseek-ai/DeepSeek-V3`。注意区域隔离：中国区 Key 用全球区端点（`api.siliconflow.com`）会返回 `401 Token is invalid`，两边账号不通用。

## 命令行直接爬取（不启服务）

```bash
python service/crawler.py --target 30 --out service/data/my_batch.json
python service/crawler.py --target 50 --no-detail   # 不抓详情，更快
```

## 口径与边界

- 数据源：实习僧校招 `intern_type=xz`，列表接口 `https://www.shixiseng.com/app/interns/search/v2`，详情接口见 `crawler.py`。
- 当前在线岗以近年为主，可能夹带往年未下架岗位；发布时间来自接口 `refresh/day` 字段，缺失时回退采集日。
- 技能为词典/标签匹配，非大模型抽取；岗位归 `position_rules`，行业归 `industry_map`。
- 爬取结果**独立存储**，不并入趋势/图谱的历史统计，避免改变既有 7 职能族 × 9 领域口径。
- 站点有风控；内置 0.12s 限速 + 重试 + 详情失败兜底，仍可能受网络环境影响。

## 文件

- `crawler.py` — 零依赖爬虫核心（列表/详情/清洗/归一）
- `server.py` — 本地 HTTP 服务与 API
- `llm.py` — 大模型调用层（配置读取 / 提示词 / JSON 解析 / 降级信号）
- `.env.local.example` — LLM 配置模板（复制为 `.env.local` 使用，后者不入库）
- `skill_dict.json` — 技能/岗位/行业词典（复制自参考项目）
- `data/batches/` — 爬取批次落盘（index.json + 各批次 JSON）
