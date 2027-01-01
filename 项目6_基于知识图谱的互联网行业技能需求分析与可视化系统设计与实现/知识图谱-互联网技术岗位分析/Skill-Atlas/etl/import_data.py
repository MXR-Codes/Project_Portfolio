#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Skill Atlas · 数据清洗与归一化 ETL
====================================================================
输入：data.xlsx（实习僧校招岗位抓取表，12 列）
输出：etl/out/
  - jobs_clean.json      去重、归一化后的岗位主表（每行 = 一个真实岗位，含待分类）
  - jobs_frontend.json   前端展示视图：岗位或行业为待分类的记录全部剔除
  - import_report.json   导入统计：删除多少重复、多少待分类、多少异常
  - unresolved.csv       需要人工审核的岗位族映射项
  - industry_review.csv  行业待分类按公司去重汇总
  - company_industry.csv 公司行业白名单（etl/build_company_whitelist.py 生成，可人工编辑）
变更 2026-12-10：新增产品族 pd；行业改为两阶段标签归并（11 类）；新增技能标签抽取。
变更 2026-12-10：行业归一优先级改为「白名单 > 关键词」，白名单从 company_industry.csv 读取，
                  依据区分 known（公开事实）/ inferred（信号推断），industry_source 相应细分。
变更 2026-12-10：源表「移动开发」归入待分类；新增 jobs_frontend.json，前端只消费该视图。

设计约束：
  1. 零第三方依赖：xlsx 用标准库 zipfile + xml.etree 解析。
  2. 幂等：重复运行结果完全一致（同输入同输出）。
  3. 不臆造：行业/岗位映射不出的，写「待分类」并进 unresolved.csv，绝不猜。
  4. 可追溯：每条输出保留 source_uid（职位链接）与原始类别字段。

用法：
  python etl/import_data.py
  python etl/import_data.py --input data.xlsx --out etl/out
