#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Skill Atlas · 由 data_final.xlsx（已归一化最终版）生成前端 seed.js
====================================================================
与 build_seed.py 的区别：
  - 输入为 data_final.xlsx，直接采用其中的「标准岗位 / 行业 / 技能关键词 / 熟练度」
  - 不再从「二级类别 / 标题」推断岗位族，不再做公司行业白名单匹配
  - 岗位维度 = 去重后标准岗位的 14 类；行业维度 = 19 类去掉「待分类」后的 18 类
  - 技能从「技能关键词」按顿号拆分；熟练度从「熟练度」列按技能名解析

口径：
  - 去重键：职位链接；同一链接多行时取首次出现的标准岗位（与旧 ETL 一致）
  - 行业为「待分类」的岗位不进入前端展示；全量 2,970 条仍可从源表追溯
  - 发布时间 YYYY-MM → 季度 YYYYQn，覆盖最小到最大季度（含缺口）
  - CNT / PRF / CO / POS_TOT 全部由真实岗位明细聚合，无随机数

用法：
  python etl/build_seed_final.py
  python etl/build_seed_final.py --input data_final.xlsx --out data/seed.js
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from itertools import combinations

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from build_seed import (js, q_to_int, int_to_q, r6, SK_ALIAS_JS, PROF_VALUE)
from import_data import read_xlsx, excel_serial_to_iso

PALETTE = [
    '#2ee6c8', '#6d8cff', '#ffb020', '#ff5d8f', '#b381ff', '#9ede4a',
    '#ff8a5c', '#5bc8ff', '#ffd479', '#c0a6ff', '#8fb8ff', '#7ee0a1',
    '#ff9d9d', '#d0e36a', '#a6e3d0', '#d4b3ff', '#ffc18a', '#9ad6ff',
]

POS_DEF = {
    '算法工程师': ('alg', '算法工程师', 'alg-dl'),
    '产品经理': ('pd', '产品经理', 'pd-tools'),
    '客服': ('cs', '客服', 'pd-tools'),
    '运营': ('opt', '运营', 'pd-tools'),
    '游戏策划': ('gd', '游戏策划', 'pd-tools'),
    '数据分析': ('da', '数据分析', 'data-bi'),
    '后端开发': ('be', '后端开发', 'be-api'),
    '前端开发': ('fe', '前端开发', 'fe-core'),
    '测试': ('qa', '测试', 'qa-auto'),
    '信息安全工程师': ('sec', '信息安全', 'ops-base'),
    '运维': ('ops', '运维', 'ops-base'),
    '大数据开发': ('bdd', '大数据开发', 'data-wh'),
    '架构师': ('arch', '架构师', 'be-infra'),
    '客户端开发': ('cli', '客户端开发', 'fe-mobile'),
    '数据库工程师(DBA)': ('dba', '数据库工程师', 'db-sql'),
}

IND_DEF = {
    '硬件半导体': 'hw', 'AI大模型': 'ai', '电商零售': 'ecom',
    '内容社交媒体': 'media', '工业制造': 'mfg', '金融投资': 'fin',
    '生活服务文旅物流': 'life', '企业服务SaaS': 'saas', '游戏互动娱乐': 'game',
    '云计算': 'cloud', '医疗健康': 'health', '教育培训': 'edu',
    '智能汽车出行': 'auto', '军工航空航天科研': 'aero', '新能源储能': 'energy',
    '房地产建筑': 'realestate', '通信运营商': 'telecom', '农业牧渔': 'agri',
}

