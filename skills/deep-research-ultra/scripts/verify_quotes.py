"""verify_quotes.py — 引文逐字对账门  [v6.44 新增]

账本与报告里凡是写成『…』的片段，必须能在**抓回的原始材料**里逐字命中；命中不了就非零退出。

为什么要有它：v6.42 实跑第五轮补正文时，我自己写的 11 条"正文逐字"claim 里有 6 处对不上原文——
`Scale (0–3)` 打成 `(0-3)`、`κ = 0.91` 打成 `kappa`、目录项之间自加 ` / `，
最危险的一条是把摘要转述当成正文引文（摘要说 "74.5% view peer review as ineffective"，
正文限定的是"抓不到元数据错误"且分母 n=94）。这类错误人眼扫过去看不出来，只有拿原文比才看得见。

三条固定规则：
- 只按**逐字**判：允许折叠空白（PDF/HTML 抽出来必然带换行与多空格），**不允许**换字符形态；
- fail-closed：没有可比对的原始材料时直接报错退出，不报"通过"——"没查"不等于"查过了没问题"；
  同样地，**没有待查文本**（账本里没有 claim 且没给报告）也报错退出，不许打印"全部命中"；
- 每条 MISS 顺手给出"正文里近似的那串"（按 dash/引号归一后定位），让改的人一眼看出差在哪个字符。

引号即承诺（本 skill 的书面约定）：
- 『…』/「…」/“…” = **逐字引文**，必须命中原始材料，否则本门拦停；
- 〔…〕 = **Lead 自己的措辞**（术语、归纳、检索词），不是引文，两套引号识别都不收它。
  没有这条约定时，把转述加引号会被门一直拦、去掉引号又丢语义，只能靠"另加一句非原文"打补丁。
  实跑一轮账本 67 条 claim 里数出 8 段自造话被写成了『』。

回执说清查了多少（v6.47）：短于 `--min-len`（默认 15）的引号段**不参与判定**，但这对括号承诺的
就是逐字、与长度无关，所以它们会被数进 `unchecked` 并在回执点名——有未对账段时回执不再写
"全部逐字命中"。同一轮实跑里，门点名的是 8 段长引文，人手扫出来的却是 35 段 4–14 字的中文术语
（『支撑性』『已接地所以无造假』），后者从来没被看过一眼。

用法:
  python verify_quotes.py --ledger <ledger_dir> --raw <抓取材料目录或单文件>
                          [--claim-id id[,id...]] [--min-len 15] [--json]
  python verify_quotes.py --report <report.md> --raw <抓取材料目录>
                          # 报告正文里的引文同样要逐字——交付的是报告
  退出码：0 全部逐字命中；1 有 MISS；2 参数/IO 错误（含"没有可比对材料""没有待查文本"）
"""
import argparse
import io
import json
import os
import re
import sys
from pathlib import Path

# 只用于"给建议"，不用于判定命中：判定必须逐字
_SUGGEST_TABLE = str.maketrans({
    '–': '-', '—': '-', '’': "'", '‘': "'", '“': '"', '”': '"',
    '\u00a0': ' ', '　': ' ', '，': ',', '：': ':',
})

# 与 ledger._QUOTE_PATTERNS 同一套括号：判同认为"这是逐字引文"的，对账也必须认为是——
# 两边认得不一样就会出现"一侧说没引文、另一侧说引文没命中"的死锁（v6.44 实跑撞到）。
QUOTE_PATTERNS = (
    re.compile(r'『([^』]{15,})』', re.S),
    re.compile(r'「([^」]{15,})」', re.S),
    re.compile(r'“([^”]{15,})”', re.S),
)

# 同一套括号、但先不管长度：用来数"承诺了逐字、却因为太短而没被对账"的那一段。
# 『』 这对括号的承诺与长度无关，门只看得到长段，就得把"短段没看"说出口。
_BRACKETS = (('『', '』'), ('「', '」'), ('“', '”'))


def quoted_spans(text, floor=2):
    """文本里所有引号段（折叠空白后），不参与判定，只用于统计未对账的那些。"""
    out = []
    for open_, close_ in _BRACKETS:
        pat = re.compile('%s([^%s]{%d,})%s' % (re.escape(open_), re.escape(close_),
                                               floor, re.escape(close_)), re.S)
        for m in pat.finditer(str(text or '')):
            frag = _fold(m.group(1))
            if frag and frag not in out:
                out.append(frag)
    return out


