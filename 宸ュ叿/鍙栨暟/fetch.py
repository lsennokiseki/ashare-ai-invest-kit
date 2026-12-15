# -*- coding: utf-8 -*-
"""
A股取数统一入口（工作区唯一行情/财务取数出口）

设计原则
  1. 每个字段只有一个默认源 + 一个备用源 + 一个交叉校验点，任何"临时换源"必须显式传 --source 并落盘记录。
  2. 所有结果自动落盘 数据快照/YYYYMMDD/，文件名带数据时点，事后可复核"当时看到的是哪个数"。
  3. 收盘价判定内建：时间戳 < 15:00 时 is_close=false，禁止在复盘里当收盘价使用。

用法
  python 工具/取数/fetch.py quote --pool                  # 候选池全池报价 + 与清单最近价对比
  python 工具/取数/fetch.py quote --codes sh510300,sh601088
  python 工具/取数/fetch.py quote --codes 601088 --cross   # 腾讯 vs 新浪交叉校验
  python 工具/取数/fetch.py index                          # 7 大指数 + 商品期货
  python 工具/取数/fetch.py kline 601088 --n 250 --adj qfq
  python 工具/取数/fetch.py div 601088                     # 分红/除权除息（触发位平移用）
  python 工具/取数/fetch.py fin 601088 --n 8               # 主要财务指标（东财 F10）
  python 工具/取数/fetch.py fin 601088 --raw abstract      # akshare 全量指标表
"""
import argparse, json, os, re, sys, time, urllib.request, urllib.parse
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SNAP = os.path.join(ROOT, '数据快照')
POOL_MD = os.path.join(ROOT, '复盘与计划', '候选池跟踪清单.md')
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}

INDEX_CODES = {
    'sh000001': '上证指数', 'sz399001': '深证成指', 'sz399006': '创业板指',
    'sh000300': '沪深300', 'sh000905': '中证500', 'sh000688': '科创50', 'sh000016': '上证50',
}
COMMODITY_SINA = 'nf_AL0,nf_AO0,nf_LC0,nf_AU0,nf_CU0,nf_ZC0,nf_JM0,nf_J0,hf_OIL,hf_CHA50CFD'


# ---------- 基础 ----------
def http(url, headers=None, timeout=20, enc='utf-8'):
    h = dict(UA)
    if headers:
        h.update(headers)
    raw = urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout).read()
    return raw.decode(enc, errors='replace')


def norm_code(c):
    """601088 -> sh601088；000333 -> sz000333；已带前缀原样返回"""
    c = c.strip().lower()
    if re.match(r'^(sh|sz|bj)\d{6}$', c):
        return c
    if re.match(r'^\d{6}$', c):
        if c[0] in '65' or c[:2] == '68':
            return 'sh' + c
        return 'sz' + c
    return c


def snapshot(name, payload):
    d = os.path.join(SNAP, datetime.now().strftime('%Y%m%d'))
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, f'{name}_{datetime.now().strftime("%H%M%S")}.json')
    with open(p, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=1, default=str)
    return p


def pool_codes():
    """从候选池跟踪清单表格提取 (代码, 名称)。

    只解析以 | 开头的表格行，且只在第 2 列（「标的」列）里找 6 位代码，
    兼容两种顺序：`中国神华 601088`（名称在前）与 `510300 沪深300ETF`（代码在前）。
    """
    if not os.path.exists(POOL_MD):
        return []
    out, seen = [], set()
    for line in open(POOL_MD, encoding='utf-8'):
        line = line.strip()
        if not line.startswith('|') or line.startswith('|:'):
            continue
        cells = [c.strip() for c in line.strip('|').split('|')]
        if len(cells) < 2:
            continue
        target = cells[1].replace('*', '')
        m = re.search(r'([^\s\d（(]+)\s*(\d{6})(?!\d)', target)          # 名称 代码
        if m:
            name, code = m.group(1), m.group(2)
        else:
            m = re.search(r'(?<!\d)(\d{6})(?!\d)\s*([^\s\d（(]+)', target)  # 代码 名称
            if not m:
                continue
            code, name = m.group(1), m.group(2)
        if code not in seen:
            seen.add(code)
            out.append((code, name))
    return out