# 展示层整合：14 类标准岗位 → 8 个职能族
POS_GROUP = {
    '算法工程师': ('alg', '算法', 'alg-dl'),
    '产品经理': ('pd', '产品', 'pd-tools'),
    '游戏策划': ('pd', '产品', 'pd-tools'),
    '运营': ('op', '运营', 'op-func'),
    '客服': ('op', '运营', 'op-func'),
    '信息安全工程师': ('ops', '运维', 'ops-base'),
    '运维': ('ops', '运维', 'ops-base'),
    '前端开发': ('fe', '前端', 'fe-core'),
    '客户端开发': ('fe', '前端', 'fe-mobile'),
    '后端开发': ('be', '后端', 'be-api'),
    '架构师': ('be', '后端', 'be-infra'),
    '测试': ('qa', '测试', 'qa-auto'),
    '数据分析': ('dt', '数据', 'data-bi'),
    '大数据开发': ('dt', '数据', 'data-wh'),
    '数据库工程师(DBA)': ('dt', '数据', 'db-sql'),
}

# 展示层整合：19 类行业 → 9 个领域
IND_GROUP = {
    'AI大模型': ('ai', 'AI大模型'),
    '内容社交媒体': ('internet', '互联网/软件'),
    '企业服务SaaS': ('internet', '互联网/软件'),
    '云计算': ('internet', '互联网/软件'),
    '通信运营商': ('internet', '互联网/软件'),
    '电商零售': ('ecom', '电商零售'),
    '金融投资': ('fin', '金融投资'),
    '硬件半导体': ('hw', '制造/硬件'),
    '工业制造': ('hw', '制造/硬件'),
    '军工航空航天科研': ('hw', '制造/硬件'),
    '新能源储能': ('hw', '制造/硬件'),
    '智能汽车出行': ('hw', '制造/硬件'),
    '游戏互动娱乐': ('game', '游戏文娱'),
    '生活服务文旅物流': ('life', '生活服务/物流'),
    '房地产建筑': ('life', '生活服务/物流'),
    '农业牧渔': ('life', '生活服务/物流'),
    '医疗健康': ('health', '医疗健康'),
    '教育培训': ('edu', '教育培训'),
}
POS_GROUP_NAME = {v[0]: v[1] for v in POS_GROUP.values()}
IND_GROUP_NAME = {v[0]: v[1] for v in IND_GROUP.values()}

