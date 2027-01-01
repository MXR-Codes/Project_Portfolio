#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Skill Atlas · 由真实清洗数据生成前端 seed.js
====================================================================
输入：etl/out/jobs_frontend.json（岗位/行业均非待分类的展示视图）
输出：data/seed.js（window.ATLAS_SEED，37 字段契约不变）

数据口径：
  - CNT / PRF / CO / POS_TOT 直接按真实岗位明细聚合，不使用随机数
  - QUARTERS 覆盖真实数据最小季度到最大季度（含缺口季度，计数为 0）
  - VOL 为各季度岗位量 / 平均季度岗位量
  - IND_MULT / F 由岗位 × 行业实际数量反推，使「岗位匹配」的 JD 分母贴近真实岗位量
  - ROWS 为真实岗位记录（2249 条），保留 position_key / industry_key 便于前端兜底过滤

用法：
  python etl/build_seed.py
  python etl/build_seed.py --input etl/out/jobs_frontend.json --out data/seed.js
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from itertools import combinations

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

POS_META = [
    ('fe', '前端', '#2ee6c8'),
    ('be', '后端', '#6d8cff'),
    ('qa', '测试', '#ffb020'),
    ('ops', '运维', '#ff5d8f'),
    ('alg', '算法', '#b381ff'),
    ('dt', '数据', '#9ede4a'),
    ('pd', '产品', '#ff8a5c'),
]
POSK = [k for k, _, _ in POS_META]
POSI = {k: i for i, k in enumerate(POSK)}
POS_NAME = {k: n for k, n, _ in POS_META}

IND_META = [
    ('internet', '互联网/软件', '#2ee6c8'),
    ('fin', '金融', '#6d8cff'),
    ('edu', '教育培训', '#b381ff'),
    ('health', '医疗健康', '#ff5d8f'),
    ('game', '游戏文娱', '#ffb020'),
    ('ecom', '电商零售', '#9ede4a'),
    ('hw', '制造/硬件', '#ff8a5c'),
    ('logistics', '物流运输', '#5bc8ff'),
    ('life', '生活服务', '#ffd479'),
    ('realestate', '地产建筑', '#c0a6ff'),
    ('service', '专业服务', '#8fb8ff'),
]
INDK = [k for k, _, _ in IND_META]
INDI = {k: i for i, k in enumerate(INDK)}
IND_NAME = {k: n for k, n, _ in IND_META}

PROF_VALUE = {'了解': 0.25, '熟悉': 0.50, '熟练': 0.75, '精通': 1.00}