# ---------- 行情 ----------
def tencent_quote(codes):
    res = {}
    for i in range(0, len(codes), 20):
        batch = codes[i:i + 20]
        txt = http('https://qt.gtimg.cn/q=' + ','.join(batch), enc='gbk')
        for line in txt.split(';'):
            line = line.strip()
            if not line.startswith('v_'):
                continue
            m = re.match(r'v_(\w+)="(.*)"$', line)
            if not m:
                continue
            code, f = m.group(1), m.group(2).split('~')
            try:
                res[code] = {
                    'name': f[1], 'price': float(f[3]), 'prev_close': float(f[4]),
                    'open': float(f[5]), 'high': float(f[33]), 'low': float(f[34]),
                    'chg': float(f[31]), 'chg_pct': float(f[32]), 'amt_wan': float(f[37]),
                    'turnover_pct': f[38], 'ts': f[30],
                }
            except Exception as e:
                res[code] = {'err': str(e)[:80], 'raw': f[:80]}
    return res


def sina_quote(codes):
    res = {}
    txt = http('https://hq.sinajs.cn/list=' + ','.join(codes),
               headers={'Referer': 'https://finance.sina.com.cn'}, enc='gbk')
    for line in txt.strip().split('\n'):
        m = re.match(r'var hq_str_(\w+)="(.*)";', line.strip())
        if not m:
            continue
        code, body = m.group(1), m.group(2).split(',')
        try:
            res[code] = {'name': body[0], 'open': float(body[1]), 'prev_close': float(body[2]),
                         'price': float(body[3]), 'high': float(body[4]), 'low': float(body[5]),
                         'date': body[30], 'time': body[31]}
        except Exception:
            res[code] = {'raw': body[:6]}
    return res


def cmd_quote(a):
    codes = []
    if a.pool:
        pc = pool_codes()
        codes = [norm_code(c) for c, _ in pc]
        names = {norm_code(c): n for c, n in pc}
    elif a.codes:
        codes = [norm_code(c) for c in a.codes.split(',') if c.strip()]
        names = {}
    else:
        codes = list(INDEX_CODES)
        names = dict(INDEX_CODES)
    codes = list(dict.fromkeys(codes))

    tx = tencent_quote(codes)
    ts = next((v.get('ts') for v in tx.values() if isinstance(v, dict) and v.get('ts')), '')
    is_close = bool(ts) and ts[8:12] >= '1500'
    out = {'fetched_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'source': 'qt.gtimg.cn',
           'data_ts': ts, 'is_close': is_close, 'count': len(tx), 'quotes': {}}
    for c in codes:
        q = tx.get(c, {})
        q['display'] = q.get('name') or names.get(c, c)
        out['quotes'][c] = q

    if a.cross:
        sx = sina_quote(codes)
        diffs = []
        for c in codes:
            a1, a2 = tx.get(c, {}).get('price'), sx.get(c, {}).get('prev_close')
            px2 = sx.get(c, {}).get('price')
            if a1 and px2:
                d = abs(a1 - px2) / px2 * 100
                diffs.append({'code': c, 'tencent': a1, 'sina': px2, 'diff_pct': round(d, 3),
                              'flag': 'OK' if d <= 0.5 else 'CHECK'})
        out['cross_check'] = diffs
        out['cross_mismatch'] = [d for d in diffs if d['flag'] != 'OK']

    # 与清单"最近价"对比
    if a.pool:
        txt = open(POOL_MD, encoding='utf-8').read()
        drift = []
        for code, name in pool_codes():
            px = tx.get(norm_code(code), {}).get('price')
            if not px:
                continue
            # 清单行内「名称 代码」或「代码 名称」两种写法
            pat = (r'(?:\|\s*[^|\n]*\|\s*\**' + re.escape(name) + r'\s+' + code +
                   r'|\|\s*[^|\n]*\|\s*\**' + code + r'\s+' + re.escape(name) + r')[^\n]*')
            line_m = re.search(pat, txt)
            if not line_m:
                continue
            line = line_m.group(0)
            pm = re.search(r'([\d.]+)（(\d{2}-\d{2})', line)
            if not pm:
                continue
            old = float(pm.group(1))
            drift.append({'code': code, 'name': name, 'list_price': old, 'list_date': pm.group(2),
                          'quote': px, 'diff_pct': round((px - old) / old * 100, 3),
                          'flag': 'OK' if abs(px - old) / old < 0.002 else 'DRIFT'})
        out['vs_list'] = drift
        out['vs_list_drift'] = [d for d in drift if d['flag'] != 'OK']

    p = snapshot('quotes', out)
    out['snapshot'] = os.path.relpath(p, ROOT)
    return out