# ── title 纠偏：招聘网站「原始岗位」是粗分类目，大量 JD 被错挂到「人工智能/产品」等类目下。
#    按实际招聘 title 重新判定职能族，首条规则命中即生效，未命中保持 POS_GROUP 原值。
#    每条: (目标族key, must关键词[], must_not排除词[])。 ──
CORRECT_RULES = [
    ('be', ['硬件','嵌入式','fpga','FPGA','dsp','DSP','射频','芯片','半导体',
            '光学','光引擎','机械','电气工程师','电子工程师','结构设计','结构工程师',
            '工艺工程师','工艺','设备工程师','设备技术','版图','验证工程师',
            '单片机','mcu','MCU','bsp','BSP','驱动开发','驱动工程师','电机','电池'],
           ['算法工程师','算法研究员']),
    ('fe', ['前端','web前端','Web前端','h5开发','H5开发','vue开发','react开发',
            '前端开发','前端工程师','web开发','Web开发','浏览器内核','前端架构'], []),
    ('qa', ['测试工程师','测试开发','软件测试','硬件测试','测试开发工程师',
            'qa工程师','QA工程师','质量工程师','测试员','测试岗','可靠性测试',
            '通信测试','总装测试','游戏测试','测试经理'],
           ['质量管理岗','质量管理员','质量管培生']),
    ('ops', ['运维工程师','运维开发','运维','sre','SRE','devops','DevOps','DEVOPS',
             'dba','DBA','数据库管理员','系统工程师','系统管理员','IT技术支持',
             '技术支持','IT支持','IT运维','网络运维','IT审计','系统运维',
             '云计算运维','大数据运维','生产运维'], ['运营','算法']),
    ('be', ['后端','后端开发','后端工程师','java开发','Java开发','java工程师',
            'Java工程师','c++开发','C++开发','c#开发','C#开发','go开发','Go开发',
            'golang','Golang','服务端','服务端开发','服务器开发','全栈',
            '软件开发工程师','软件工程师','软件开发','研发工程师','研发',
            '客户端开发','客户端工程师','android开发','Android开发','安卓开发',
            'ios开发','iOS开发','php开发','PHP开发','.net开发','后台开发',
            '后台JAVA','后台开发工程师','应用开发','应用开发工程师','低延时',
            'low latency','Low Latency','游戏开发','游戏客户端','unity开发',
            'Unity开发','引擎开发','c++','C++','Java','PHP','Node.js','nodejs'],
           ['算法','测试','前端','运维','硬件','嵌入式','数据开发',
            '数据分析','大数据','产品经理','产品助理','UI','设计师','策划','产品']),
    ('dt', ['数据开发','数据开发工程师','大数据开发','大数据工程师','数据仓库',
            '数仓','etl','ETL','数据工程师','数据挖掘','数据挖掘工程师',
            '商业智能','bi工程师','BI工程师','数据分析师','数据分析工程师',
            '数据科学家','数据治理','数据安全工程师','hadoop','Hadoop',
            'spark','Spark','flink','Flink'], ['数据标注','AI训练师']),
    ('alg', ['算法工程师','算法','AI算法','机器学习','深度学习','大模型',
             '大语言模型','nlp','NLP','自然语言','计算机视觉','图像算法',
             '语音算法','视频算法','音频算法','推荐算法','推荐系统',
             'slam','SLAM','强化学习','多模态','AIGC','算法研究员','算法专家',
             'AI工程师','AI研发','AI应用开发','AI Infra','AI全栈','AI策略',
             '基础大模型','视觉生成','传输算法','风控算法',
             '自动驾驶','智能驾驶','量化研究员','量化投资','量化开发'],
           ['测试','硬件','嵌入式','前端','运维','销售','顾问','产品','运营']),
    ('pd', ['产品经理','产品助理','产品策划','产品运营','产品设计','产品研发',
            '产品专员','产品岗','平台产品','AI产品','游戏策划','系统策划',
            '数值策划','文案策划','游戏文案','游戏交互','游戏设计','游戏原画',
            '游戏角色','游戏场景','游戏营销','产品管培','策划',
            '设计师','工业设计','平面设计','视觉设计','UI设计','UE设计',
            '交互设计','原型设计','3D设计','3d设计','建模','原画','美术',
            '海报设计','包装设计','项目管理','PMO','pmo','项目经理','产品开发'],
           ['产品助理财富','助理财富']),
    ('op', ['财务','会计','出纳','税务','审计','人力','人事','招聘专员',
            '人力资源','行政','法务','律师','合规','采购','物流','仓储',
            '供应链','销售','营销','市场','BD','bd','商务','客户经理',
            '客户代表','大客户','导购','电话销售','网络销售','餐厅','餐饮',
            '厨师','服务','保安','保洁','司机','前台','文员','秘书',
            '管培生','管理培训生','培训生','储备干部','养殖','农业','农学',
            '总助','总经理助理','助理财富','助理咨询','财富顾问',
            '财富经理','投资经理','投资顾问','行业研究员',
            '固收研究员','商品研究员','权益研究员','信用研究','交易员',
            '基金经理','投行','战略分析','海外战略','商业分析',
            '经营分析','反欺诈','医学','医疗','医药','临床','护士','医生',
            '教师','培训','讲师','教育','留学','文案','编辑','记者',
            '新媒体','短视频','摄像','拍剪','制作','运营专员',
            '运营经理','内容运营','活动运营','电商运营','新媒体运营',
            '用户运营','海外运营','游戏运营','运营管培','商家','BD-',
            '人力资源顾问','人资','行政专员','行政助理','助理',
            '快消品定量研究','课程顾问','推广专员','产品GTM','GTM',
            'Production Planner','IE工程师','管培','运营','研究员','投研',
            '解决方案','售前','商务专员','市场专员','销售专员'], []),
]