# 技能聚类：优先复用原型已有簇名；产品工具统一 pd-tools（原型 CL_NAME 需同步补一项）
CLUSTER_MAP = {
    'React': ['fe-core', 'lang-js'], 'Vue 3': ['fe-core', 'lang-js'],
    'TypeScript': ['lang-js', 'fe-core'], 'JavaScript': ['lang-js'],
    'Webpack': ['fe-build'], 'Vite': ['fe-build'], 'Node.js': ['lang-js', 'be-api'],
    'CSS': ['fe-ui'], 'Sass': ['fe-ui'], 'jQuery': ['fe-core'],
    'Angular': ['fe-core'], 'HTML': ['fe-ui'],
    'Java': ['lang-java', 'be-jvm'], 'Spring': ['be-jvm'], 'Spring Boot': ['be-jvm'],
    'Go': ['lang-go'], 'Golang': ['lang-go'], 'C++': ['be-api'], 'C#': ['be-api'],
    'Rust': ['be-api'], 'Scala': ['lang-java', 'data-stream'], 'PHP': ['be-api'],
    'Kubernetes': ['cloud-native', 'ops-cont'], 'Docker': ['ops-cont'],
    'Linux': ['ops-base'], 'Shell': ['ops-base'], 'Nginx': ['be-infra'],
    'Git': ['ops-ci'], 'Jenkins': ['ops-ci'], '微服务': ['be-infra'],
    '分布式': ['be-infra'], '高并发': ['be-infra'],
    'MySQL': ['db-sql', 'be-store'], 'PostgreSQL': ['db-sql', 'be-store'],
    'Redis': ['cache', 'be-store'], 'MongoDB': ['be-store'],
    'Elasticsearch': ['be-store'], 'Kafka': ['mq', 'data-stream'],
    'RabbitMQ': ['mq'],
    '机器学习': ['alg-dl'], '深度学习': ['alg-dl'],
    '自然语言处理': ['alg-nlp'], '计算机视觉': ['alg-cv'],
    '推荐系统': ['alg-rec'], 'PyTorch': ['alg-dl'], 'TensorFlow': ['alg-dl'],
    'RAG': ['alg-llm', 'alg-nlp'], 'Transformer': ['alg-llm', 'alg-nlp'],
    'Agent 智能体': ['alg-llm'],
    'SQL': ['db-sql'], 'Hive': ['data-wh'], 'Spark': ['data-wh', 'data-stream'],
    'Flink': ['data-stream'], '数仓': ['data-wh'], 'ETL': ['data-wh'],
    'BI': ['data-bi'], 'Power BI': ['data-bi'], 'Tableau': ['data-bi'],
    '数据分析': ['data-bi'], '数据挖掘': ['data-bi'], '指标体系': ['data-bi'],
    '数据治理': ['data-wh'], '特征工程': ['alg-dl', 'data-wh'],
    'Axure': ['pd-tools'], 'Figma': ['pd-tools'], 'Sketch': ['pd-tools'],
    '墨刀': ['pd-tools'], 'Visio': ['pd-tools'], 'Xmind': ['pd-tools'],
    'Jira': ['pd-tools'], 'Confluence': ['pd-tools'], 'Excel': ['pd-tools'],
    'PPT': ['pd-tools'], 'PRD': ['pd-tools'], '原型': ['pd-tools'],
    '竞品分析': ['pd-tools'], '用户研究': ['pd-tools'], '需求分析': ['pd-tools'],
}

SK_ALIAS = [
    [r'^(react|react\.js)$/i', 'React'],
]

# JS 正则字面量单独写，便于保持原型原格式
SK_ALIAS_JS = """[
  [/^(react|react\\.js)$/i,'React'],
  [/^(vue|vue\\.js|vue3)$/i,'Vue 3'],
  [/^(ts|typescript)$/i,'TypeScript'],
  [/^(js|javascript)$/i,'JavaScript'],
  [/^(k8s|kubernetes)$/i,'Kubernetes'],
  [/^(node|nodejs|node\\.js)$/i,'Node.js'],
  [/^(golang)$/i,'Golang'],
  [/^(go语言)$/i,'Go'],
  [/^(sql)$/i,'SQL'],
  [/^(mysql)$/i,'MySQL'],
  [/^(redis|缓存)$/i,'Redis'],
  [/^(docker|容器)$/i,'Docker'],
  [/^(linux|linux系统)$/i,'Linux'],
  [/^(spark|sparksql)$/i,'Spark'],
  [/^(flink|实时计算)$/i,'Flink'],
  [/^(bi|商业智能)$/i,'BI'],
  [/^(powerbi|power\\s*bi)$/i,'Power BI'],
  [/^(agent)$/i,'Agent 智能体'],
  [/^(rag|检索增强)$/i,'RAG']
]"""


def q_to_int(label):
    y, q = label.split('Q')
    return int(y) * 4 + int(q) - 1