def quoted_fragments(text, min_len=15):
    return [f for f in quoted_spans(text) if len(f) >= min_len]


def _fold(text):
    return re.sub(r'\s+', ' ', text).strip()


def _strip_html(body: str) -> str:
    """HTML → 纯文本（去 script/style/标签+解实体+折空行）。对账用内存规范化。"""
    from html.parser import HTMLParser
    import html as _h

    class _TE(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts = []
            self.skip = 0

        def handle_starttag(self, tag, attrs):
            if tag in ('script', 'style'):
                self.skip += 1

        def handle_endtag(self, tag):
            if tag in ('script', 'style') and self.skip:
                self.skip -= 1

        def handle_data(self, d):
            if not self.skip:
                self.parts.append(d)

    p = _TE()
    p.feed(body)
    text = _h.unescape(chr(10).join(p.parts))
    return re.sub(chr(10) + '{3,}', chr(10), text)


def load_corpus(raw):
    """raw 可以是目录（递归收 *.txt/*.html/*.xml/*.md/*.json）或单个文件。返回 [(路径, 折叠后的正文)]。

    .json 是合法形态：API 视图的原始返回（eutils/OpenAlex/GitHub REST）是实跑里
    常见的存档对象，v6.52 前只收 txt 系导致这类引文永远 MISS（四六级实跑撞上）。
    """
    files = []
    if os.path.isdir(raw):
        for root, _dirs, names in os.walk(raw):
            for n in sorted(names):
                if n.lower().endswith(('.txt', '.html', '.xml', '.md', '.json')):
                    files.append(os.path.join(root, n))
    elif os.path.isfile(raw):
        files = [raw]
    corpus = []
    for path in files:
        try:
            body = io.open(path, encoding='utf-8', errors='replace').read()
        except OSError:
            continue
        # v6.117：HTML 形态存档在读取时内存规范化（去 script/style/标签+解实体）。
        # R1/R2/R3 三轮实跑反复撞到：子 Agent 引文来自渲染文本、raw 存的是 curl
        # HTML 壳——跨形态比对必然假 MISS。这里内存规范化用于对账（命中判定），
        # 不改写存档文件本身（原始形态保留；想落盘规范化见 --normalize-raw）。
        if re.search(r'<(html|div|body|table|p)[\s>]', body[:4000], re.I):
            body = _strip_html(body)
        body = _fold(body)
        if body:
            corpus.append((path, body))
    return corpus


def _suggest(fragment, corpus):
    """按字符形态归一后定位，返回正文里那一段的**原始**写法（供改错对照）。"""
    want = _fold(fragment).translate(_SUGGEST_TABLE).lower()
    head = want[:min(30, len(want))]
    for _path, body in corpus:
        norm = body.translate(_SUGGEST_TABLE).lower()
        i = norm.find(head)
        while i != -1:
            seg = body[i:i + len(fragment) + 30]
            if _fold(seg).translate(_SUGGEST_TABLE).lower().strip(' .,;')[:len(want)] == want:
                return _fold(seg)[:len(fragment) + 20]
            i = norm.find(head, i + 1)
    return ''


_ELLIPSIS_RE = re.compile(r'…+|\.{3,}|。{2,}')


def _ellipsis_segments(frag, corpus):
    """引文内嵌省略号时逐段报告命中情况——实跑最高频的 MISS 形态
    （摘抄时在『』里加省略号，整段当然对不上，但两段各自都在 raw 里）。

    没有省略号返回 None；有省略号返回 [{'part','hit','file'}, ...]。
    """
    parts = [p for p in _ELLIPSIS_RE.split(frag) if len(_fold(p)) >= 6]
    if len(parts) < 2:
        return None
    segs = []
    for p in parts:
        pn = _fold(p)
        hit = next((_path for _path, body in corpus if pn in body), None)
        segs.append({'part': pn[:40], 'hit': hit is not None,
                     'file': os.path.basename(hit) if hit else ''})
    return segs


def iter_claim_texts(ledger_dir, claim_ids=None):
    path = os.path.join(ledger_dir, 'ledger.jsonl')
    wanted = set(claim_ids or [])
    if not os.path.exists(path):
        return
    for line in io.open(path, encoding='utf-8'):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get('type') != 'claim':
            continue
        if wanted and rec.get('id') not in wanted:
            continue
        yield rec.get('id') or '(无 id)', rec.get('text') or ''


def iter_report_texts(report):
    """报告正文逐行产出 (定位标签, 文本)。report 可以是路径，也可以是 (标签, 全文)。

    交付物是报告而不是账本：账本改对了、报告里还留着旧写法，是这一轮实跑数出来的
    （账本 83/83 全过，报告正文却有 45 段对不上抓取材料）。所以门必须量到真正交出去的那份文本。
    给路径才能报到行号；validate_report 手上只有正文，就按 (标签, 全文) 传进来。
    """
    if isinstance(report, tuple):
        label, text = report
        for n, line in enumerate(str(text).splitlines(), 1):
            yield '%s:%d' % (label, n), line
        return
    text = io.open(report, encoding='utf-8', errors='replace').read()
    name = os.path.basename(report)
    for n, line in enumerate(text.splitlines(), 1):
        yield '%s:%d' % (name, n), line


def collect_sources(ledger_dir=None, report=None, claim_ids=None):
    """待查文本 = 账本 claim（可选）+ 报告正文（可选）；两边都不给就没有东西可对账。"""
    out = []
    if ledger_dir:
        out += list(iter_claim_texts(ledger_dir, claim_ids))
    if report:
        out += list(iter_report_texts(report))
    return out


# ---------------------------------------------------------------------------
# v6.158.12（外部评审 P0-3）：引文必须对到「该 claim 声明的来源」上
# ---------------------------------------------------------------------------
# 旧判据：这段引文是否出现在整个 raw 语料里的**某份**文件？（任一份都算）
# 那验证的是「语料里有」，不是「该 claim 声明的来源里有」——未关联的另一个
# 页面里有这句话，也能替声明来源把缺口补上。
# 现在：账本里挂了 source 的 claim，引文只认那些能绑定到其来源的 raw 文件；
# 有来源却一个 raw 文件都绑不上 → fail-closed（不能拿未关联材料补足）。


def _flat(text: str) -> str:
    """去掉全部空白（sha / 子串比对用同一把尺：空白排版不影响判同）。"""
    return re.sub(r'\s+', '', text or '')


def _content_sha(body: str) -> str:
    """与 `ledger.add_source` 的 content_sha256 同法：sha256(去空白后的正文)。"""
    import hashlib
    return hashlib.sha256(_flat(body).encode('utf-8')).hexdigest()


def _corpus_index(corpus):
    """[(path, folded_body)] → {path: {'body', 'flat', 'sha'}}。"""
    out = {}
    for path, body in corpus:
        out[path] = {'body': body, 'flat': _flat(body), 'sha': _content_sha(body)}
    return out


def _source_hints(src):
    """一条 ledger source 在 raw 语料里认亲的线索（强→弱）：sha / 正文节选 / title。

    正文节选优先 `content_head`（add_source 写的 400 字指纹），老记录/手工记录
    只有 `content` 也认（同一条正文，换个字段名而已）。
    """
    hints = {}
    sha = str(src.get('content_sha256') or '').strip()
    if sha:
        hints['sha'] = sha
    head = _flat(str(src.get('content_head') or src.get('content') or ''))
    if len(head) >= 24:
        hints['head'] = head[:400]
    title = _flat(str(src.get('title') or ''))
    if len(title) >= 6:
        hints['title'] = title
    return hints


def _ledger_records_by_claim(ledger_dir, rectype):
    """读 ledger.jsonl 里指定 type 的记录按 claim_id 分组。读不动 → None（退回旧行为）。"""
    if not ledger_dir:
        return None
    path = os.path.join(str(ledger_dir), 'ledger.jsonl')
    if not os.path.exists(path):
        return None
    out = {}
    try:
        with io.open(path, encoding='utf-8', errors='replace') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get('type') != rectype:
                    continue
                cid = str(rec.get('claim_id') or '')
                if cid:
                    out.setdefault(cid, []).append(rec)
    except OSError:
        return None
    return out


def _ledger_sources_by_claim(ledger_dir):
    """账本里的 source 记录按 claim_id 分组。"""
    return _ledger_records_by_claim(ledger_dir, 'source')


def _ledger_supports_by_claim(ledger_dir):
    """账本里的 support 记录按 claim_id 分组（v6.158.15：claim→source→quote→span）。"""
    return _ledger_records_by_claim(ledger_dir, 'support')


def bind_sources_to_corpus(ledger_dir, corpus):
    """claim_id → 能绑定到它声明来源的 raw 文件路径集合。

    - 只收**账本里确有 source 记录**的 claim；
    - 绑上 ≥1 个文件 → 这个 claim 的引文只认这些文件；
    - 有 source 记录却一个都绑不上 → 空集（fail-closed：不能拿未关联材料补足）；
    - 账本里没这个 claim 的 source → 不在返回表里（调用方按旧行为查全语料）。

    v6.158.15：support 记录（claim→source→quote→span）的 `raw_ref` 也认——
    那是登记时写死的归档名（按 basename 对到 corpus 文件）。有了它，来源没带
    `content`/`content_head` 的 claim 也能把引文绑到具体 raw 文件上。
    """
    by_claim = _ledger_sources_by_claim(ledger_dir)
    if not by_claim:
        return {}
    index = _corpus_index(corpus)
    out = {}
    for cid, srcs in by_claim.items():
        paths = set()
        for s in srcs:
            hints = _source_hints(s)
            if not hints:
                continue
            for p, meta in index.items():
                if ('sha' in hints and hints['sha'] == meta['sha']) \
                        or ('head' in hints and hints['head'] in meta['flat']) \
                        or ('title' in hints and hints['title'] in meta['flat']):
                    paths.add(p)
        out[cid] = paths
    by_base = {}
    for p in index:
        by_base.setdefault(os.path.basename(str(p).replace('\\', '/')), []).append(p)
    for cid, sups in (_ledger_supports_by_claim(ledger_dir) or {}).items():
        if cid not in out:
            continue
        for sp in sups:
            ref = str(sp.get('raw_ref') or '').strip()
            if not ref:
                continue
            base = os.path.basename(ref.replace('\\', '/'))
            for p in by_base.get(base, []):
                out[cid].add(p)
    return out


def check_quotes(ledger_dir, raw, claim_ids=None, min_len=15, report=None,
                 max_len=1200):
    corpus = load_corpus(raw)
    if not corpus:
        return {'checked': 0, 'misses': [], 'corpus_files': 0, 'sources': 0, 'unchecked': [],
                'overlong': [], 'unbound_claims': [],
                'error': '没有可比对的原始材料（%s 下没有非空的 txt/html/xml/md/json）——'
                         '引文对账需要抓回的正文或页面存档，缺它无法判定，不能当作通过' % raw}
    sources = collect_sources(ledger_dir, report, claim_ids)
    if not sources:
        return {'checked': 0, 'misses': [], 'corpus_files': len(corpus), 'sources': 0,
                'unchecked': [], 'overlong': [], 'unbound_claims': [],
                'error': '没有待查文本：--ledger 指向的账本里没有 claim，也没给 --report'
                         '——"没东西可查"不等于"查过了没问题"，不能报通过'}
    # v6.158.12：账本里挂了 source 的 claim，引文只认能绑定到其来源的 raw 文件
    bound = bind_sources_to_corpus(ledger_dir, corpus) if ledger_dir else {}
    unbound_claims = sorted(cid for cid, paths in bound.items() if not paths)
    checked = 0
    misses = []
    unchecked = []
    overlong = []
    for where, text in sources:
        bound_paths = bound.get(where) if where in bound else None
        for frag in quoted_spans(text):
            if len(frag) < min_len and frag not in unchecked:
                unchecked.append(frag)
        for frag in quoted_fragments(text, min_len):
            frag = _fold(frag)
            if len(frag) < min_len:
                continue
            checked += 1
            # L2 结构化隔离：引文是证据引用不是原文搬运，超长意味着整页内容
            # 在往上下文/账本里灌——只告警不阻断（截断建议 ≤1200 字）
            if len(frag) > max_len and frag not in overlong:
                overlong.append(frag)
            if bound_paths is None:
                # 没声明来源（或报告行）：旧口径——全语料任一命中即可
                if any(frag in body for _p, body in corpus):
                    continue
            elif bound_paths:
                if any(frag in body for p, body in corpus if p in bound_paths):
                    continue
            # 落到这里是 MISS：要么哪儿都没有，要么只在未关联的文件里有
            miss = {'where': where, 'fragment': frag,
                    'suggest': _suggest(frag, corpus),
                    'segments': _ellipsis_segments(frag, corpus)}
            if bound_paths is not None:
                miss['bound'] = ('source_unbound' if not bound_paths
                                 else 'not_in_declared_source')
                miss['seen_elsewhere'] = any(frag in body for _p, body in corpus)
            misses.append(miss)
    return {'checked': checked, 'misses': misses, 'corpus_files': len(corpus),
            'sources': len(sources), 'unchecked': unchecked, 'error': None,
            'overlong': overlong, 'unbound_claims': unbound_claims}


def _demote_in(text: str, miss_folds, note: str):
    """统一游标推进：命中降级名单的引文段原位改〔〕，其余原样——不吞任何文本。

    v6.130：与主对账 QUOTE_PATTERNS 同口径认三种引号形态（『』/「」/“”）——
    此前只认『』，子 Agent 用「」/“”提取时 MISS 段降级不到（R5 基准实证：
    12 段被迫 Lead 手动走 set-status --text）。
    """
    pat = re.compile(r'『([^』]*)』|「([^」]*)」|“([^”]*)”', re.S)
    out, n, i = [], 0, 0
    for m in pat.finditer(text):
        body = next(g for g in m.groups() if g is not None)
        out.append(text[i:m.start()])
        if _fold(body) in miss_folds:
            out.append('〔' + body + '——' + note + '〕')
            n += 1
        else:
            out.append(m.group(0))
        i = m.end()
    out.append(text[i:])
    return ''.join(out), n


def _demote_misses(ledger_dir, report_path, misses):
    """--demote：把 MISS 段在账本与报告里原位降级为〔〕，并写留痕。

    v6.114：首轮/二轮基准实跑里 Lead 手写降级脚本两次翻车（正则替换吞游标、
    命中段之间整段文本被丢，账本被迫从分片重建）——把这件事收进 skill 自己的
    代码：折叠形态比对定位、统一游标、逐处留痕。
    """
    note = '存档通道错配，待补档'
    miss_folds = set()
    for m in misses:
        miss_folds.add(m['fragment'])
        if m.get('suggest'):
            miss_folds.add(m['suggest'])
    n_led = n_rep = 0
    if ledger_dir:
        p = Path(ledger_dir) / 'ledger.jsonl'
        out = []
        for ln in p.read_text(encoding='utf-8').splitlines():
            if not ln.strip():
                out.append(ln); continue
            try:
                e = json.loads(ln)
            except Exception:
                out.append(ln); continue
            if e.get('type') == 'claim':
                t2, k = _demote_in(e.get('text', ''), miss_folds, note)
                if k:
                    n_led += k
                    e['text'] = t2
                    e['scope'] = (e.get('scope') or '') +                         '; 部分引文降级〔〕（--demote：存档通道错配）'
                    out.append(json.dumps(e, ensure_ascii=False))
                    continue
            out.append(ln)
        p.write_text(chr(10).join(out) + chr(10), encoding='utf-8')
        with (Path(ledger_dir) / 'ops-regrade.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps({'file': 'raw/*', 'marker': '(无 canary)',
                                'quoted': 'verify_quotes --demote 降级 %d 段' % n_led,
                                'action': '降级〔〕并留痕（存档通道错配）'},
                               ensure_ascii=False) + chr(10))
    if report_path:
        rp = Path(report_path)
        t2, n_rep = _demote_in(rp.read_text(encoding='utf-8'), miss_folds, note)
        rp.write_text(t2, encoding='utf-8')
    return n_led, n_rep


def main(argv=None):
    # Windows GBK 控制台直跑必崩（审计 R2 实测 UnicodeEncodeError: [OK]）——
    # 与 skeleton.py 的 force_utf8 同理，本脚本自带 UTF-8 再配置
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, 'reconfigure'):
            try:
                _s.reconfigure(encoding='utf-8')
            except Exception:
                pass
    ap = argparse.ArgumentParser(prog='verify_quotes.py', description=__doc__.split('\n')[0])
    ap.add_argument('--ledger', default='', help='账本目录（里面有 ledger.jsonl）；与 --report 至少给一个')
    ap.add_argument('--report', default='', help='报告 markdown 文件——交付的是报告，正文引文同样要逐字')
    ap.add_argument('--raw', required=True, help='抓取材料目录或单文件')
    ap.add_argument('--claim-id', default='', help='只查这几条 claim（逗号分隔）')
    ap.add_argument('--min-len', type=int, default=15, help='参与对账的最短引文字数')
    ap.add_argument('--max-len', type=int, default=1200,
                    help='单段引文长度上限（L2 建议 ≤1200 字，超出告警不阻断）')
    ap.add_argument('--json', action='store_true', help='机器可读输出')
    ap.add_argument('--demote', action='store_true',
                    help='把 MISS 段（『』/「」/“”三种形态）在账本与报告里原位降级为〔〕并留痕'
                         '（--demote 后自动复核；防手写降级脚本再犯游标错）。降级产物〔X——存档通道错配，'
                         '待补档〕与 Lead 转述口径〔X〕语义不同：前者补档后可移除标记升 verified，后者是终态')
    args = ap.parse_args(argv)

    if not args.ledger and not args.report:
        print('既没有 --ledger 也没有 --report：没有任何待查文本，不能报通过', file=sys.stderr)
        return 2
    if args.ledger and not os.path.isdir(args.ledger):
        print('账本目录不存在：%s' % args.ledger, file=sys.stderr)
        return 2
    if args.report and not os.path.isfile(args.report):
        print('报告文件不存在：%s' % args.report, file=sys.stderr)
        return 2
    res = check_quotes(args.ledger or None, args.raw,
                       [c.strip() for c in args.claim_id.split(',') if c.strip()],
                       args.min_len, report=args.report or None, max_len=args.max_len)
    if getattr(args, 'demote', False) and res.get('misses'):
        n_led, n_rep = _demote_misses(args.ledger or None, args.report or None,
                                      res['misses'])
        print('降级完成：账本 %d 段、报告 %d 段 『』→〔——存档通道错配，待补档〕'
              % (n_led, n_rep))
        res = check_quotes(args.ledger or None, args.raw,
                           [c.strip() for c in args.claim_id.split(',') if c.strip()],
                           args.min_len, report=args.report or None,
                           max_len=args.max_len)
        print('复核：%d 段对账，剩余 MISS %d 处'
              % (res['checked'], len(res['misses'])), file=sys.stderr)
        return 0 if not res['misses'] else 1
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res['error']:
            print('[ERROR] ' + res['error'], file=sys.stderr)
            return 2
        print('语料 %d 份，待查文本 %d 处，对账引文 %d 段'
              % (res['corpus_files'], res['sources'], res['checked']))
        for m in res['misses']:
            print('MISS [%s] 『%s』' % (m['where'], m['fragment'][:80]), file=sys.stderr)
            if m['suggest']:
                print('      正文写法 『%s』' % m['suggest'][:80], file=sys.stderr)
            if m.get('segments'):
                marks = ' / '.join(
                    '%s『%s』' % ('命中' if s['hit'] else '未命中', s['part'][:30])
                    for s in m['segments'])
                print('      省略号分段：' + marks, file=sys.stderr)
                print('      （引文内嵌省略号：整段对不上，但各段可能各自命中——'
                      '改成连续片段或把衔接处交给〔〕）', file=sys.stderr)
        if res['misses']:
            print('共 %d 处标着逐字的引文与原始材料对不上——按原文逐字改写，自造口径改用〔〕'
                  '（『「“ 是逐字标记）' % len(res['misses']), file=sys.stderr)
            return 1
        if res.get('overlong'):
            print(f'[WARN] {len(res["overlong"])} 段引文超过 {args.max_len} 字'
                  f'（L2 结构化隔离建议 ≤1200 字）：整页原文整段进账本只会扩大注入面——'
                  '截取最关键的部分，全文留在 raw 存档', file=sys.stderr)
        if res['unchecked']:
            print('另有未对账 %d 段：短于 %d 字的『「“段不参与逐字判定，'
                  '但这对括号承诺的就是逐字——自造口径请改写为〔〕'
                  % (len(res['unchecked']), args.min_len))
            print('      例：%s' % '、'.join('『%s』' % f[:20] for f in res['unchecked'][:6]))
            print('[OK] 已对账的 %d 段逐字命中（短段未判，不算已核）' % res['checked'])
        else:
            print('[OK] 全部逐字命中')
    return 1 if res['misses'] else 0


if __name__ == '__main__':
    sys.exit(main())