def correct_family(title, orig, default):
    """按实际招聘 title 纠偏职能族：首条规则命中即返回目标族，否则返回 default。"""
    for target, must, must_not in CORRECT_RULES:
        if not any(m in title for m in must):
            continue
        if any(m in title for m in must_not):
            continue
        return target
    return default

FINAL_CLUSTER_MAP = {
    '.NET': ['be-api'], '3D建模': ['pd-tools'], 'AI Agent': ['alg-llm'],
    'AWS': ['cloud-native'], 'Angular': ['fe-core'], 'AutoCAD': ['pd-tools'],
    'Azure': ['cloud-native'], 'C#': ['be-api'], 'C++': ['be-api'], 'CAD': ['pd-tools'],
    'CI/CD': ['ops-ci'], 'CSS': ['fe-ui'], 'CSS3': ['fe-ui'], 'Creo': ['pd-tools'],
    'Django': ['be-api'], 'Docker': ['ops-cont'], 'Elasticsearch': ['be-store'],
    'Excel': ['pd-tools'], 'FPGA': ['misc'], 'FastAPI': ['be-api'], 'Flask': ['be-api'],
    'Flink': ['data-stream'], 'Git': ['ops-ci'], 'Go': ['lang-go'],
    'Google Cloud': ['cloud-native'], 'GraphQL': ['be-api'], 'HTML': ['fe-ui'],
    'HTML5': ['fe-ui'], 'Hadoop': ['data-wh'], 'Hive': ['data-wh'],
    'Java': ['lang-java', 'be-jvm'], 'JavaScript': ['lang-js'], 'Jenkins': ['ops-ci'],
    'Kafka': ['mq'], 'Kotlin': ['be-api'], 'Kubernetes': ['cloud-native'],
    'LangChain': ['alg-llm'], 'Linux': ['ops-base'], 'MATLAB': ['misc'],
    'MongoDB': ['be-store'], 'MyBatis': ['be-jvm'], 'MySQL': ['db-sql'],
    'Next.js': ['fe-core'], 'Node.js': ['lang-js', 'be-api'], 'Oracle': ['db-sql'],
    'PHP': ['be-api'], 'PLC': ['misc'], 'PostgreSQL': ['db-sql'],
    'Power BI': ['data-bi'], 'PyTorch': ['alg-dl'], 'Python': ['lang-python'],
    'RAG': ['alg-llm'], 'React': ['fe-core'], 'Redis': ['cache'],
    'RESTful API': ['be-api'], 'RabbitMQ': ['mq'], 'Ruby': ['be-api'],
    'Rust': ['be-api'], 'SQL': ['db-sql'], 'SQL Server': ['db-sql'],
    'Scala': ['lang-java', 'data-stream'], 'Shell': ['ops-base'],
    'SketchUp': ['pd-tools'], 'SolidWorks': ['pd-tools'], 'Spark': ['data-wh'],
    'Spring': ['be-jvm'], 'Spring Boot': ['be-jvm'], 'Swift': ['be-api'],
    'Tableau': ['data-bi'], 'TensorFlow': ['alg-dl'], 'TypeScript': ['lang-js', 'fe-core'],
    'Vite': ['fe-build'], 'Vue': ['fe-core'], 'Webpack': ['fe-build'],
    'jQuery': ['fe-core'], 'scikit-learn': ['alg-dl'], '云计算': ['cloud-native'],
    '单片机': ['misc'], '大语言模型': ['alg-llm'], '小程序': ['fe-mobile'],
    '嵌入式': ['misc'], '微服务': ['be-infra'], '数据仓库': ['data-wh'],
    '数据分析': ['data-bi'], '数据库': ['db-sql'], '机器学习': ['alg-dl'],
    '测试自动化': ['qa-auto'], '深度学习': ['alg-dl'], '电路设计': ['misc'],
    '算法': ['alg-dl'], '腾讯云': ['cloud-native'], '自动化测试': ['qa-auto'],
    '自然语言处理': ['alg-nlp'], '计算机视觉': ['alg-cv'], '阿里云': ['cloud-native'],
}