def cmd_index(a):
    out = {'fetched_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
    out['index'] = tencent_quote(list(INDEX_CODES))
    try:
        raw = http('https://hq.sinajs.cn/list=' + COMMODITY_SINA,
                   headers={'Referer': 'https://finance.sina.com.cn'}, enc='gbk')
        comm = {}
        for line in raw.strip().split('\n'):
            m = re.match(r'var hq_str_(\w+)="(.*)";', line.strip())
            if m:
                comm[m.group(1)] = m.group(2).split(',')[:8]
        out['commodity'] = comm
    except Exception as e:
        out['commodity_err'] = str(e)[:120]
    # 布伦特：必须取日K收盘，不用实时值（11-04 教训）
    try:
        u = ('https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_BR=/'
             'GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=OIL')
        t = http(u)
        m = re.search(r'\((.*)\)', t, re.S)
        rows = json.loads(m.group(1))[-5:] if m else []
        out['brent_daily'] = rows
    except Exception as e:
        out['brent_err'] = str(e)[:120]
    p = snapshot('index', out)
    out['snapshot'] = os.path.relpath(p, ROOT)
    return out


def cmd_kline(a):
    code = norm_code(a.code)
    adj = {'qfq': 'qfq', 'hfq': 'hfq', 'raw': ''}[a.adj]
    key = 'qfqday' if a.adj == 'qfq' else ('hfqday' if a.adj == 'hfq' else 'day')
    u = f'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={code},day,,,{a.n},{adj}'
    j = json.loads(http(u))
    node = j.get('data', {}).get(code, {})
    rows = node.get(key) or node.get('day') or []
    out = {'fetched_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'code': code,
           'adjust': a.adj, 'source': 'web.ifzq.gtimg.cn', 'n': len(rows),
           'kline': [{'date': r[0], 'open': float(r[1]), 'close': float(r[2]),
                      'high': float(r[3]), 'low': float(r[4]), 'vol': float(r[5])} for r in rows]}
    p = snapshot(f'kline_{code}_{a.adj}', out)
    out['snapshot'] = os.path.relpath(p, ROOT)
    return out


# ---------- 财务 ----------
def cmd_div(a):
    """分红送配：除权除息日 / 每股派息 —— 触发位平移的唯一默认数据源"""
    import akshare as ak
    code = norm_code(a.code)[2:]
    df = ak.stock_fhps_detail_em(symbol=code)
    cols = [c for c in ['报告期', '业绩披露日期', '现金分红-现金分红比例', '现金分红-现金分红比例描述',
                        '股权登记日', '除权除息日', '方案进度', '总股本'] if c in df.columns]
    recs = df[cols].tail(a.n).to_dict('records')
    per_share = []
    for r in recs:
        try:
            ratio = float(r.get('现金分红-现金分红比例'))
            per_share.append({'ex_date': r.get('除权除息日'), 'record_date': r.get('股权登记日'),
                              'plan_10shares': ratio, 'per_share': round(ratio / 10, 6),
                              'desc': r.get('现金分红-现金分红比例描述'), 'status': r.get('方案进度')})
        except Exception:
            pass
    out = {'fetched_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'code': code,
           'source': 'akshare.stock_fhps_detail_em (东财)', 'raw': recs, 'per_share': per_share,
           'note': '触发位平移规则：每股派息等额下调全部价格线；除息日次一交易日的自然下移不得计为触发'}
    p = snapshot(f'div_{code}', out)
    out['snapshot'] = os.path.relpath(p, ROOT)
    return out


def cmd_fin(a):
    code = norm_code(a.code)
    if a.raw:
        import akshare as ak
        if a.raw == 'abstract':
            df = ak.stock_financial_abstract(symbol=code[2:])
        else:
            df = ak.stock_financial_analysis_indicator(symbol=code[2:], start_year=a.year)
        out = {'fetched_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'code': code,
               'source': f'akshare.{a.raw}', 'shape': list(df.shape),
               'columns': list(map(str, df.columns)),
               'records': json.loads(df.tail(a.n).to_json(orient='records', force_ascii=False))}
    else:
        sec = code[2:] + ('.SH' if code.startswith('sh') else ('.SZ' if code.startswith('sz') else '.BJ'))
        q = urllib.parse.urlencode({
            'reportName': 'RPT_F10_FINANCE_MAINFINADATA',
            'columns': 'SECUCODE,SECURITY_CODE,REPORT_DATE,REPORT_TYPE,EPSJB,EPSKCJB,TOTALOPERATEREVE,'
                       'TOTALOPERATEREVETZ,PARENTNETPROFIT,PARENTNETPROFITTZ,KCFJCXSYJLR,ROEJQ,XSMLL',
            'filter': f'(SECUCODE="{sec}")', 'pageSize': str(a.n), 'sortColumns': 'REPORT_DATE',
            'sortTypes': '-1', 'source': 'HSF10', 'client': 'PC'})
        j = json.loads(http('https://datacenter.eastmoney.com/securities/api/data/v1/get?' + q))
        data = (j.get('result') or {}).get('data') or []
        out = {'fetched_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'code': code,
               'source': 'eastmoney.datacenter RPT_F10_FINANCE_MAINFINADATA',
               'records': data,
               'note': '营收/净利单位=元；ROEJQ=加权ROE(%)；XSMLL=销售毛利率(%)；TZ 字段为同比%'}
    p = snapshot(f'fin_{code}', out)
    out['snapshot'] = os.path.relpath(p, ROOT)
    return out


# ---------- 巨潮定期报告（财报唯一权威源） ----------
CNINFO = 'https://www.cninfo.com.cn'
CNINFO_STATIC = 'https://static.cninfo.com.cn/'
REPORT_DIR = os.path.join(SNAP, '财报原文')
PERIODIC_RE = re.compile(r'(季度报告|年度报告|半年度报告)')
CN_GAP = re.compile(r'(?<=[\u4e00-\u9fa5])\s+(?=[\u4e00-\u9fa5])')   # 只清理汉字之间的断行/空格
NUM_RE = re.compile(r'-?\d[\d,]*(?:\.\d+)?')                          # 兼容「元/两位小数」与「亿元/整数」
UNIT_RE = re.compile(r'单位[:：]\s*(?:人民币)?\s*(百万元|亿元|万元|元)')

# 别名：不同公司用词不同（移动写「归属于母公司股东的净利润」）
KEY_ITEMS = [
    ('营业收入', ['营业收入']),
    ('归母净利润', ['归属于上市公司股东的净利润', '归属于母公司股东的净利润', '归属于母公司所有者的净利润']),
    ('扣非归母净利润', ['归属于上市公司股东的扣除非经常性损益的净利润',
                        '归属于母公司股东的扣除非经常性损益的净利润',
                        '归属于母公司所有者的扣除非经常性损益的净利润']),
    ('经营现金流净额', ['经营活动产生的现金流量净额']),
    ('基本每股收益', ['基本每股收益']),
    ('加权平均ROE', ['加权平均净资产收益率']),
    ('总资产', ['总资产']),
    ('归母权益', ['归属于上市公司股东的所有者权益', '归属于母公司所有者权益', '归属于母公司股东权益']),
]


def extract_items(text):
    """从财报 PDF 文本抓主要会计数据。

    两个坑（实测）：
      1. PDF 会把"净 利润"断行 → 先清理汉字之间的空白
      2. 单位不统一：部分公司按「元」两位小数，部分按「亿元」整数 → 数字正则两者兼容，并单独报单位
    返回的 numbers 顺序＝报表列顺序（通常 本报告期/同比/年初至今/同比），**必须比对 snippet 再取值**。
    """
    flat = CN_GAP.sub('', text)
    um = UNIT_RE.search(flat)
    unit = um.group(1) if um else '未标注（默认为元）'
    hits = {}
    for label, aliases in KEY_ITEMS:
        for key in aliases:
            i = flat.find(key)
            if i < 0:
                continue
            seg = flat[i:i + 200]
            nums = NUM_RE.findall(seg)
            # 去掉紧邻『（元）』『（%）』这类括号内的单位噪声已由正则在数字层面处理
            hits[label] = {'matched_key': key, 'numbers': nums[:6], 'snippet': seg[:130]}
            break
    return {'unit': unit, 'figures': hits}


def cninfo_org(code6):
    """代码 → orgId。orgId 无规律（如 gshk0000941 / 9900035739），必须查。
    注意：必须用 POST，GET 会被巨潮拒绝。"""
    body = urllib.parse.urlencode({'keyWord': code6, 'maxNum': '10'}).encode()
    req = urllib.request.Request(f'{CNINFO}/new/information/topSearch/query', data=body, headers={
        **UA, 'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
        'Referer': CNINFO + '/', 'Origin': CNINFO, 'X-Requested-With': 'XMLHttpRequest'})
    j = json.loads(urllib.request.urlopen(req, timeout=25).read().decode('utf-8', 'replace'))
    if not j:
        raise RuntimeError(f'巨潮查不到 {code6} 的 orgId')
    return j[0]['orgId'], j[0].get('zwjc', ''), j[0].get('category', '')


def cninfo_anns(code6, org, column, size=30):
    body = urllib.parse.urlencode({
        'pageNum': 1, 'pageSize': size, 'column': column, 'tabName': 'fulltext', 'plate': '',
        'stock': f'{code6},{org}', 'searchkey': '', 'secDate': '', 'tDate': '', 'type': '',
        'isHLtitle': 'true'}).encode()
    req = urllib.request.Request(f'{CNINFO}/new/hisAnnouncement/query', data=body, headers={
        **UA, 'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
        'Referer': f'{CNINFO}/new/commonUrl?url=disclosure/list/notice',
        'Origin': CNINFO, 'X-Requested-With': 'XMLHttpRequest'})
    j = json.loads(urllib.request.urlopen(req, timeout=25).read().decode('utf-8', 'replace'))
    return j.get('announcements') or []


def period_of(title):
    """报告期标签：2026年三季度报告 → 2026Q3"""
    m = re.search(r'(20\d{2})\s*年', title)
    y = m.group(1) if m else '未知'
    if '一季度' in title:
        return y + 'Q1'
    if '三季度' in title:
        return y + 'Q3'
    if '半年度' in title:
        return y + 'H1'
    if '年度报告' in title:
        return y + 'A'
    return y + '?'


def cmd_report(a):
    code6 = norm_code(a.code)[2:]
    org, name, cat = cninfo_org(code6)
    column = 'sse' if code6[0] == '6' else ('szse' if code6[0] in '03' else 'bj')
    items = cninfo_anns(code6, org, column, size=a.ann)
    rows = []
    for x in items:
        title = (x.get('announcementTitle') or '').replace('<em>', '').replace('</em>', '')
        is_p = bool(PERIODIC_RE.search(title))
        if a.periodic_only and not is_p:
            continue
        rows.append({'title': title, 'date': time.strftime('%Y-%m-%d', time.localtime(x['announcementTime'] / 1000)),
                     'adjunct': x.get('adjunctUrl'), 'kb': x.get('adjunctSize'),
                     'periodic': is_p, 'period': period_of(title) if is_p else None})
    periodic = [r for r in rows if r['periodic']]

    out = {'fetched_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
           'source': 'cninfo (巨潮资讯网) — 财报与公告唯一权威源',
           'code': code6, 'name': name, 'orgId': org, 'column': column,
           'announcements': rows, 'periodic_count': len(periodic)}

    if a.download and periodic:
        targets = periodic if a.all_periods else periodic[:1]
        os.makedirs(REPORT_DIR, exist_ok=True)
        downloaded = []
        for t in targets:
            url = CNINFO_STATIC + t['adjunct']
            suffix = '_摘要' if '摘要' in t['title'] else ''
            fname = f"{code6}_{t['period']}{suffix}.pdf"
            fp = os.path.join(REPORT_DIR, fname)
            raw = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read()
            with open(fp, 'wb') as f:
                f.write(raw)
            rec = {'title': t['title'], 'period': t['period'], 'url': url,
                   'file': os.path.relpath(fp, ROOT), 'bytes': len(raw)}
            try:
                from pypdf import PdfReader
                reader = PdfReader(fp)
                text = ''.join((pg.extract_text() or '') for pg in reader.pages)
                rec['pages'] = len(reader.pages)
                rec['chars'] = len(text)
                rec['items'] = extract_items(text)
            except Exception as e:
                rec['extract_err'] = f'{type(e).__name__}: {e}'[:160]
            downloaded.append(rec)
        out['downloaded'] = downloaded
        out['note'] = ('items 内 numbers 顺序＝报表列顺序（三季报通常为 本报告期/同比/年初至报告期末/同比）；'
                       '取值前必须比对 snippet，不得凭位置臆断。')

    p = snapshot(f'report_{code6}', out)
    out['snapshot'] = os.path.relpath(p, ROOT)
    return out


def main():
    ap = argparse.ArgumentParser(description='A股统一取数入口')
    sub = ap.add_subparsers(dest='cmd', required=True)

    q = sub.add_parser('quote', help='实时/收盘报价')
    q.add_argument('--pool', action='store_true', help='取候选池全池（自动从候选池跟踪清单提取代码）')
    q.add_argument('--codes', help='逗号分隔代码，如 510300,601088')
    q.add_argument('--cross', action='store_true', help='腾讯 vs 新浪交叉校验')
    q.set_defaults(func=cmd_quote)

    i = sub.add_parser('index', help='指数 + 商品期货 + 布伦特日K收盘')
    i.set_defaults(func=cmd_index)

    k = sub.add_parser('kline', help='历史日K')
    k.add_argument('code')
    k.add_argument('--n', type=int, default=250)
    k.add_argument('--adj', default='qfq', choices=['qfq', 'hfq', 'raw'])
    k.set_defaults(func=cmd_kline)

    d = sub.add_parser('div', help='分红/除权除息（触发位平移）')
    d.add_argument('code')
    d.add_argument('--n', type=int, default=6)
    d.set_defaults(func=cmd_div)

    f = sub.add_parser('fin', help='财务指标')
    f.add_argument('code')
    f.add_argument('--n', type=int, default=8)
    f.add_argument('--raw', choices=['abstract', 'indicator'], help='akshare 全量指标表')
    f.add_argument('--year', default='2023', help='raw=indicator 时的起始年份')
    f.set_defaults(func=cmd_fin)

    r = sub.add_parser('report', help='巨潮定期报告：定位 / 下载 / 提取（财报唯一权威源）')
    r.add_argument('code')
    r.add_argument('--ann', type=int, default=30, help='列最近 N 条公告')
    r.add_argument('--periodic-only', action='store_true', help='只列定期报告')
    r.add_argument('--download', action='store_true', help='下载最新一期定期报告并提取关键数字')
    r.add_argument('--all-periods', action='store_true', help='配合 --download：下载本次列出的全部定期报告')
    r.set_defaults(func=cmd_report)

    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    out = a.func(a)
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))


if __name__ == '__main__':
    main()