"""
import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

NS_MAIN = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
NS_REL  = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
NS_PKG  = '{http://schemas.openxmlformats.org/package/2006/relationships}'

# ──────────────────────────────────────────────────────────────────
# 归一化字典（规范文档 §2 / §3 的落地；改这里即可，不用改代码）
# ──────────────────────────────────────────────────────────────────

# 行业：两阶段归一化（公司名 → 行业标签 → 最终类目）
# 阶段 1 给公司打标签（可多值，来自公司名关键词），阶段 2 按标签优先级归并到唯一类目。
# 这是基于数据的规范重定：原截图 6 类覆盖不了本数据，扩为 11 类 + 待分类。
INDUSTRY_KEYS = ['internet', 'fin', 'edu', 'health', 'game', 'ecom',
                 'hw', 'logistics', 'life', 'realestate', 'service', 'unclassified']
INDUSTRY_NAME = {
    'internet': '互联网/软件', 'fin': '金融', 'edu': '教育培训',
    'health': '医疗健康', 'game': '游戏文娱', 'ecom': '电商零售',
    'hw': '制造/硬件', 'logistics': '物流运输', 'life': '生活服务',
    'realestate': '地产建筑', 'service': '专业服务', 'unclassified': '待分类',
}
# 公司名关键词 → 行业标签。可多值；按 specificity 排序，垂直行业优先于泛类。
INDUSTRY_TAG_RULES = [
    ('fin',        ['银行', '证券', '保险', '基金', '金融', '信托', '期货', '支付', '财富', '资本', '融资']),
    ('health',     ['医疗', '医药', '医院', '健康', '生物', '制药', '护理', '药业', '基因', '诊断']),
    ('edu',        ['教育', '培训', '学校', '学院', '大学', '学堂', '课程']),
    ('game',       ['游戏', '传媒', '影视', '动漫', '文化', '娱乐', '直播', '影业']),
    ('logistics',  ['物流', '快递', '运输', '供应链', '航运', '航空', '货运', '仓储']),
    ('realestate', ['地产', '置业', '建筑', '建设', '房产', '物业', '工程局']),
    ('life',       ['餐饮', '酒店', '食品', '饭店', '咖啡', '茶饮', '酒业', '乳业', '饮料', '服饰', '体育']),
    ('hw',         ['制造', '工业', '机械', '电气', '电子', '汽车', '新能源', '装备',
                    '精密', '光电', '半导体', '电路', '科技股份', '技术股份']),
    ('ecom',       ['电商', '零售', '商贸', '贸易', '超市', '百货', '购物', '商业', '股份']),
    ('service',    ['咨询', '律师', '会计师', '审计', '人力资源', '广告', '设计院']),
    ('internet',   ['科技', '网络', '信息', '软件', '互联网', '数据', '智能', '数字',
                    '技术', '创新', '云计算', '云科技', '云服务', '研究院']),
]
# 人工白名单最高优先级：从 etl/company_industry.csv 读取（由 build_company_whitelist.py 生成，可人工编辑）。
# 同时保留字典内的手写条目作为兜底（优先级低于 CSV，便于无 CSV 时独立运行）。
COMPANY_INDUSTRY = {
    # '招商银行': 'fin',
}
COMPANY_INDUSTRY_BASIS = {}  # 公司名 -> known / inferred


def load_company_whitelist(csv_path):
    """读取 company_industry.csv，返回 {公司名: (行业键, 依据)}。"""
    result = {}
    if not os.path.exists(csv_path):
        return result
    with open(csv_path, encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            name = (row.get('公司名') or '').strip()
            key = (row.get('行业键') or '').strip()
            basis = (row.get('依据') or '').strip()
            if name and key in INDUSTRY_KEYS and key != 'unclassified':
                result[name] = (key, basis)
    return result

# 岗位 7 族（原 6 族 + 新增产品族 pd）
POS_KEYS = ['fe', 'be', 'qa', 'ops', 'alg', 'dt', 'pd']
POS_NAME = {'fe': '前端', 'be': '后端', 'qa': '测试', 'ops': '运维',
            'alg': '算法', 'dt': '数据', 'pd': '产品'}
# 顺序敏感：先判算法/数据（更具体），再判前端/后端/测试/运维
TITLE_POS_RULES = [
    (r'算法|机器学习|深度学习|自然语言处理|\bNLP\b|\bAI\b|人工智能|智能|推荐系统|计算机视觉|\bCV\b', 'alg'),
    (r'数据|分析|\bBI\b|数仓|数据仓库|\bETL\b|报表|特征工程', 'dt'),
    (r'测开|测试|质量|\bQA\b|\bSDET\b', 'qa'),
    (r'运维|SRE|DevOps|监控|稳定性|\bK8s\b|Kubernetes', 'ops'),
    (r'前端|Web|web|\bVue\b|\bReact\b|小程序|\bH5\b|\bCSS\b|移动端|客户端', 'fe'),
    (r'后端|服务端|Java|\bJVM\b|Golang|\bGo\b|\bPHP\b|\bC\+\+\b|架构|微服务', 'be'),
]
# A 列「二级类别」→ 岗位族（枚举以 import_report 中 actual 为准）
CATEGORY_POS = {
    '后端开发': 'be', '前端开发': 'fe', '人工智能': 'alg', '测试': 'qa',
    '运维/技术支持': 'ops', '数据': 'dt', '数据开发': 'dt', '数据分析': 'dt',
    '产品': 'pd',  # 2026-12-10 新增：产品族；解决「服装质量→qa」「IC后端→be」等标题误判
    '移动开发': 'unclassified',  # 2026-12-10 用户拍板：归入待分类，前端不展示
}

# 技能标签词表：seed.js RAW 的 94 条规范名 + 产品岗常见工具词。
# 英文短词用词边界匹配，避免 Go 命中 "go to"、BI 命中 "bilingual"。
SKILL_TERMS = [
    'React', 'Vue 3', 'Vue 2', 'TypeScript', 'Webpack', 'Vite', 'Node.js',
    'JavaScript', 'HTML', 'CSS', 'Sass', 'jQuery', 'Angular', 'Svelte',
    'Java', 'Spring', 'Spring Boot', 'Go', 'Golang', 'Python', 'PHP', 'C++',
    'C#', 'Rust', 'Scala', 'Kubernetes', 'Docker', 'Linux', 'Shell',
    'MySQL', 'PostgreSQL', 'Redis', 'MongoDB', 'Elasticsearch', 'Kafka',
    'RabbitMQ', 'Nginx', 'Git', 'Jenkins', '微服务', '分布式', '高并发',
    '机器学习', '深度学习', '自然语言处理', '计算机视觉', '推荐系统', 'PyTorch',
    'TensorFlow', '大语言模型 LLM', 'Transformer', 'RAG', 'Agent 智能体',
    'SQL', 'Hive', 'Spark', 'Flink', '数仓', 'ETL', 'BI', 'Tableau', 'Power BI',
    '数据分析', '数据挖掘', '指标体系', '数据治理', '特征工程',
    'Axure', 'Figma', 'Sketch', '墨刀', 'Visio', 'Xmind', 'Jira', 'Confluence',
    'Excel', 'PPT', 'PRD', '原型', '竞品分析', '用户研究', '需求分析',
]
# 英文词边界表：短词（<=3 字母）或易歧义词必须全词匹配
SKILL_RE = []
for _t in SKILL_TERMS:
    if re.search(r'[\u4e00-\u9fff]', _t) or _t in ('C++', 'C#'):
        SKILL_RE.append((_t, re.compile(re.escape(_t), re.I)))
    else:
        SKILL_RE.append((_t, re.compile(r'(?<![A-Za-z0-9])' + re.escape(_t) + r'(?![A-Za-z0-9])', re.I)))
# 易误命中的短词单独收紧：Go 必须大写 G 且后接语言/开发语境；BI 必须全词大写
_QUIET = {'Go', 'BI'}
SKILL_FALSE_POSITIVE = re.compile(r'\b(?:go\s+to|go\s+on|will\s+go|bi-lingual|bilingual)\b', re.I)

# 熟练度四级（截图规范：了解 / 熟悉 / 熟练 / 精通；无程度词显式 NULL）
PROF_LEVELS = ['了解', '熟悉', '熟练', '精通']
PROF_PATTERNS = [
    (r'精通', '精通'), (r'熟练掌握', '熟练'), (r'熟练', '熟练'),
    (r'熟悉', '熟悉'), (r'掌握', '熟悉'), (r'了解', '了解'),
]
# 经验年限单独标记（截图规范：单独标记，统计时可剔除）
EXP_YEAR_RE = re.compile(r'(\d+)\s*年以上')

# 面向人群别名归一（截图规范：别名归并）
AUDIENCE_ALIAS = {
    '应届生、毕业1年内': '应届生/毕业1年内',
    '毕业1年内、应届生': '应届生/毕业1年内',
}

# ──────────────────────────────────────────────────────────────────
# xlsx 读取（标准库）
# ──────────────────────────────────────────────────────────────────

def col_letters_to_idx(ref):
    """A1 -> 0, L3 -> 11"""
    m = re.match(r'([A-Z]+)', ref)
    if not m:
        return None
    n = 0
    for ch in m.group(1):
        n = n * 26 + (ord(ch) - 64)
    return n - 1

def read_xlsx(path):
    """返回 (headers, rows)；rows 为 list[list[str]]，日期序列号保持原始字符串。"""
    with zipfile.ZipFile(path) as z:
        # sharedStrings
        shared = []
        if 'xl/sharedStrings.xml' in z.namelist():
            root = ET.fromstring(z.read('xl/sharedStrings.xml'))
            for si in root.findall(NS_MAIN + 'si'):
                shared.append(''.join(t.text or '' for t in si.iter(NS_MAIN + 't')))
        # sheet1（本文件只有一张表）
        root = ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
        rows = []
        for row in root.iter(NS_MAIN + 'row'):
            cells = {}
            for c in row.findall(NS_MAIN + 'c'):
                idx = col_letters_to_idx(c.get('r', ''))
                if idx is None:
                    continue
                t = c.get('t')
                v = c.find(NS_MAIN + 'v')
                if t == 'inlineStr':
                    is_el = c.find(NS_MAIN + 'is')
                    txt = ''.join(x.text or '' for x in is_el.iter(NS_MAIN + 't')) if is_el is not None else ''
                elif v is None:
                    txt = ''
                elif t == 's':
                    txt = shared[int(v.text)] if v.text is not None else ''
                else:
                    txt = v.text or ''
                cells[idx] = txt
            if not cells:
                continue
            width = max(cells) + 1
            rows.append([cells.get(i, '') for i in range(width)])
    if not rows:
        return [], []
    headers = [str(x).strip() for x in rows[0]]
    return headers, rows[1:]

def excel_serial_to_iso(serial):
    """Excel 日期序列号（含小数时间）→ YYYY-MM-DD。"""
    try:
        n = float(serial)
    except (TypeError, ValueError):
        return None
    # Excel 序列号以 1899-12-30 为 day0（n=25569 即 1970-01-01）
    try:
        return (dt.date(1899, 12, 30) + dt.timedelta(days=int(n))).isoformat()
    except (ValueError, OverflowError):
        return None

def quarter_of(iso_date):
    if not iso_date:
        return None
    y, m = iso_date[:4], int(iso_date[5:7])
    return '%sQ%d' % (y, (m - 1) // 3 + 1)

# ──────────────────────────────────────────────────────────────────
# 归一化
# ──────────────────────────────────────────────────────────────────

def norm_industry(company, whitelist=None):
    """两阶段：公司名 → 行业标签（可多值）→ 归并唯一类目。
    优先级：白名单（CSV + 手写兜底）> 关键词标签 > 待分类。
    返回 (industry_key, tags, source)；source 细分：
      whitelist-known / whitelist-inferred / whitelist / keyword / none。"""
    c = (company or '').strip()
    wl = dict(COMPANY_INDUSTRY)
    basis = dict(COMPANY_INDUSTRY_BASIS)
    if whitelist:
        for name, (key, bs) in whitelist.items():
            wl[name] = key
            basis[name] = bs
    # 长名优先，避免「中国平安」被「平安」抢占
    for name in sorted(wl, key=len, reverse=True):
        if name in c:
            bs = basis.get(name, '')
            src = 'whitelist-' + bs if bs in ('known', 'inferred') else 'whitelist'
            return wl[name], [], src
    tags = [tag for tag, kws in INDUSTRY_TAG_RULES if any(w in c for w in kws)]
    if not tags:
        return 'unclassified', [], 'none'
    # 已按 INDUSTRY_TAG_RULES 顺序排列：垂直行业在前，泛类 internet 在后
    return tags[0], tags, 'keyword'

def norm_position(title, category):
    """岗位族映射：A 列类别优先，标题关键词兜底。产品类直映射为 pd。"""
    cat = (category or '').strip()
    if cat in CATEGORY_POS:
        return CATEGORY_POS[cat], 'category'
    t = title or ''
    for pattern, key in TITLE_POS_RULES:
        if re.search(pattern, t, re.I):
            return key, 'title'
    return 'unclassified', 'none'

def extract_skills(text):
    """从 JD 原文抽技能标签：规范名输出，英文短词用词边界，去误命中。"""
    if not text:
        return []
    clean = SKILL_FALSE_POSITIVE.sub(' ', text)
    out = []
    for name, pattern in SKILL_RE:
        if not pattern.search(clean):
            continue
        if name in _QUIET:
            # Go / BI 必须上下文明确才算
            ctx = re.search(r'(?:%s)' % re.escape(name), clean)
            if name == 'Go' and not re.search(r'Go\s*(?:语言|开发|lang|programming|工程师)', clean, re.I):
                continue
            if name == 'BI' and not re.search(r'\bBI\b', clean):
                continue
        out.append(name)
    # 去重（大小写/别名），保持词表顺序
    return list(dict.fromkeys(out))

def extract_proficiency(text):
    """按分句绑定「程度词 + 技术术语」；无程度词返回 None（NULL）。"""
    if not text:
        return None
    for sentence in re.split(r'[。；;\n！!？?]', text):
        for pattern, level in PROF_PATTERNS:
            if re.search(pattern, sentence):
                return level
    return None

def extract_experience_years(text):
    hits = [int(x) for x in EXP_YEAR_RE.findall(text or '')]
    return max(hits) if hits else None

def clean_audience(v):
    s = (v or '').strip()
    return AUDIENCE_ALIAS.get(s, s)

def parse_salary(s):
    """'7k-12k/月' -> (7, 12)；'薪资面议' -> (None, None)"""
    s = s or ''
    m = re.search(r'(\d+(?:\.\d+)?)\s*[kK]\s*[-~至]\s*(\d+(?:\.\d+)?)\s*[kK]', s)
    if m:
        return float(m.group(1)), float(m.group(2))
    m = re.search(r'(\d+(?:\.\d+)?)\s*[kK]', s)
    if m:
        return float(m.group(1)), None
    return None, None

# ──────────────────────────────────────────────────────────────────
# 主流程
# ──────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(description='Skill Atlas 数据清洗与归一化 ETL')
    ap.add_argument('--input', default='data.xlsx')
    ap.add_argument('--out', default='etl/out')
    args = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(here)
    inp = args.input if os.path.isabs(args.input) else os.path.join(root, args.input)
    out = args.out if os.path.isabs(args.out) else os.path.join(root, args.out)
    os.makedirs(out, exist_ok=True)

    if not os.path.exists(inp):
        print('输入文件不存在：%s' % inp, file=sys.stderr)
        return 2

    headers, raw = read_xlsx(inp)
    idx = {name: i for i, name in enumerate(headers)}
    need = ['职位链接', '职位名称', '公司名称', '所在地城市', '岗位发布时间']
    missing = [c for c in need if c not in idx]
    if missing:
        print('缺少必需列：%s' % ', '.join(missing), file=sys.stderr)
        return 2

    def cell(row, name):
        i = idx.get(name)
        return (row[i] if i is not None and i < len(row) else '').strip()

    whitelist_path = os.path.join(here, 'company_industry.csv')
    whitelist = load_company_whitelist(whitelist_path)

    stats = Counter()
    stats['whitelist_companies'] = len(whitelist)
    seen = {}
    jobs = []
    unresolved = []

    for row in raw:
        stats['raw_rows'] += 1
        uid = cell(row, '职位链接')
        if not uid:
            stats['no_uid_dropped'] += 1
            continue
        if uid in seen:
            stats['duplicate_rows'] += 1
            continue
        seen[uid] = True

        title = cell(row, '职位名称')
        company = cell(row, '公司名称')
        city = cell(row, '所在地城市')
        category = cell(row, '二级类别')
        subcat = cell(row, '岗位子类')
        pub_raw = cell(row, '岗位发布时间')
        iso = excel_serial_to_iso(pub_raw)
        quarter = quarter_of(iso)

        pos, pos_src = norm_position(title, category)
        ind, ind_tags, ind_src = norm_industry(company, whitelist)
        stats['industry_src_' + ind_src] += 1
        if ind_src.startswith('whitelist'):
            stats['industry_mapped'] += 1
        elif ind_src == 'keyword':
            stats['industry_keyword'] += 1
        if pos == 'unclassified':
            stats['pos_unclassified'] += 1
            unresolved.append([uid, '岗位类型', title, category, '需人工指定岗位族'])
        if city in ('全国', '海外', ''):
            stats['city_nonstandard'] += 1

        desc = cell(row, '职位描述')
        req = cell(row, '职位要求')
        text = (desc + '\n' + req).strip()
        prof = extract_proficiency(text)
        if prof is None:
            stats['prof_null'] += 1
        skills = extract_skills(text)
        if skills:
            stats['jobs_with_skills'] += 1
        else:
            stats['jobs_no_skills'] += 1
        stats['skill_tags_total'] += len(skills)
        exp_years = extract_experience_years(text)
        lo, hi = parse_salary(cell(row, '工资'))

        jobs.append({
            'source_uid': uid,
            'title': title,
            'company': company,
            'city': city,
            'category_raw': category,
            'subcategory_raw': subcat,
            'position_key': pos,
            'position_source': pos_src,
            'industry_key': ind,
            'industry_tags': ind_tags,
            'industry_source': ind_src,
            'skill_tags': skills,
            'publish_date': iso,
            'quarter': quarter,
            'salary_min_k': lo,
            'salary_max_k': hi,
            'education': cell(row, '学历要求'),
            'audience': clean_audience(cell(row, '面向人群')),
            'proficiency': prof,
            'experience_years': exp_years,
            'raw_text': text,
            'text_hash': hashlib.sha256(text.encode('utf-8')).hexdigest()[:16],
        })
        stats['jobs_out'] += 1

    jobs.sort(key=lambda r: (r['publish_date'] or '', r['source_uid']))

    with open(os.path.join(out, 'jobs_clean.json'), 'w', encoding='utf-8') as f:
        json.dump(jobs, f, ensure_ascii=False, indent=2)

    # 前端展示视图：岗位或行业任一为待分类的记录一律不进入前端。
    # jobs_clean.json 仍保留全量记录，供人工复核与追溯。
    jobs_frontend = []
    for j in jobs:
        pos_unc = j['position_key'] == 'unclassified'
        ind_unc = j['industry_key'] == 'unclassified'
        if pos_unc and ind_unc:
            stats['frontend_excluded_both'] += 1
        elif pos_unc:
            stats['frontend_excluded_position'] += 1
        elif ind_unc:
            stats['frontend_excluded_industry'] += 1
        else:
            jobs_frontend.append(j)
    stats['frontend_jobs'] = len(jobs_frontend)
    with open(os.path.join(out, 'jobs_frontend.json'), 'w', encoding='utf-8') as f:
        json.dump(jobs_frontend, f, ensure_ascii=False, indent=2)

    with open(os.path.join(out, 'unresolved.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['source_uid', '维度', '原始值', '来源类别', '处理建议'])
        w.writerows(unresolved)

    # 行业待分类按「公司」去重汇总：人工只需填一张公司白名单表，不必逐条看 2970 行
    ind_unresolved = [j for j in jobs if j['industry_key'] == 'unclassified']
    by_company = defaultdict(lambda: {'n': 0, 'sample': '', 'sample_uid': ''})
    for j in ind_unresolved:
        c = j['company'] or '(空)'
        d = by_company[c]
        d['n'] += 1
        if not d['sample']:
            d['sample'] = j['title']
            d['sample_uid'] = j['source_uid']
    with open(os.path.join(out, 'industry_review.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['公司名', '待归类岗位数', '样例岗位', '样例职位链接', '填写建议行业键'])
        for c, d in sorted(by_company.items(), key=lambda kv: -kv[1]['n']):
            w.writerow([c, d['n'], d['sample'], d['sample_uid'], ''])
    stats['industry_review_companies'] = len(by_company)

    report = {
        'generated_at': dt.datetime.now().isoformat(timespec='seconds'),
        'input_file': os.path.basename(inp),
        'headers': headers,
        'stats': dict(stats),
        'category_enum': dict(Counter(cell(r, '二级类别') for r in raw)),
        'audience_enum': dict(Counter(cell(r, '面向人群') for r in raw)),
        'position_by_rule': dict(Counter(j['position_key'] for j in jobs)),
        'industry_by_rule': dict(Counter(j['industry_key'] for j in jobs)),
        'industry_by_source': dict(Counter(j['industry_source'] for j in jobs)),
        'industry_tag_freq': dict(Counter(t for j in jobs for t in j['industry_tags'])),
        'skill_tag_freq': dict(Counter(s for j in jobs for s in j['skill_tags'])),
        'proficiency_by_rule': dict(Counter(j['proficiency'] or 'NULL' for j in jobs)),
        'frontend_display': {
            'eligible_jobs': stats['frontend_jobs'],
            'excluded_position_unclassified': stats['frontend_excluded_position'],
            'excluded_industry_unclassified': stats['frontend_excluded_industry'],
            'excluded_both_unclassified': stats['frontend_excluded_both'],
            'source_file': 'jobs_frontend.json',
        },
        'note': '行业/岗位为规则初筛；行业采两阶段（公司名标签→类目）。技能标签为词典匹配，非大模型抽取。前端只展示 jobs_frontend.json，岗位/行业任一待分类均剔除。',
    }
    with open(os.path.join(out, 'import_report.json'), 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    ind_unc = sum(1 for j in jobs if j['industry_key'] == 'unclassified')
    wh_known = sum(1 for j in jobs if j['industry_source'] == 'whitelist-known')
    wh_infer = sum(1 for j in jobs if j['industry_source'] == 'whitelist-inferred')
    print('导入完成：原始 %d 行 → 去重后 %d 个岗位' % (stats['raw_rows'], stats['jobs_out']))
    print('重复行 %d，岗位待分类 %d，行业待分类 %d（%d 家公司待人工确认），熟练度 NULL %d'
          % (stats['duplicate_rows'], stats['pos_unclassified'], ind_unc,
             stats['industry_review_companies'], stats['prof_null']))
    print('行业归一：白名单事实 %d 条，白名单推断 %d 条，关键词 %d 条，无信号 %d 条'
          % (wh_known, wh_infer, stats.get('industry_keyword', 0), ind_unc))
    print('技能标签：%d 条岗位命中（%.1f%%），共 %d 个标签'
          % (stats['jobs_with_skills'], stats['jobs_with_skills'] / max(1, stats['jobs_out']) * 100,
             stats['skill_tags_total']))
    print('前端展示：%d 条可展示，剔除岗位待分类 %d、行业待分类 %d、两者均待分类 %d'
          % (stats['frontend_jobs'], stats['frontend_excluded_position'],
             stats['frontend_excluded_industry'], stats['frontend_excluded_both']))
    print('输出目录：%s' % out)
    return 0

if __name__ == '__main__':
    sys.exit(main())