def int_to_q(n):
    return '%dQ%d' % (n // 4, n % 4 + 1)


def js(obj):
    """JSON → 可安全内嵌 <script> 的 JS 字面量。"""
    s = json.dumps(obj, ensure_ascii=False, separators=(',', ':'))
    return s.replace('</', '<\\/')


def r6(x):
    return round(float(x), 6)


def main():
    ap = argparse.ArgumentParser(description='由真实清洗数据生成前端 seed.js')
    ap.add_argument('--input', default='etl/out/jobs_frontend.json')
    ap.add_argument('--out', default='data/seed.js')
    args = ap.parse_args()

    inp = args.input if os.path.isabs(args.input) else os.path.join(ROOT, args.input)
    out = args.out if os.path.isabs(args.out) else os.path.join(ROOT, args.out)
    if not os.path.exists(inp):
        print('输入文件不存在：%s' % inp, file=sys.stderr)
        return 2

    with open(inp, encoding='utf-8') as f:
        jobs = json.load(f)
    if not jobs:
        print('输入数据为空：%s' % inp, file=sys.stderr)
        return 2

    # 防御：待分类记录绝不进入前端
    bad = [j for j in jobs if j.get('position_key') == 'unclassified'
           or j.get('industry_key') == 'unclassified']
    if bad:
        print('输入含 %d 条待分类记录，请先运行 import_data.py 生成 jobs_frontend.json' % len(bad),
              file=sys.stderr)
        return 2

    # ── 季度轴（覆盖真实范围，含缺口季度） ──
    q_ints = [q_to_int(j['quarter']) for j in jobs]
    q_min, q_max = min(q_ints), max(q_ints)
    quarters = []
    qmap = {}
    for n in range(q_min, q_max + 1):
        label = int_to_q(n)
        y, q = divmod(n, 4)
        q += 1
        qmap[label] = len(quarters)
        quarters.append({
            'y': y, 'q': q, 'label': label,
            'short': (str(y)[2:] + 'Q' + str(q)) if (q == 1 or n == q_min) else '',
        })
    NQ = len(quarters)

    # ── 聚合容器 ──
    cell_cnt = defaultdict(int)                 # (s,p,i,q)
    prf_sum = defaultdict(float)
    prf_cnt = defaultdict(int)
    job_pos_ind = Counter()                     # (pk,ik)
    job_q = Counter()
    skill_total = Counter()
    skill_pos = defaultdict(Counter)
    skill_ind = defaultdict(Counter)
    skill_q = defaultdict(Counter)
    skill_prof_sum = defaultdict(float)
    skill_prof_cnt = Counter()
    ind_prof_sum = defaultdict(float)
    ind_prof_cnt = Counter()
    co = defaultdict(int)                       # (a,b,q)

    for j in jobs:
        pk, ik = j['position_key'], j['industry_key']
        p, i = POSI[pk], INDI[ik]
        q = qmap[j['quarter']]
        job_pos_ind[(pk, ik)] += 1
        job_q[q] += 1
        pv = PROF_VALUE.get(j.get('proficiency'))
        tags = [t for t in j.get('skill_tags', []) if t]
        for t in tags:
            skill_total[t] += 1
            skill_pos[t][pk] += 1
            skill_ind[t][ik] += 1
            skill_q[t][q] += 1
            cell_cnt[(t, p, i, q)] += 1
            if pv is not None:
                prf_sum[(t, p, i, q)] += pv
                prf_cnt[(t, p, i, q)] += 1
                skill_prof_sum[t] += pv
                skill_prof_cnt[t] += 1
                ind_prof_sum[ik] += pv
                ind_prof_cnt[ik] += 1
        # 同一岗位内技能共现
        for a, b in combinations(sorted(set(tags)), 2):
            co[(a, b, q)] += 1

    if not skill_total:
        print('输入数据没有技能标签，无法生成 seed', file=sys.stderr)
        return 2

    # 技能按真实提及量排序，稳定输出
    skill_names = sorted(skill_total, key=lambda n: (-skill_total[n], n))
    sidx = {name: i for i, name in enumerate(skill_names)}
    NS = len(skill_names)
    NPOS, NIND = len(POSK), len(INDK)
    N = len(jobs)

    global_prof = (sum(skill_prof_sum.values()) / sum(skill_prof_cnt.values())
                   if skill_prof_cnt else 0.7)

    # ── 技能画像：按行业偏好分组 P1..P11 ──
    ind_profile = {}
    skill_group = {}
    for ii, ik in enumerate(INDK):
        group = 'P%d' % (ii + 1)
        members = []
        for name in skill_names:
            vec = skill_ind[name]
            top = max(INDK, key=lambda k: vec.get(k, 0))
            if top == ik and vec.get(ik, 0) > 0:
                members.append(name)
        if members:
            counts = {k: sum(skill_ind[m].get(k, 0) for m in members) for k in INDK}
            mean = sum(counts.values()) / NIND
            profile = {k: r6((counts[k] / mean) if mean else 1.0) for k in INDK}
        else:
            profile = {k: 1.0 for k in INDK}
        ind_profile[group] = profile
        for name in members:
            skill_group[name] = group
    for name in skill_names:
        if name not in skill_group:
            skill_group[name] = 'P1'

    SKILL_PROF = {('P%d' % (ii + 1)): [] for ii in range(NIND)}
    for name in skill_names:
        SKILL_PROF[skill_group[name]].append(name)

    # ── RAW ──
    RAW = []
    for name in skill_names:
        pcounts = {pk: skill_pos[name].get(pk, 0) for pk in POSK if skill_pos[name].get(pk, 0) > 0}
        pmax = max(pcounts.values())
        weights = {pk: r6(v / pmax) for pk, v in pcounts.items()}
        total = skill_total[name]
        qcounts = [skill_q[name].get(q, 0) for q in range(NQ)]
        qmean = sum(qcounts) / NQ
        trend = [r6((v / qmean) if qmean else 1.0) for v in qcounts]
        pf = (skill_prof_sum[name] / skill_prof_cnt[name]
              if skill_prof_cnt[name] else global_prof)
        cl = CLUSTER_MAP.get(name)
        if not cl:
            primary = max(pcounts, key=pcounts.get) if pcounts else 'pd'
            cl = ['pd-tools'] if primary == 'pd' else ['%s-core' % primary]
        RAW.append([name, weights, cl, total, r6(pf), trend])

    # ── CNT / PRF / POS_TOT ──
    CNT = [0] * (NS * NPOS * NIND * NQ)
    PRF = [0.0] * (NS * NPOS * NIND * NQ)

    def cidx(s, p, i, q):
        return ((s * NPOS + p) * NIND + i) * NQ + q

    for (name, p, i, q), c in cell_cnt.items():
        s = sidx[name]
        k = cidx(s, p, i, q)
        CNT[k] = c
        PRF[k] = r6(prf_sum[(name, p, i, q)] / prf_cnt[(name, p, i, q)]
                    if prf_cnt[(name, p, i, q)] else global_prof)
    for k in range(len(PRF)):
        if not PRF[k]:
            PRF[k] = r6(global_prof)

    POS_TOT = [0.0] * (NPOS * NIND * NQ)
    for p in range(NPOS):
        for i in range(NIND):
            for q in range(NQ):
                POS_TOT[(p * NIND + i) * NQ + q] = sum(
                    CNT[cidx(s, p, i, q)] for s in range(NS))

    # ── VOL / IND_MULT / F：让岗位匹配的分母贴近真实岗位量 ──
    avg_q = N / NQ
    VOL = [r6(job_q.get(q, 0) / avg_q) for q in range(NQ)]
    IND_MULT = {}
    for pk in POSK:
        row = {}
        for ik in INDK:
            share = job_pos_ind.get((pk, ik), 0) / N
            row[ik] = r6(max(0.05, share * NPOS * NIND))
        IND_MULT[pk] = row
    F = avg_q / (NPOS * NIND * 140)

    IND_SEV = {}
    for ik in INDK:
        v = (ind_prof_sum[ik] / ind_prof_cnt[ik]
             if ind_prof_cnt[ik] else global_prof)
        IND_SEV[ik] = r6(max(0.80, min(1.20, v / global_prof)))

    # ── CO / CO_MAX ──
    CO = [0.0] * (NS * NS * NQ)
    CO_MAX = [0.0] * NQ

    def coidx(a, b, q):
        lo, hi = min(a, b), max(a, b)
        return (lo * NS + hi) * NQ + q

    for (a_name, b_name, q), c in co.items():
        if a_name not in sidx or b_name not in sidx:
            continue
        CO[coidx(sidx[a_name], sidx[b_name], q)] = float(c)
    for q in range(NQ):
        mx = 0.0
        for a in range(NS):
            for b in range(a + 1, NS):
                v = CO[coidx(a, b, q)]
                if v > mx:
                    mx = v
        CO_MAX[q] = mx or 1.0

    # ── ROWS：真实岗位明细 ──
    ROWS = []
    ordered = sorted(enumerate(jobs), key=lambda x: (-q_to_int(x[1]['quarter']), -x[0]))
    for new_id, (_, j) in enumerate(ordered, 1):
        ROWS.append({
            'id': new_id,
            'source_uid': j.get('source_uid', ''),
            'title': j.get('title', ''),
            'company': j.get('company', ''),
            'city': j.get('city', ''),
            'status': '有效',
            'quarter': j.get('quarter', ''),
            'crawler': 'crawl_lhxisheng',
            'tags': POS_NAME.get(j['position_key'], j['position_key']) + ' / ' + IND_NAME.get(j['industry_key'], j['industry_key']),
            'skills': j.get('skill_tags', []),
            'note': '实习僧 / 校招 · 职位链接去重 · 清洗后真实数据',
            'position_key': j['position_key'],
            'industry_key': j['industry_key'],
        })

    # ── 输出 seed.js ──
    header = """/* ═══════════════════════════════════════════════════════════════
   Skill Atlas · 数据种子（真实数据版）
   ───────────────────────────────────────────────────────────────
   本文件由 etl/build_seed.py 从 etl/out/jobs_frontend.json 生成。
   所有 CNT / PRF / CO / POS_TOT 均来自真实岗位明细，无随机数。
   prototype.html 通过 window.ATLAS_SEED 解构同名变量，37 字段契约不变。
   重新生成：python etl/build_seed.py
   ═══════════════════════════════════════════════════════════════ */
(function(){
\"use strict\";
"""
    body = []
    body.append('const POS = %s;' % js([{'k': k, 'n': n, 'c': c} for k, n, c in POS_META]))
    body.append('const POSK = POS.map(p=>p.k);')
    body.append('const POSI = {}; POSK.forEach((k,i)=>POSI[k]=i);')
    body.append('')
    body.append('const IND = %s;' % js([{'k': k, 'n': n, 'c': c} for k, n, c in IND_META]))
    body.append('const INDK = IND.map(x=>x.k);')
    body.append('const INDI = {}; INDK.forEach((k,i)=>INDI[k]=i);')
    body.append('')
    body.append('const IND_MULT = %s;' % js(IND_MULT))
    body.append('const IND_SEV = %s;' % js(IND_SEV))
    body.append('')
    body.append('const VOL = %s;' % js(VOL))
    body.append('const QUARTERS = %s;' % js(quarters))
    body.append('const NQ = QUARTERS.length;')
    body.append('')
    body.append('const RAW = %s;' % js(RAW))
    body.append('')
    body.append('const PROF_LEVELS = %s;' % js([
        {'lv': 1, 'k': '了解', 'c': '#5b6675'},
        {'lv': 2, 'k': '熟悉', 'c': '#98a4b5'},
        {'lv': 3, 'k': '熟练', 'c': '#e9eef6'},
        {'lv': 4, 'k': '精通', 'c': '#ffd479'},
    ]))
    body.append('const PL_MAX = PROF_LEVELS.length;')
    body.append("""function prf2lvl(p){
  if(!(p>0)) return 1;
  return clamp(Math.round(1 + (p-0.16)/0.84*(PL_MAX-1)), 1, PL_MAX);
}
function lvlName(lv){ return (PROF_LEVELS[clamp(lv,1,PL_MAX)-1]||PROF_LEVELS[0]).k; }
function lvlColor(lv){ return (PROF_LEVELS[clamp(lv,1,PL_MAX)-1]||PROF_LEVELS[0]).c; }""")
    body.append('')
    body.append('const IND_PROF = %s;' % js(ind_profile))
    body.append('const SKILL_PROF = %s;' % js(SKILL_PROF))
    body.append("""const _profOf = {};
Object.keys(SKILL_PROF).forEach(pk=>SKILL_PROF[pk].forEach(n=>{ _profOf[n]=pk; }));
const SK = RAW.map(r=>({
  n:r[0], p:r[1], cl:r[2], b:r[3], pf:r[4], c:r[5],
  pos:Object.keys(r[1]), clSet:new Set(r[2]),
  ib: IND_PROF[_profOf[r[0]] || 'P1']
}));""")
    body.append('const NS = SK.length;')
    body.append('')
    body.append('const CNT = new Uint16Array(%s);' % js(CNT))
    body.append('const PRF = new Float32Array(%s);' % js(PRF))
    body.append('const idxOf = (s,p,i,q)=>(((s*POSK.length)+p)*INDK.length+i)*NQ+q;')
    body.append("""function lcg(seed){ let s=seed>>>0; return ()=>{ s=(s*1664525+1013904223)>>>0; return s/4294967296; }; }
const rnd = lcg(20261210);
function curveAt(c,q){
  const t = q/(NQ-1)*(c.length-1);
  const i = Math.min(Math.floor(t), c.length-2);
  const f = t-i;
  return c[i]*(1-f)+c[i+1]*f;
}
function volAt(q){
  const t = clamp(q,0,NQ-1)/(NQ-1)*(VOL.length-1);
  const i = Math.min(Math.floor(t), VOL.length-2);
  const f = t-i;
  return VOL[i]*(1-f)+VOL[i+1]*f;
}
const F = %s;""" % repr(F))
    body.append('const POS_TOT = new Float32Array(%s);' % js(POS_TOT))
    body.append('')
    body.append('const CO = new Float32Array(%s);' % js(CO))
    body.append('const coIdx = (a,b,q)=>{ const lo=Math.min(a,b), hi=Math.max(a,b); return (lo*NS+hi)*NQ+q; };')
    body.append('const CO_MAX = new Float32Array(%s);' % js(CO_MAX))
    body.append("""function coAt(a,b,qt){
  const q0=q0of(qt), q1=Math.min(NQ-1,q0+1), f=qt-q0;
  const v = f<=0 ? CO[coIdx(a,b,q0)]
                  : CO[coIdx(a,b,q0)]*(1-f)+CO[coIdx(a,b,q1)]*f;
  const mx = Math.max(CO_MAX[q0], 1e-6);
  return clamp(v/mx, 0, 1);
}
const coPeak = (a,b)=>{
  let mx=0;
  for(let q=0;q<NQ;q++){ const v=CO[coIdx(a,b,q)]; if(v>mx) mx=v; }
  return mx;
};""")
    body.append('const SK_ALIAS = %s;' % SK_ALIAS_JS)
    body.append('const ROWS = %s;' % js(ROWS))
    body.append("""window.ATLAS_SEED = {
  POS, POSK, POSI, IND, INDK, INDI, IND_MULT, IND_SEV, VOL, QUARTERS, NQ,
  RAW, PROF_LEVELS, PL_MAX, prf2lvl, lvlName, lvlColor, IND_PROF, SKILL_PROF,
  SK, NS, CNT, PRF, idxOf, lcg, rnd, curveAt, volAt, F, POS_TOT,
  CO, coIdx, CO_MAX, coAt, coPeak, SK_ALIAS, ROWS
};""")
    body.append('})();')

    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(header + '\n'.join(body) + '\n')

    print('seed 生成完成：%d 条岗位 / %d 个技能 / %d 个季度 / %d × %d 维度'
          % (N, NS, NQ, NPOS, NIND))
    print('技能提及总数 %d， CNT 单元 %d， CO 有效对 %d'
          % (sum(skill_total.values()), len(CNT), len(co)))
    print('输出：%s' % out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