def parse_month(s):
    """发布时间 YYYY-MM → 月份键 YYYY-MM（副图按真实月份聚合用）"""
    s = str(s or '').strip()
    if len(s) >= 7 and '-' in s:
        y, m = s[:7].split('-')
        if 1 <= int(m) <= 12:
            return '%04d-%02d' % (int(y), int(m))
    return ''


def parse_quarter(s):
    s = str(s or '').strip()
    if len(s) >= 7 and '-' in s:
        y, m = s[:7].split('-')
        return '%dQ%d' % (int(y), (int(m) - 1) // 3 + 1)
    return ''


def load_day_map(root):
    """从原始 data.xlsx 按职位链接取真实发布日期 YYYY-MM-DD。

    data_final.xlsx 的「发布时间」只有 YYYY-MM，无法支撑周粒度；原始表的
    「岗位发布时间」是 Excel 序列号（含时分），按链接 join 可无损补回日精度。
    """
    path = os.path.join(root, 'data.xlsx')
    if not os.path.exists(path):
        return {}
    h, rs = read_xlsx(path)
    ci = {n: k for k, n in enumerate(h)}
    il, ip = ci.get('职位链接'), ci.get('岗位发布时间')
    if il is None or ip is None:
        return {}
    out = {}
    for r in rs:
        uid = str(r[il]).strip() if il < len(r) else ''
        if not uid or uid in out:
            continue
        iso = excel_serial_to_iso(str(r[ip]).strip() if ip < len(r) else '')
        if iso:
            out[uid] = iso
    return out


def parse_skills(raw):
    return [x.strip() for x in str(raw or '').split('、') if x.strip()]


def parse_prof(raw):
    out = {}
    for part in str(raw or '').split('；'):
        if '：' not in part:
            continue
        k, v = part.split('：', 1)
        k, v = k.strip(), v.strip()
        if k and v and v.lower() != 'null':
            out[k] = v
    return out


def main():
    ap = argparse.ArgumentParser(description='由 data_final.xlsx 生成前端 seed.js')
    ap.add_argument('--input', default='data_final.xlsx')
    ap.add_argument('--out', default='data/seed.js')
    ap.add_argument('--jobs-out', default='etl/out/jobs_final.json')
    args = ap.parse_args()

    inp = args.input if os.path.isabs(args.input) else os.path.join(ROOT, args.input)
    out = args.out if os.path.isabs(args.out) else os.path.join(ROOT, args.out)
    jobs_out = args.jobs_out if os.path.isabs(args.jobs_out) else os.path.join(ROOT, args.jobs_out)
    if not os.path.exists(inp):
        print('输入文件不存在：%s' % inp, file=sys.stderr)
        return 2

    header, rows = read_xlsx(inp)
    ci = {n: k for k, n in enumerate(header)}
    day_map = load_day_map(ROOT)

    def cv(r, name):
        k = ci.get(name)
        return str(r[k]).strip() if k is not None and k < len(r) else ''

    first = {}
    for r in rows:
        uid = cv(r, '职位链接')
        if uid:
            first.setdefault(uid, r)

    raw_jobs = []
    for uid, r in first.items():
        pos = cv(r, '标准岗位')
        ind = cv(r, '行业')
        if pos not in POS_GROUP or ind not in IND_GROUP:
            continue
        q = parse_quarter(cv(r, '发布时间'))
        if not q:
            continue
        month = parse_month(cv(r, '发布时间'))
        day = day_map.get(uid, month + '-01')
        prof = parse_prof(cv(r, '熟练度'))
        prof_raw = cv(r, '熟练度')
        tags = parse_skills(cv(r, '技能关键词'))
        skill_count_raw = cv(r, '技能数')
        try:
            skill_count = int(float(skill_count_raw))
        except (ValueError, TypeError):
            skill_count = len([t for t in tags if t])
        raw_jobs.append({
            'source_uid': uid,
            'title': cv(r, '岗位'),
            'company': cv(r, '公司'),
            'city': cv(r, '城市'),
            'salary': cv(r, '薪资'),
            'quarter': q,
            'month': month,
            'day': day,
            'position_key': correct_family(cv(r, '岗位'), cv(r, '原始岗位'), POS_GROUP[pos][0]),
            'position_raw': pos,               # 标准岗位（历史口径字段名）
            'position_std': pos,               # 标准岗位（源表 F 列）
            'position_orig': cv(r, '原始岗位'),  # 原始岗位（源表 E 列）
            'industry_key': IND_GROUP[ind][0],
            'industry_raw': ind,
            'skill_tags': tags,
            'prof_map': {t: PROF_VALUE.get(prof.get(t)) for t in tags if prof.get(t) in PROF_VALUE},
            'prof_raw': prof_raw,
            'skill_count': skill_count,
            'education': cv(r, '学历'),
            'audience': cv(r, '面向人群'),
            'jd_desc': cv(r, '职位描述'),
            'jd_req': cv(r, '职位要求'),
            'jd': cv(r, '职位描述') + '\n' + cv(r, '职位要求'),
        })

    N = len(raw_jobs)
    if not N:
        print('没有可展示岗位，已中止', file=sys.stderr)
        return 2

    pos_count = Counter(j['position_key'] for j in raw_jobs)
    ind_count = Counter(j['industry_key'] for j in raw_jobs)
    pos_order = [k for k, _ in pos_count.most_common()]
    ind_order = [k for k, _ in ind_count.most_common()]

    POS_META = [(k, POS_GROUP_NAME[k], PALETTE[i % len(PALETTE)])
                for i, k in enumerate(pos_order)]
    # 运营(op)与算法(alg)颜色固定对调，不随岗位数量排序变化
    _pc = {k: c for k, _, c in POS_META}
    if 'op' in _pc and 'alg' in _pc:
        _pc['op'], _pc['alg'] = _pc['alg'], _pc['op']
        POS_META = [(k, n, _pc[k]) for k, n, _ in POS_META]
    IND_META = [(k, IND_GROUP_NAME[k], PALETTE[i % len(PALETTE)])
                for i, k in enumerate(ind_order)]
    POSK = [k for k, _, _ in POS_META]
    INDK = [k for k, _, _ in IND_META]
    POSI = {k: i for i, k in enumerate(POSK)}
    INDI = {k: i for i, k in enumerate(INDK)}
    POS_NAME = {k: n for k, n, _ in POS_META}
    IND_NAME = {k: n for k, n, _ in IND_META}
    PRIMARY_CL = {v[0]: v[2] for v in POS_GROUP.values()}

    os.makedirs(os.path.dirname(jobs_out), exist_ok=True)
    with open(jobs_out, 'w', encoding='utf-8') as f:
        json.dump([{k: v for k, v in j.items() if k != 'prof_map'} for j in raw_jobs],
                  f, ensure_ascii=False, indent=2)

    q_ints = [q_to_int(j['quarter']) for j in raw_jobs]
    q_min, q_max = min(q_ints), max(q_ints)
    quarters, qmap = [], {}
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

    cell_cnt = defaultdict(int)
    prf_sum = defaultdict(float)
    prf_cnt = defaultdict(int)
    job_pos_ind = Counter()
    job_q = Counter()
    skill_total = Counter()
    skill_pos = defaultdict(Counter)
    skill_ind = defaultdict(Counter)
    skill_q = defaultdict(Counter)
    skill_prof_sum = defaultdict(float)
    skill_prof_cnt = Counter()
    ind_prof_sum = defaultdict(float)
    ind_prof_cnt = Counter()
    co = defaultdict(int)

    for j in raw_jobs:
        pk, ik = j['position_key'], j['industry_key']
        p, i = POSI[pk], INDI[ik]
        q = qmap[j['quarter']]
        job_pos_ind[(pk, ik)] += 1
        job_q[q] += 1
        tags = [t for t in j['skill_tags'] if t]
        for t in tags:
            skill_total[t] += 1
            skill_pos[t][pk] += 1
            skill_ind[t][ik] += 1
            skill_q[t][q] += 1
            cell_cnt[(t, p, i, q)] += 1
            pv = j['prof_map'].get(t)
            if pv is not None:
                prf_sum[(t, p, i, q)] += pv
                prf_cnt[(t, p, i, q)] += 1
                skill_prof_sum[t] += pv
                skill_prof_cnt[t] += 1
                ind_prof_sum[ik] += pv
                ind_prof_cnt[ik] += 1
        for a, b in combinations(sorted(set(tags)), 2):
            co[(a, b, q)] += 1

    if not skill_total:
        print('没有技能标签，无法生成 seed', file=sys.stderr)
        return 2

    skill_names = sorted(skill_total, key=lambda n: (-skill_total[n], n))
    sidx = {name: i for i, name in enumerate(skill_names)}
    NS = len(skill_names)
    NPOS, NIND = len(POSK), len(INDK)
    global_prof = (sum(skill_prof_sum.values()) / sum(skill_prof_cnt.values())
                   if skill_prof_cnt else 0.7)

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
        cl = FINAL_CLUSTER_MAP.get(name)
        if not cl:
            primary = max(pcounts, key=pcounts.get) if pcounts else 'pd'
            cl = [PRIMARY_CL.get(primary, 'misc')]
        RAW.append([name, weights, cl, total, r6(pf), trend])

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

    ROWS = []
    ordered = sorted(enumerate(raw_jobs), key=lambda x: (-q_to_int(x[1]['quarter']), -x[0]))
    for new_id, (_, j) in enumerate(ordered, 1):
        ROWS.append({
            'id': new_id,
            'source_uid': j['source_uid'],
            'title': j['title'],
            'company': j['company'],
            'city': j['city'],
            'status': '有效',
            'quarter': j['quarter'],
            'month': j['month'],
            'day': j['day'],
            'crawler': 'crawl_lhxisheng',
            'tags': POS_NAME.get(j['position_key'], j['position_key']) + ' / '
                    + IND_NAME.get(j['industry_key'], j['industry_key']),
            'skills': j['skill_tags'],
            'note': '实习僧 / 校招 · data_final.xlsx · 职位链接去重 · 标准化数据',
            'position_key': j['position_key'],
            'industry_key': j['industry_key'],
            # ── 后台管理详情字段（源表原始 16 列）──
            'salary': j['salary'],
            'position_orig': j['position_orig'],
            'position_std': j['position_std'],
            'industry_raw': j['industry_raw'],
            'publish': j['month'],
            'prof_raw': j['prof_raw'],
            'skill_count': j['skill_count'],
            'education': j['education'],
            'audience': j['audience'],
            'jd_desc': j['jd_desc'],
            'jd_req': j['jd_req'],
            'link': j['source_uid'],
        })

    header_js = """/* ═══════════════════════════════════════════════════════════════
   Skill Atlas · 数据种子（data_final.xlsx 标准化数据版）
   ───────────────────────────────────────────────────────────────
   由 etl/build_seed_final.py 从 data_final.xlsx 生成。
   标准岗位 / 行业 / 技能关键词均取自源表已归一化字段。
   CNT / PRF / CO / POS_TOT 全部来自真实岗位明细，无随机数。
   重新生成：python etl/build_seed_final.py
   ═══════════════════════════════════════════════════════════════ */
(function(){
"use strict";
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
        f.write(header_js + '\n'.join(body) + '\n')

    print('seed 生成完成：%d 条岗位 / %d 个技能 / %d 个季度 / %d × %d 维度'
          % (N, NS, NQ, NPOS, NIND))
    print('技能提及 %d，行业待分类剔除 %d 条，岗位明细：%s'
          % (sum(skill_total.values()),
             sum(1 for r in first.values() if cv(r, '行业') == '待分类'), jobs_out))
    print('输出：%s' % out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
