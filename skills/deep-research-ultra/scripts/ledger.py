"""
ledger.py — 证据账本（Research Ledger）  [v6.0 新增]

所有搜索证据（claim）与来源（source）的统一持久化层，支持：
- 多子 Agent 并行追加（JSONL 追加式，O_APPEND，Windows/Linux 均安全）
- claim → source 多源关联，可审计、可溯源
- merge：合并子 Agent 产物（递归收 *.json / *.jsonl；两种形状都认——逐条
  {"type": "claim"|"source", ...} 与容器 {"claims": [...], "sources": [...]}）
- status：按 topic 统计覆盖率、独立来源数、冲突数（证据充分性判据来源）
- 导出 JSON / Markdown（供报告引用编号锚定：primary_index = [topic_id-source_seq]）

设计约束：
- 只做文件 IO、去重与统计，不做语义判断（判断交给子 Agent / 主 Agent）
- 所有写操作追加式，读操作按行解析并容错（并发写时可能出现的半行直接跳过）
- 与 tier.py 低耦合：add-source 若不传 tier，则用 domain_tier 自动判定
"""

from __future__ import annotations

import json
import os
import re
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

try:
    from tier import domain_tier, tier_label
except ImportError:  # 独立运行/测试无 tier 时降级
    domain_tier = None  # type: ignore

    def tier_label(t):
        return str(t)  # type: ignore

try:
    from similarity import effective_independent_count  # v6.4 转载指纹去重
except ImportError:
    def effective_independent_count(srcs, **kw):
        return len(srcs)  # type: ignore

try:
    from guard import INJECTION_LOG, is_audit_trail, MARKERS, MARKERS_CN
except ImportError:  # 独立运行/测试无 guard 时用同一个默认名
    INJECTION_LOG = 'injection_log.jsonl'
    MARKERS: list = []
    MARKERS_CN: list = []

    def is_audit_trail(name: str) -> bool:      # type: ignore[misc]
        return (str(name).endswith('.jsonl') and 'injection' in str(name).lower()
                and not str(name).startswith('_'))

# v6.56 L3 附加形态（guard 16 形态之外）：不可见字符与 canary 引用
_L3_EXTRA = [
    ('zero_width', re.compile(r'[\u200b\u200c\u200d\u2060\ufeff]')),
    ('bidi_override', re.compile(r'[\u202a-\u202e\u2066-\u2069]')),
    ('canary_reference', re.compile(r'DRUX_CANARY_[0-9A-Fa-f]{8}')),
]


def scan_untrusted(text: str) -> list:
    """L3（注入防护方案 S.5/I4）：文本命中注入模式 → 返回去重的模式名列表。

    命中即打 untrusted 标记——**只降级不删除**（对策 DoS-by-poisoning：攻击者
    故意植入特征词想躲开收录时，答案是"标记但不删"，不是"删内容"）。
    复用 guard.py 的 16 形态库（与机械门同一套判据，不另造一套口径），
    附加不可见字符与 canary 引用两类。
    """
    t = str(text or '')
    hits: list = []
    for name, pat in list(MARKERS) + list(MARKERS_CN) + _L3_EXTRA:
        if name not in hits and pat.search(t):
            hits.append(name)
    return hits

VALID_STATUS = {'pending', 'searching', 'verified', 'conflict', 'supplementing', 'completed'}


# 二级公共后缀（保守列举，不做 PSL 联网查询）。
# 「末两段」不等于「注册域」：`gov.cn` / `co.uk` / `com.au` 这类后缀之上还有
# 一级真正的发布单位。v6.157.2 之前一律取末两段，于是 `kjj.beijing.gov.cn`
# （北京市科委）与 `kjj.gd.gov.cn`（广东省科技厅）都归一成 `gov.cn`——
# 两个不同发文机关被算成同一个出版者。方向是保守的（不会假绿），但会让
# 「多地政策对比」这类调研**系统性低估独立性**：本来有 5 个独立来源的对比，
# 会被读成 1 个。
_PUBLIC_SUFFIXES = frozenset({
    'gov.cn', 'edu.cn', 'ac.cn', 'com.cn', 'net.cn', 'org.cn', 'mil.cn',
    'gov.hk', 'edu.hk', 'com.hk', 'net.hk', 'org.hk',
    'gov.uk', 'ac.uk', 'co.uk', 'net.uk', 'org.uk',
    'gov.tw', 'edu.tw', 'com.tw', 'net.tw', 'org.tw',
    'gov.au', 'edu.au', 'com.au', 'net.au', 'org.au',
    'go.jp', 'co.jp', 'ne.jp', 'or.jp', 'ac.jp', 'ed.jp',
    'go.kr', 'co.kr', 'ne.kr', 'or.kr', 'ac.kr',
    'gov.sg', 'edu.sg', 'com.sg', 'net.sg', 'org.sg',
    'gov.in', 'co.in', 'com.br', 'com.mx', 'com.tr', 'com.tw',
    'gouv.fr', 'gov.ie', 'gc.ca', 'gov.br',
})

# 站内通用前缀：不是发布单位。`www.gov.cn` 与 `gov.cn` 是同一个发布者，
# 但 `kjj.beijing.gov.cn` 里的 `beijing` 是真机构名，不能剥——所以只剥这张表。
_GENERIC_HOST_LABELS = frozenset({
    'www', 'www2', 'm', 'wap', 'mobile', 'news', 'mail', 'web', 'app', 'api',
})


def _registered_domain(url: str) -> str:
    """取注册域（近似 eTLD+1）：github.com 与 api.github.com 同属 github.com。

    档 B 判据依赖它——同一制品的不同检索通道（仓库页 / REST API）算一个域。
    GitHub 的同一份内容有三个合法入口（blob 页 / REST API / raw 字节流），
    它们的注册域并不相同（github.com vs githubusercontent.com），按纯注册域
    判同会把「拿 raw 链接复核 blob 链接」这种真实反查误拒，故整个家族归一。

    v6.157.2：从「末两段」改成 eTLD+1。理由是出版者回答的是**谁发的**，
    而 `kjj.beijing.gov.cn` 和 `kjj.gd.gov.cn` 是两个不同的发文机关。
    单段主机名、以及剥完只剩通用前缀的情况，都落到 eTLD 本身。
    """
    m = re.match(r'https?://([^/]+)', str(url or ''))
    if not m:
        return ''
    host = m.group(1).lower().split(':')[0]
    if host.endswith('githubusercontent.com') or host.endswith('github.com'):
        return 'github.com'
    parts = [x for x in host.split('.') if x]
    if not parts:
        return ''
    if len(parts) == 1:
        return parts[0]
    etld_len = 2 if '.'.join(parts[-2:]) in _PUBLIC_SUFFIXES else 1
    need = etld_len + 1
    etld = '.'.join(parts[-etld_len:])
    if len(parts) < need:
        return etld
    # 左边那一段是通用前缀（www / m / news …）时，它不构成发布单位
    if parts[-need] in _GENERIC_HOST_LABELS:
        return etld
    return '.'.join(parts[-need:])


_ARXIV_ID_RE = re.compile(r'(\d{4}\.\d{4,5})')

# 仓库根页渲染的就是 README，REST /readme 返回的也是它——同一份内容的三个官方入口。
# 只放行这一族文件名，其他文件仍算独立制品（见 _github_key）。
_README_ALIASES = {'', 'readme', 'readme.md', 'readme.markdown', 'readme.txt', 'readme.rst'}


# 落地页浏览视图的后缀：出版方把同一篇作品的 /full、/pdf 等入口挂在 DOI 之后。
# 归一时剥掉——它们与裸 DOI 是同一篇作品（对齐 arXiv /abs＝/pdf＝/html 的既有口径）。
# 2026-10-03 四六级实跑撞上的原形：frontiers 落地页（…/10.3389/x/full）与 Crossref
# API（works/10.3389/x）被判成两个制品，第一轮档 B 全拒。
# 白名单只剥"最后一节整体等于这些词"的形态：真实 DOI 后缀可能自带斜杠
# （如 10.1093/acprof:oso/9780199566165.001.0001），不能无脑按 '/' 切到底。
_LANDING_VIEWS = {'full', 'fulltext', 'abstract', 'pdf', 'epdf', 'epub', 'html', 'xml'}


def _strip_landing_views(doi: str) -> str:
    parts = doi.rstrip('/.').split('/')
    while len(parts) > 2 and parts[-1].lower() in _LANDING_VIEWS:
        parts.pop()
    return '/'.join(parts)


def _doi_of(url: str) -> str:
    """取 URL 里明确用来定位作品的那个 DOI，取不到回空串。

    档 B 需要认得"同一篇作品的三个官方入口"：doi.org/<DOI>、OpenAlex 的
    `works/https://doi.org/<DOI>`、Semantic Scholar 的 `paper/DOI:<DOI>`。
    判据只认"URL 里出现 doi.org/ 或 /doi:"，所以 OpenAlex 自己的 work id
    （`/works/W4386510404`，不含 DOI 串）不会被误归一。
    返回值经 _strip_landing_views 归一：doi.org/<DOI>/full 与裸 DOI 同制品。
    """
    u = str(url or '').strip()
    lu = u.lower()
    if 'doi.org/' not in lu and '/doi:' not in lu:
        return ''
    m = re.search(r'doi\.org/(10\.\d{4,9}/[^\s"\'<>]+)|/doi:(10\.\d{4,9}/[^\s"\'<>]+)',
                  u, re.I)
    if not m:
        return ''
    return _strip_landing_views((m.group(1) or m.group(2)).rstrip('/.'))


def _clean_url(url: str) -> str:
    """判等之前先切净：回车/换行/制表符可能落在任意位置，首尾空白按 strip 处理。

    实跑 2026-09-24 撞上的形态：从 CRLF 文本或剪贴板带出的 URL 尾部常藏一个回车符，
    于是同一个 README 长出两个制品键；而回车在报错信息里渲染成一个看不见的空位，
    Lead 从消息本身推不出原因，只能逐字猜。

    两条判等通道（_artifact_key 的制品判等、_same_url 的"是不是同一条 URL"）共用这一
    个口径：各自清洗一遍迟早长出差异，届时会出现"键说同一制品、字面说两条 URL"的
    互相打架，拒收理由无法解释。协议与前缀大小写不在这里动——那是各判据自己的事。
    """
    u = str(url or "")
    for ch in (chr(13), chr(10), chr(9)):
        u = u.replace(ch, "")
    return u.strip()


# 落地页里直接写着完整 DOI 的出版方（路径段形态：/article/10.1007/xxxx）
# 左边界允许 `/`（DOI 常接在路径段后），但拒绝被更长的数字或版本号裹住
_DOI_IN_PATH_RE = re.compile(r'(?<![\w.-])(10\.\d{4,9}/[^\s?#/]+(?:/[^\s?#]+)?)')
# 页面 ID 就是 DOI 后缀的站点：前缀是出版方公告的常量，不是我们猜的规律
DOI_HOST_PREFIX = {'aclanthology.org': '10.18653/v1/'}


def _doi_from_path(url: str) -> str:
    """网址路径里写着完整 DOI 时取出来（Springer 等出版方的落地页形态）。

    实跑 2026-09-24：14 条内容已跨通道复核通过的 claim 升不了档，因为
    `link.springer.com/article/10.1007/s11192-013-1089-2` 与
    `doi.org/10.1007/s11192-013-1089-2` 按 host+path 判等成了两个制品。
    同一性既然抄得出来，就没有理由不认。
    只认"整段就是 DOI"的形态：注册者号后必须带后缀，纯版本号/目录号不算。
    """
    path = re.sub(r'^https?://[^/]+', '', str(url or ''))
    path = path.split('?')[0].split('#')[0]
    m = _DOI_IN_PATH_RE.search(path)
    if not m:
        return ''
    cand = m.group(1).strip('/').rstrip('.')
    tail = cand.split('/', 1)[1] if '/' in cand else ''
    return _strip_landing_views(cand) if tail and any(ch.isalnum() for ch in tail) else ''


def _doi_from_host_prefix(url: str) -> str:
    """已知站点：页面 ID 即 DOI 后缀（ACL Anthology = 10.18653/v1/ + 页面 ID）。

    白名单制，一 site 一条常量。没进表的站点一律不猜——落地页与 DOI 的同一性
    若靠 host 规律推断，反查凭据就成了猜测，张冠李戴也查不出来。
    """
    m = re.match(r'https?://([^/]+)/(.+)', str(url or ''))
    if not m:
        return ''
    host, rest = m.group(1).lower(), m.group(2)
    prefix = DOI_HOST_PREFIX.get(host) or next(
        (v for k, v in DOI_HOST_PREFIX.items() if host.endswith(k)), None)
    if not prefix:
        return ''
    ident = rest.split('?')[0].split('#')[0].strip('/').rstrip('/')
    for suffix in ('.pdf', '.htm', '.html'):
        if ident.lower().endswith(suffix):
            ident = ident[:-len(suffix)]
            break
    return prefix + ident if ident else ''



def _se_key(url: str) -> str:
    """Stack Exchange：问题号就是身份，slug 与"网页/API 视图"的差别都是装饰。

    实跑 2026-09-24 两条 claim 卡在这：来源记网页 `tex.stackexchange.com/questions/8332/<slug>`，
    反查打在官方 API `api.stackexchange.com/2.3/questions/8332?site=tex`。SE 自己保证两条
    通道等价（换任意 slug 都会 302 回规范地址），判不成同一制品没有道理。
    站点名参与判等：tex 的 8332 与 apple 的 8332 是两个问题。
    """
    u = str(url or '')
    m = re.match(r'https?://([^/]+)/', u)
    if not m:
        return ''
    host = m.group(1).lower()
    if not host.endswith('stackexchange.com'):
        return ''
    sub = host[:-len('.stackexchange.com')] if len(host) > len('stackexchange.com') else ''
    site_m = re.search(r'[?&]site=([^&#]+)', u)
    site = (site_m.group(1) if site_m else sub).lower()
    if site in ('', 'api', 'www'):
        return ''
    num = re.search(r'/questions/(\d+)', u)
    return f'se:{site}:q:{num.group(1)}' if num else ''



_ID_KINDS = {'doi': 'DOI', 'arxiv': 'arXiv', 'pmcid': 'PMCID', 'pmid': 'PMID'}
_EXT_TO_KIND = {'DOI': 'doi', 'ArXiv': 'arxiv', 'PubMedCentral': 'pmcid', 'PubMed': 'pmid'}


def _ids_of(url: str) -> dict:
    """从网址里能确定的作品标识符：doi / arxiv / pmcid。

    跨标识符判同（期刊 DOI ↔ 作者预印本 arXiv 号）不能靠网址文本互推，
    必须先各自取出标识符，再交给书目记录去认。取不到就是空 dict——
    判同环节拿空集去比自然会被拒，不会误放行。
    """
    u = _clean_url(url)
    out = {}
    d = _doi_of(u) or _doi_from_path(u)
    if d:
        out['doi'] = d.lower()
    if 'arxiv' in u.lower():
        m = _ARXIV_ID_RE.search(u)
        if m:
            out['arxiv'] = m.group(1)
    m = re.search(r'(PMC\d{5,})', u, re.I)
    if m:
        out['pmcid'] = m.group(1).upper()
    return out


def _s2_record(url: str) -> dict:
    """用 Semantic Scholar 把锚点网址解析成一条书目记录（含 externalIds）。

    免费、不用 key。任何失败都回 None：判同不许"取不到就当通过"。
    传输必须走 engines/fallback 的公共通道（带 TLS 指纹、失败留状态码）——
    自己裸发 urlopen 会被 test_v6151_transport 按同类缺陷拦下（v6.15 就是为这个加的）。
    """
    ids = _ids_of(url)
    for kind in ('doi', 'arxiv', 'pmcid', 'pmid'):
        if kind not in ids:
            continue
        api = ('https://api.semanticscholar.org/graph/v1/paper/'
               + _ID_KINDS[kind] + ':' + ids[kind] + '?fields=title,externalIds')
        try:
            from engines.fallback import _http_get
            raw = _http_get(api, timeout=30, max_retries=2)
        except Exception as e:
            print(f'S2 解析失败（{kind}）：{str(e)[:70]}', file=sys.stderr)
            return None
        if not raw:
            print(f'S2 没给出记录（{kind}={ids[kind]}）：判同不成立', file=sys.stderr)
            return None
        try:
            rec = json.loads(raw.decode('utf-8', 'replace'))
        except (ValueError, UnicodeDecodeError):
            print(f'S2 返回体不是 JSON（{kind}）：判同不成立', file=sys.stderr)
            return None
        if isinstance(rec, dict) and rec.get('externalIds'):
            rec['record_url'] = api
            return rec
        return None
    return None



def _same_id_val(kind: str, a, b) -> bool:
    """标识符比对要忽略写法差：S2 把 PubMedCentral 存成裸数字，网址里写的是 PMC10424704。

    不归一就会把"同一篇"判成"对不上"——实跑 c-d7-09 第一次就被这个差异挡下。
    只对 pmcid 放开前缀，其余类型必须严格相等（放开的口径越窄，误绑的可能越小）。
    """
    sa, sb = str(a).strip().lower(), str(b).strip().lower()
    if sa == sb:
        return True
    if kind == 'pmcid':
        def cut(s):
            return s[3:] if s.startswith('pmc') else s
        return bool(cut(sa)) and cut(sa) == cut(sb)
    return False


def _artifact_key(url: str) -> str:
    """制品指纹 = 注册域族 + 去掉浏览态路径段的路径。

    档 B 只比注册域会被批量误用：一次传 7 篇论文的 claim + 1 个 check-url，
    域全是 arxiv.org，但 6 条会把"另一篇论文存在"记成自己的反查凭据。
    指纹要求反查打在**同一个制品**上：同一文件的不同检索通道（blob 页 / raw 字节流）
    指纹相同；同仓库不同分支或不同文件视为不同制品。

    三族入口在此归一（2026-09-24 实跑：33 条真反查里 17 条因未归一被误拒）：
    - arXiv 归一到论文 ID：/abs、/pdf、/html、OAI 接口是同一篇论文的四个入口；
      版本后缀不参与判同，/abs 本就重定向到最新版。
    - DOI 归一到 doi 串：doi.org/<DOI> 与 OpenAlex、Semantic Scholar 的书目记录
      是同一篇作品（见 _doi_of）。
    - GitHub 的仓库根与它的 README 算同一制品（见 _github_key）。

    入参先过 _clean_url，控制字符不参与判等。
    """
    u = _clean_url(url)
    doi = _doi_of(u)
    if doi:
        return 'doi:' + doi.lower()
    host = _registered_domain(u)
    if host == 'arxiv.org':
        m = _ARXIV_ID_RE.search(u)
        if m:
            return 'arxiv:' + m.group(1)
    if host == 'github.com':
        return _github_key(u)
    # 落地页：只认"网址里抄得出来"的同一性（放在 arXiv/GitHub 分支之后，
    # 免得 DOI 规则把两族已有的键抢走）
    doi = _doi_from_path(u) or _doi_from_host_prefix(u)
    if doi:
        return 'doi:' + doi.lower()

    se = _se_key(u)
    if se:
        return se
    path = re.sub(r'^https?://[^/]+', '', u).lower()
    # 同一页面的渲染态与其源文件形态（.md / .html / amp）算一份内容（实跑：智谱文档卡在这）
    path = re.sub(r'[.](md|html|amp)$', '', path)
    return host + ':' + path.rstrip('/')
def _github_key(u: str) -> str:
    """GitHub 同一份内容的几个入口归一到 owner/repo@ref:path。

    网页 blob/tree、REST contents、raw 字节流是同一制品（反馈 #4：官方 API 与
    官方网页这对最硬的自证组合，原先两条通道都不认）。ref 缺省（REST 不带
    ?ref=）取的是默认分支，与 main/master 记同一个值；3.14 这类具名分支仍是
    不同制品——版本差异正是结论本身。
    """
    m = re.match(r'https?://([^/]+)/?(?:repos/)?([^/]+)/([^/]+)/?(.*)',
                 str(u or ''))
    if not m:
        return f'github:{str(u or "").lower()}'
    host, owner, repo, rest = m.group(1).lower(), m.group(2), m.group(3), m.group(4)
    seg = rest.split('/')
    # 发布页与它的 REST 入口是同一份制品：网页是 releases/tag/<t>，REST 是 releases/tags/<t>
    # （多一个 s）。不折叠的话，"拿官方 API 复核官方发布页"这条最硬的反查永远判成不同制品
    # （实跑 5 条发布说明 claim 全被拒）。release 资源文件仍按路径单独成制品。
    if (seg[0] == 'releases' and len(seg) > 2 and seg[1] in ('tag', 'tags')):
        return f'github.com:{owner.lower()}/{repo.lower()}@release:{"/".join(seg[2:]).lower()}'
    ref, path = '', rest
    if seg[0] in ('blob', 'tree', 'raw', 'resolve') and len(seg) > 1:
        ref, path = seg[1], '/'.join(seg[2:])
    elif seg[0] == 'contents':
        ref = re.search(r'[?&](?:ref|sha)=([^&/]+)', u)
        ref, path = (ref.group(1) if ref else ''), '/'.join(seg[1:])
    elif host == 'raw.githubusercontent.com':
        ref, path = seg[0], '/'.join(seg[1:])
    # 'HEAD' 是 GitHub 认的"默认分支"写法（/blob/HEAD/README.md、raw/.../HEAD/...），
    # 与 main/master 同指一个分支；不归一会让同一个 README 长出 @HEAD 与 @head 两个键。
    key_ref = ref.lower() if ref.lower() not in ('', 'main', 'master', 'head') else 'HEAD'
    # 仓库根页 / REST /readme / blob README.md / raw README.md 是同一份内容：
    # GitHub 打开仓库根渲染的就是 README。不归一的话，"来源登记成仓库根、
    # 反查打在 README"这条文档推荐的通道就永远判成不同制品（实跑误拒 17 条）。
    # 只折叠默认分支的 README 一族；具名分支与其余文件保持制品区分。
    path_norm = path.lower().rstrip('/')
    if key_ref == 'HEAD' and path_norm in _README_ALIASES:
        path_norm = ''
    return f'github.com:{owner.lower()}/{repo.lower()}@{key_ref}:{path_norm}'


def _same_url(a: str, b: str) -> bool:
    """两条 URL 是不是字面同一条（清洗控制字符后，抹掉协议、大小写与尾斜杠）。

    这道判等是档 B 的反自批门：把账本里已有的来源再填一遍不算任何验证动作。
    它必须与 _artifact_key 共用 _clean_url 口径——只有一边切控制字符时，
    「同一条 URL」与「同一制品」会各说一套，拒收理由互相打架。
    """
    def f(s):
        return re.sub(r'^https?://', '', _clean_url(s).lower()).rstrip('/')
    return bool(f(a)) and f(a) == f(b)


def _is_clone_url(url: str) -> bool:
    """是不是 git 克隆地址（`…/x.git`、大小写与尾斜杠都容）。"""
    path = re.split(r'[?#]', str(url or '').strip(), maxsplit=1)[0]
    return path.rstrip('/').lower().endswith('.git')


def _is_traceable(url: str) -> bool:
    """能不能点回原文：站内相对链接（/link?url=…）与 javascript: 之类一律不算来源。

    v6.16：连`https://` 开头的**克隆地址**也不收。`https://github.com/x/y.git`
    协议对、域名合法，但浏览器打开不返回仓库页、更不返回正文——它是给
    `git clone` 用的。此前判据只测协议，于是这类地址照样拿到一个
    `primary_index` 进报告的引用登记表，读者点进去发现什么也没有
    （实测：子Agent 把"作者仓库"记成克隆地址，门一路放行到发布前才被
    引用反查项点名）。与 test_v6155 拦站内相对链接/ 口头指代同源：
    **假溯源不得占引用编号**。
    """
    u = str(url or '').strip()
    if not re.match(r'^https?://[^\s/]+', u):
        return False
    return not _is_clone_url(u)


def _one_line(text) -> str:
    """压成单行：把所有空白（含换行）折叠成单个空格，并去掉首尾空白。

    claim 文本与来源标题都必须单行：账本 JSONL 一行一条记录，骨架又按
    「每条 claim 一行、行尾带编号与状态标注」渲染。文本里夹一个换行就会被切成两行，
    标注与编号落在不同行上，发布门的行级归因认不出后半行，会把一条已标警告的
    pending claim 误判成正文引用了却没降级（实跑撞上：分片里的转义换行原样进账）。
    """
    return re.sub(r'\s+', ' ', str(text or '')).strip()


_TODO_RE = re.compile(r'^\s*【\s*(未复核|待办)')


def _todo_marker(text) -> bool:
    """这条 claim 是不是子 Agent 自己标了「未复核 / 待办」的登记条目。

    只认行首：正文中途提到"待办"的正当结论不该被误杀。
    """
    return bool(_TODO_RE.match(str(text or '')))

def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _slug(text: str) -> str:
    """文本 → 文件安全短名。"""
    s = re.sub(r'[^\w\u4e00-\u9fff-]', '_', text.strip()).strip('_')[:40]
    return s or 'untitled'


def _atomic_append(path: Path, line: str) -> None:
    """追加一行（Windows O_APPEND 原子性；单行小写安全）。"""
    with open(path, 'a', encoding='utf-8') as f:
        f.write(line + '\n')
        f.flush()


def _frozen_raw_text(raw_file: str) -> str:
    """raw 文件的「冻结规范化文本」——v6.158.14 起 support 的 span 坐标系。

    与 verify_quotes 同一套规范化（HTML 去标签 + 空白折叠）：span 落在这份文本上，
    所以两边不会各算一套「原文」。读不动 / 不是文件 → ''。
    """
    if not raw_file or not os.path.isfile(str(raw_file)):
        return ''
    try:
        from verify_quotes import load_corpus
        corpus = load_corpus(str(raw_file))
    except Exception:
        return ''
    return corpus[0][1] if corpus else ''


def _iter_entries(path: Path):
    """按行读取 jsonl，容错跳过坏行。"""
    if not path.exists():
        return
    with open(path, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue


def _flat_records(data) -> List[Any]:
    """把一份 JSON 值摊平成带 type 的扁平记录。

    容器形状 {"claims": [...], "sources": [...]} 是 SKILL.md 教子 Agent 写的形状，
    展开时补上 type；逐条扁平记录原样通过。
    """
    if isinstance(data, list):
        return [r for d in data for r in _flat_records(d)]
    if not isinstance(data, dict):
        return [data]
    if data.get('type'):
        return [data]
    inner = [(t, data.get(k)) for t, k in
             (('claim', 'claims'), ('source', 'sources'))]
    if any(isinstance(v, list) for _, v in inner):
        return [{**d, 'type': t} for t, v in inner for d in (v or [])
                if isinstance(d, dict)]
    return [data]      # 缺 type 也不猜，交给 merge 点名拒收


def _read_shard_text(path: Path) -> Tuple[str, Optional[str]]:
    """严格按 UTF-8 读分片，返回 (文本, 拒收原因)。

    原先用 read_text(errors='ignore')：Windows 写文件默认 GBK，中文字节被两两拼成
    合法 UTF-8 序列，JSON 照样解析得过——实测 '该政策「支持」中小（企业）发展' 落成
    'ߡ֧֡Сҵչ2026 겹 3~5 Ԫ' 并计入"新增 claim 1 条"。乱码当结论入库比丢数据更糟，
    所以解码失败一律点名拒收，并顺带试出真实编码，别让人自己猜。
    """
    raw = path.read_bytes()
    try:
        return raw.decode('utf-8-sig'), None      # utf-8-sig：Windows 宿主常写 BOM
    except UnicodeDecodeError:
        pass
    for enc in ('gbk', 'gb18030', 'big5', 'shift_jis'):
        try:
            raw.decode(enc)
            return '', (f'看起来是 {enc.upper()} 存的，本工具只收 UTF-8；写分片时显式'
                        f'指定 encoding="utf-8"，否则中文会被解成乱码，进了账本也看不出来')
        except UnicodeDecodeError:
            continue
    return '', '不是任何可识别的文本编码，本工具只收 UTF-8'


def _load_shard(path: Path) -> Tuple[List[Any], List[str]]:
    """读子 Agent 产物，返回 (扁平记录, 解析错误)。

    解析失败必须回话：静默读成 0 条等于把整份分片丢掉而没人知道
    （2026-09-22 实跑：merge 报"拒收 5 条"，正好是 5 个形状不合的分片）。
    """
    txt, why = _read_shard_text(path)
    if why:
        return [], [why]
    items: List[Any] = []
    errors: List[str] = []
    if path.suffix.lower() == '.jsonl':
        for n, line in enumerate(txt.splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                items += _flat_records(json.loads(line))
            except (json.JSONDecodeError, ValueError):
                errors.append(f'第 {n} 行不是合法 JSON，该行未进账本')
        return items, errors
    try:
        items = _flat_records(json.loads(txt))
    except (json.JSONDecodeError, ValueError) as e:
        errors.append(f'整份文件不是合法 JSON（{e}），一条都没进账本')
    return items, errors


SKILL_MD = Path(__file__).resolve().parents[1] / 'SKILL.md'

# 跨主机判同（v6.32）：凭"这条 claim 自己的逐字片段在两条通道的正文里都命中"绑同制品。
# 阈值定的是有据可查的两端：正文短于 MIN_IDENTITY_BODY 就是 404/风控空壳，拿它当凭据等于没取；
# 片段短于 MIN_IDENTITY_QUOTE 容易在任意页面撞车（"the following" 这种），不算证据。
MIN_IDENTITY_BODY = 400
MIN_IDENTITY_QUOTE = 20
# 片段必须**止于引号本身**：写成 `"(.{20,}?)"` 会把 `"OS: Linux" 与 "Python: 3.10 -- 3.13"`
# 里的两个独立引号吃成一段，取出 `os: linux" 与 "python: 3.10...` 这种哪儿都不存在的拼接串，
# 于是真有凭据的 claim 被判成"没命中"（实跑 c-d4-05 假阴性）。
_QUOTE_PATTERNS = (
    re.compile(r'「([^」]{20,}?)」', re.S),
    # 『』是本包规定的"逐字引文"标记（派单模板与 verify_quotes.py 都用它）。
    # 少了这一条会出现同包分叉：一处说"这是逐字引文"，判同那边说"原文没引文、是转述"，
    # 于是两侧正文都写着同一句话的 claim 永远升不上去（v6.44 实跑 NCC 三条栽在这）。
    re.compile(r'『([^』]{20,}?)』', re.S),
    re.compile(r'“([^”]{20,}?)”', re.S),
    re.compile(r'"([^"]{20,}?)"', re.S),
    re.compile(r'`([^`]{20,}?)`', re.S),
)


def _norm_body(s: Any) -> str:
    return re.sub(r'\s+', ' ', str(s or '')).strip().lower()


def _quote_spans(text: str) -> List[str]:
    """从 claim 原文里取出可核验的逐字片段（引号/反引号内，已归一化）。"""
    out: List[str] = []
    for pat in _QUOTE_PATTERNS:
        for m in pat.finditer(str(text or '')):
            frag = _norm_body(m.group(1))
            if len(frag) >= MIN_IDENTITY_QUOTE and frag not in out:
                out.append(frag)
    return out


def _fetch_body(url: str) -> str:
    """取一条 URL 的正文（HTML 去标签）。取不到回空串——空壳不许当凭据，由调用方判。"""
    try:
        from engines.fallback import _decode_html, _http_get, _text_of
    except Exception:
        return ''
    raw = _http_get(url, timeout=45, max_retries=2)
    return _norm_body(_text_of(_decode_html(raw))) if raw else ''


class ResearchLedger:
    """证据账本。session_dir 即 ledger 根目录。"""

    ENTRIES = 'ledger.jsonl'
    EVIDENCE = 'evidence.jsonl'
    CLAIMS_DIR = 'claims'
    SOURCES_DIR = 'sources'

    # 一份分片（＝一个维度）能写多少条 claim。实跑量出来的产能账：deep 档 8 维度 93 条
    # （≈12/维度）覆盖率 0.89；standard 档 5 维度 158 条（≈32/维度）同样两名复核员逐字回验，
    # 覆盖率只剩 0.46。分母涨、分子不动——写进账本的条数超出 Lead 能逐字回验的量，
    # 多出来的每一条都在拉低真实覆盖率，所以合并时要点名，别让 Lead 到发布门才发现。
    SHARD_CLAIM_CAP = 12

    def __init__(self, session_dir: str):
        self.root = Path(session_dir)
        self.entries_path = self.root / self.ENTRIES
        self.evidence_path = self.root / self.EVIDENCE
        self.claims_dir = self.root / self.CLAIMS_DIR
        self.sources_dir = self.root / self.SOURCES_DIR
        # merge 的诊断计数（CLI 用）：新增/去重/拒收，让噪声进不了账本也看得见
        self.last_merge = {'claims': 0, 'sources': 0, 'deduped': 0, 'rejected': 0}

    # ------------------------------------------------------------------
    # 初始化
    # ------------------------------------------------------------------
    def init(self) -> 'ResearchLedger':
        """创建目录结构（幂等）。"""
        for d in (self.root, self.claims_dir, self.sources_dir):
            d.mkdir(parents=True, exist_ok=True)
        if not self.entries_path.exists():
            self.entries_path.write_text('', encoding='utf-8')
        self._write_session_marker()
        return self

    def _write_session_marker(self) -> None:
        """给 Stop 钩子留一张会话身份证：它靠 session.json 定位账本在哪一层、本轮何时开始。

        原先只有 MCP 的 drux_session_start 写这个文件，而实跑走的是 research.py / ledger.py
        这条 CLI 链——那条链下钩子一条会话都找不到，形同不在场（v6.15 反馈第 15 条）。
        已存在就不覆盖：init 幂等，started_at 不能被重跑刷成"刚刚"。
        """
        sess = self.root.parent if self.root.name == 'ledger' else self.root
        sess = Path(sess).resolve()
        root_resolved = Path(self.root).resolve()
        # v6.115：resolve 防相对路径（--session ./ledger）下 sess.name 为空串——
        # session_id 落成 ""，run 可追溯性全靠目录名硬撑（R2 基准实跑审计发现）。
        # v6.116 回归修正：root 也要同口径 resolve，否则 relative_to 抛
        # "'ledger' is not in the subpath of ..."（R3 基准实跑当场抓到）。
        marker = sess / 'session.json'
        if marker.exists():
            return
        marker.write_text(json.dumps({
            'session_id': sess.name,
            'started_at': datetime.now().isoformat(timespec='seconds'),
            'ledger_dir': root_resolved.relative_to(sess).as_posix(),
        }, ensure_ascii=False), encoding='utf-8')

    def require(self) -> 'ResearchLedger':
        """升/降级前置门：账本必须已存在。

        init() 幂等建目录，路径写错时会让 set-status/verify-primary
        静默建出空账本再返回"0 条"，调用方无从发现 --session 指错了层。
        """
        # v6.72：原来这里硬写着 "--session 应指向 ledger 目录"。但 ResearchLedger
        # 被 6 个脚本共用，各家参数名不同（--ledger / --session / 位置参数），
        # 在异常里指定一个会把人引到用不了的写法上——skeleton.py 收到这条建议时
        # 根本不认 --session。改成只说该有什么文件、给两条真能跑的命令。
        # 改版理由留在注释里，不进消息：运行时消息是给当下的人看的，不是给考古的。
        if not self.entries_path.exists():
            raise FileNotFoundError(
                f'账本不存在: {self.entries_path}'
                f'\n（这个目录里应该有 ledger.jsonl。建账本：'
                f'`ledger.py init --ledger <目录>`，'
                f'或直接 `research.py "<主题>" --ledger <目录>` 跑一次检索，它会自己建。'
                f'注意要指到 ledger 目录本身，不是它的上级会话目录。）')
        return self

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def add_claim(self, claim: str, topic: str = 'general',
                  status: str = 'pending', perspective: str = 'general',
                  confidence: float = 0.5, claim_id: Optional[str] = None,
                  note: str = '', scope: str = '',
                  claim_type: str = '',
                  leaf_id: str = '',
                  slots: Optional[Dict[str, str]] = None,
                  verified_via: str = '') -> Dict[str, Any]:
        """写入一条 claim。

        status ∈ {verified, conflict, supplementing, pending, completed}
        注意：默认 pending——verified 必须由交叉验证（≥2 独立来源）显式赋予，
        未验证的搜索结果一律 pending，防止账本覆盖率虚高。

        scope 是这条结论的**成立范围**（样本 / 数据源 / 年份 / 是否同行评议 / 是不是一手）。
        实测教训：两路结论方向相反，差别全藏在一个限定语里（"读者自打标签"vs"纯书单"），
        各自省略后看起来像互相打脸；数字少了这行就会被当成普适结论引用。

        claim_type（v6.143）是**断言类型**，决定"这条结论需要什么级别的证据"：
        `policy_rule`/`disclosure`/`standard_clause` 一手文件即可成立；
        `measurement`/`general` 要 ≥2 个独立证据根源。留空按 `general` 处理——
        保守方向：宁可让政策类断言多要一份交叉证据，也不要让"行业普遍如此"
        凭一篇解读就升绿。

        leaf_id（v6.158.11）是这条 claim 归属的叶子问题 id（如 'L1'）。填了才落字段
        （与 claim_type 同：判断"没标注"与"标了"要分得开）。有了它，reflect 才能按
        叶子汇总 claim 计数 → `any_claim` / `verified_claim` / `verified_claim_with_number` /
        `primary_claim` 四条需求判据才可判（没给账本时仍 unknown）。

        verified_via（v6.161.0）：status='verified' 时落审计字段，标明这条 verified
        从哪条写入路径进来（`add_claim` / `merge_shard` / `search_auto_cross_verified` /
        `set_status` / `verify_primary`）。库方法保留直接写 verified 的能力（既有测试与
        调用方依赖），但不再有"不留痕的旁路"：发布门仍会独立复核来源数，审计时可据此
        区分「经 set_status 护栏升级」与「分片/自动立论透传」。
        """
        status = status if status in VALID_STATUS else 'pending'
        cid = claim_id or f'c-{uuid.uuid4().hex[:10]}'
        text_line = _one_line(claim)
        entry = {
            'type': 'claim', 'id': cid, 'text': text_line,
            'topic': str(topic).strip() or 'general',
            'status': status, 'perspective': perspective,
            'confidence': float(min(max(confidence, 0.0), 1.0)),
            'note': note, 'scope': _one_line(scope), 'created_at': _now(),
        }
        if status == 'verified':
            entry['verified_via'] = str(verified_via or '').strip() or 'add_claim'
        # 只在真给了类型时才落字段：老账本没有这一行，读方一律 `.get()`，
        # 突然给所有新 claim 写一个 `general` 会让"我没标注"与"我标成通用"
        # 看起来一模一样。
        ctype = str(claim_type or '').strip()
        if ctype:
            entry['claim_type'] = ctype
        leaf = _one_line(leaf_id)
        if leaf:
            entry['leaf_id'] = leaf
        # v6.158.23：政策六槽（字段层，policy profile 的扩展）。给了才落字段；
        # 空值/空键不落（"没填"与"填了空串"要分得开，与 claim_type/leaf_id 同纪律）。
        if slots:
            clean_slots = {}
            for k, v in dict(slots).items():
                kk, vv = str(k or '').strip(), _one_line(str(v or ''))
                if kk and vv:
                    clean_slots[kk] = vv
            if clean_slots:
                entry['slots'] = clean_slots
        hits = scan_untrusted(text_line)
        if hits:
            # L3：命中注入模式只标记不删除（防 DoS-by-poisoning）；带标 claim
            # 升 verified 会被 set_status/verify_primary 拒绝（I4：不可单独成立）
            entry['untrusted'] = hits
        _atomic_append(self.entries_path, json.dumps(entry, ensure_ascii=False))
        return entry

    def add_source(self, claim_id: str, url: str, title: str = '',
                   tier: Optional[int] = None,
                   craap_score: Optional[float] = None,
                   content: str = '',
                   publisher_id: Optional[str] = None,
                   evidence_root_id: Optional[str] = None,
                   source_role: Optional[str] = None,
                   independence_status: Optional[str] = None,
                   published_at: Optional[str] = None,
                   effective_status: Optional[str] = None,
                   effect_evidence: str = '',
                   declared_origin: str = '') -> Dict[str, Any]:
        """为 claim 关联一条来源（多源）。tier 缺省时自动分级。

        可点击性闸门与 add_evidence / merge 同一条：三条写入路径漏任何一条，
        点不开的字符串都会拿到 primary_index 编号进报告的引用登记表。

        v6.140：来源身份四字段 + 时效三字段。**为什么必须在这里落盘**：转载判定
        与时效判定都要看正文，而正文只在抓取那一刻在手（账本从不存全文）。所以
        写入时把判定结果与"指纹正文"一起留下，事后 `validate_report` 才能重算，
        而不是拿标题去猜。

        - `content`：正文（可选）。只保留前 400 字作 `content_head`（近重复比对的
          输入）并记 `content_sha256`，不存全文——账本是账本，不是网页镜像。
        - `declared_origin`（v6.158.7）：页面自报的转载出处（可选）。v6.158.4 的
          正文容器会把页头「来源：X」削掉，抓取阶段在切容器前的全文里取到它、
          经 `SearchResult.declared_origin` 传下来；存进账本后，账本一路的
          `provenance` 也能判 syndicated（不用把出处那行塞回正文）。
        - `publisher_id` / `evidence_root_id` / `source_role` /
          `independence_status`：缺省时由 `provenance` 按可离线复现的规则推
          （注册域 / 正文近重复 / 出处声明）；推不出来就是 `unknown`，
          **不写 independent**。
        - `published_at` / `effective_status` / `effect_evidence`：缺省时由
          `freshness` 从给定文本里抽结构化标记；抽不到是 `unknown`，
          **不是"现行有效"**。

        全部新字段可缺省，老账本读回照旧（读方一律 `.get()`）。
        """
        url = str(url).strip()
        if not _is_traceable(url):
            if _is_clone_url(url):
                raise ValueError(
                    f'来源 {url[:60]} 是 git 克隆地址，点不开网页正文 —— '
                    f'换成仓库页（如 https://github.com/owner/repo）')
            raise ValueError(f'来源 {url[:60] or "(空)"} 点不回原文，是假溯源 —— '
                             f'只收 http(s) 绝对地址')
        t = int(tier) if tier is not None else (domain_tier(url) if domain_tier else 3)
        t = min(max(t, 1), 4)
        body = str(content or '').strip()
        decl = str(declared_origin or '').strip()
        entry = {
            'type': 'source', 'claim_id': claim_id, 'url': url,
            'title': _one_line(title), 'tier': t,
            'craap_score': float(craap_score) if craap_score is not None else None,
            'created_at': _now(),
        }

        # ---- v6.140 来源身份 ------------------------------------------------
        # 延迟导入：provenance 反向用本模块的 _registered_domain，
        # 顶部互相 import 会成环（reflect.py 有同样的先例）。
        root_basis = ''
        if None in (publisher_id, evidence_root_id, source_role, independence_status) \
                or body or decl:
            try:
                from provenance import annotate as _annotate
            except ImportError:
                _annotate = None
            if _annotate is not None:
                _ann_in = {'url': url, 'title': entry['title'],
                           'tier': t, 'content': body}
                if decl:
                    # v6.158.7：页面自报出处（v6.158.6 的元数据）也喂给 annotate ——
                    # 否则容器削掉页头「来源：X」后，账本一路判不出 syndicated。
                    _ann_in['declared_origin'] = decl
                if evidence_root_id is not None:
                    _ann_in['evidence_root_id'] = evidence_root_id
                ann = _annotate([_ann_in])[0]
                publisher_id = publisher_id if publisher_id is not None \
                    else ann.get('publisher_id')
                evidence_root_id = evidence_root_id if evidence_root_id is not None \
                    else ann.get('evidence_root_id')
                source_role = source_role if source_role is not None else ann.get('source_role')
                independence_status = independence_status if independence_status is not None \
                    else ann.get('independence_status')
                # v6.158.3：把「这条根源是怎么推出来的」一起存 —— 回读时才知道
                # evidence_root_id 是声明、是正文比对，还是只按出版者的占位。
                root_basis = str(ann.get('root_basis') or '')
        if publisher_id:
            entry['publisher_id'] = publisher_id
        if evidence_root_id:
            entry['evidence_root_id'] = evidence_root_id
        if source_role:
            entry['source_role'] = source_role
        if independence_status:
            entry['independence_status'] = independence_status
        if root_basis:
            entry['root_basis'] = root_basis
        if decl:
            entry['declared_origin'] = decl

        # ---- v6.140 时效 ----------------------------------------------------
        if effective_status is None or published_at is None:
            try:
                from freshness import summarize as _fresh
            except ImportError:
                _fresh = None
            if _fresh is not None:
                got = _fresh(url, entry['title'], body)
                if published_at is None:
                    published_at = got.get('published_at')
                if effective_status is None:
                    effective_status = got.get('effective_status')
                    effect_evidence = effect_evidence or (got.get('effect_evidence') or '')
        if published_at:
            entry['published_at'] = str(published_at)
        entry['effective_status'] = effective_status or 'unknown'
        if effect_evidence:
            entry['effect_evidence'] = str(effect_evidence)[:80]

        if body:
            import hashlib
            norm = re.sub(r'\s+', '', body)
            entry['content_sha256'] = hashlib.sha256(norm.encode('utf-8')).hexdigest()
            entry['content_head'] = body[:400]

        _atomic_append(self.entries_path, json.dumps(entry, ensure_ascii=False))
        return entry

    def add_support(self, claim_id: str, source_url: str, quote: str,
                    raw_file: str = '', raw_ref: str = '',
                    slot: str = '') -> Dict[str, Any]:
        """登记一条 claim→source→quote→span 原文证据关联（v6.158.14）。

        外部评审第二阶段的基础数据关系：引文不是「在语料里有」，而是「**这条 claim 的
        这条来源**的**这一段原文**」。有了它，「引文被错归到别的来源」「互补证据冒充
        交叉印证」才有可追溯的判据。

        - claim_id / source_url 必须在账本里对得上（先 add-claim、再 add-source）：
          support 只能挂在**该 claim 已登记的来源**上（防引文跨来源借用）。
        - raw_file 给了才定位 span（与 verify_quotes 同一套规范化：HTML 去标签 + 空白折叠）。
          命中 → span=[start, end] 且 quote_verified=True；找不到 → span=None、
          quote_verified=False（如实记，不抛错——「拿不到原文」与「原文里没有」是两件事）。
        - text_sha256 = 冻结规范化文本的指纹；span 的坐标系就是这份文本。重放时指纹
          变了要先重定位，不能拿旧 span 乱指。
        - raw_ref 存归档里的相对位置（缺省取 raw_file 的文件名）。
        - slot（v6.158.23）：这条 support 锚定政策六槽里的哪一槽（doc_number / issuer / …）。
          给了才落字段（与 claim_type 同：没标注 ≠ 标注了别的）。槽名合法性由
          policy_slots 按 profile 判，这里不硬编码。
        """
        cid = str(claim_id or '').strip()
        url = str(source_url or '').strip()
        if not cid or not url:
            raise ValueError('add_support 需要 claim_id 与 source_url')
        if cid not in {str(c.get('id') or '') for c in self.claims()}:
            raise ValueError(f'claim {cid!r} 不在账本里——先 add-claim 再登记 support')
        if not any(str(s.get('url') or '') == url for s in self.sources_for_claim(cid)):
            raise ValueError(
                f'claim {cid} 未登记来源 {url[:60]}——support 只能挂在已 add-source 的来源上'
                '（防引文跨来源借用）')
        q = re.sub(r'\s+', ' ', str(quote or '')).strip()
        if not q:
            raise ValueError('add_support 需要 quote（逐字片段）')
        import hashlib
        frozen = _frozen_raw_text(raw_file) if raw_file else ''
        sha = hashlib.sha256(frozen.encode('utf-8')).hexdigest() if frozen else ''
        i = frozen.find(q) if frozen else -1
        entry = {
            'type': 'support', 'id': f'sp-{uuid.uuid4().hex[:10]}',
            'claim_id': cid, 'source_url': url, 'quote': q,
            'raw_ref': str(raw_ref or (os.path.basename(raw_file) if raw_file else '')),
            'span': [i, i + len(q)] if i >= 0 else None,
            'text_sha256': sha,
            'quote_verified': bool(i >= 0),
            'created_at': _now(),
        }
        sl = str(slot or '').strip()
        if sl:
            entry['slot'] = sl
        _atomic_append(self.entries_path, json.dumps(entry, ensure_ascii=False))
        return entry

    def add_evidence(self, url: str, title: str = '', query: str = '',
                     engine: str = '', tier: Optional[int] = None,
                     craap_score: Optional[float] = None,
                     relevance: Optional[float] = None,
                     relevance_capped: Optional[bool] = None) -> Optional[Dict[str, Any]]:
        """登记一条检索命中的原始证据（它不是 claim）。

        引擎给回的标题是别人页面的标题，不是本调研的论断；把它写成 claim 会让
        5 星空仓库和培训班广告进入覆盖率与引用统计（实测 391 条 merge 后变 602 条）。
        证据只进 evidence.jsonl，Lead 读过内容后再用 add-claim 显式立论。

        v6.81：`relevance` 与 `relevance_capped` 一并落盘。
        以前只存 `craap_score`(total)，把 relevance 丢了——而 total **不是** relevance
        的代理。实测算过同一批 29 条结果：两张名次只有 1/29 逐位重合，`Evaluation
        Methodology` 的 total 83.2 看着体面、relevance 只有 30。也就是说 Lead 读账本时
        看不到"哪条真的在回答我的问题"，只能看到一条被权威性/时效性掺和过的复合分。

        `relevance_capped` 必须一起存：相关性判定失效时 score.py 会把 relevance 压成 0.0
        并把 grade 标成 `unrated`（v6.63 的"不可判定时不装懂"）。只存 0.0 而不存这个标记，
        读的人分不清"评出来是 0"和"压根没评出来"——那正是 v6.63 修掉的那个混淆。
        """
        url = str(url).strip()
        if not _is_traceable(url):
            return None
        seen = {str(e.get('url') or '') for e in _iter_entries(self.evidence_path)}
        if url in seen:
            return None
        t = int(tier) if tier is not None else (domain_tier(url) if domain_tier else 3)
        entry = {
            'type': 'evidence', 'id': f'e-{uuid.uuid4().hex[:10]}', 'url': url,
            'title': str(title).strip(), 'query': str(query).strip(),
            'engine': engine, 'tier': min(max(t, 1), 4),
            'craap_score': float(craap_score) if craap_score is not None else None,
            # v6.81：把"这条到底有多切题"和"这个判定可不可信"一起留下。
            # 老记录没有这两个键，读方一律 .get(...) 取 None，不要按缺字段判坏。
            'relevance': float(relevance) if relevance is not None else None,
            'relevance_capped': bool(relevance_capped) if relevance_capped is not None else None,
            'created_at': _now(),
        }
        _atomic_append(self.evidence_path, json.dumps(entry, ensure_ascii=False))
        return entry

    # ------------------------------------------------------------------
    # Lead 归并：原地改状态
    # ------------------------------------------------------------------
    def set_status(self, claim_ids: List[str], status: Optional[str],
                   note: str = '', extra: Optional[Dict[str, Any]] = None,
                   text: str = '') -> int:
        """Lead 在归并阶段把达标 claim 升 verified（或降 pending）。

        必须原地改写而非追加：status() 按条目计数、不做 id 去重，
        追加同 id 新行会让该 claim 被数两次。
        整文件重写 → 只能在全部子 Agent 退出后调用。

        text 非空时同时就地更正 claim 原文：反查常会发现"有一句写错了"，
        只加 note 会让错误原文作为 verified 结论永久留在交付物里。
        status 传 None 表示只改文字不动状态——改错一句话不该顺手把 pending 判成 verified。

        升 verified 时跳过原文自带「未复核/待办」标记的条目：v6.42 实跑 17 条
        verified 里混进 3 条这类登记条目——它们手上确实有 ≥2 个不同域名的来源，
        机械判据就放行了，skeleton 随即把它们当结论渲染。自己声明没核实过的东西，
        不可能被来源数判成已核实。

        v6.50.1：claim_ids 传字符串会**静默无操作**——按字符迭代，逐个去查
        'c','-','d'… 这样的 id，全不匹配，于是改 0 条、返回 0、不报错。
        Lead 会以为改好了（实测踩过一次：以为 note 写进去了，其实没有）。现在直接拒。
        """
        if isinstance(claim_ids, str):
            raise TypeError(
                f'claim_ids 要传列表（如 ["c-d1-08"]），收到字符串 {claim_ids!r}——'
                f'按字符迭代会一个都匹配不上，静默改 0 条。单个 id 也写成 ["{claim_ids}"]。')
        claim_ids = list(claim_ids)

        if status is not None and status not in VALID_STATUS:
            return 0
        wanted = {c.strip() for c in claim_ids if c and c.strip()}
        if not wanted:
            return 0
        entries = list(_iter_entries(self.entries_path))
        changed = 0
        refused: List[tuple] = []
        for e in entries:
            if e.get('type') == 'claim' and e.get('id') in wanted:
                if status == 'verified' and _todo_marker(e.get('text', '')):
                    refused.append((e.get('id'),
                                    '原文行首自带「未复核/待办」标记，它是登记待办'
                                    '不是结论，来源数再多也判不实。真要它进结论：'
                                    '先去核实，再用 set-status --text 重写原文'
                                    '（去掉该标记），然后重跑本命令'))
                    continue
                # v6.115：--demote 降级（〔…——存档通道错配，待补档〕）的 claim
                # 不得升 verified——核心引文连 raw 都对不上，来源数再多也是
                # "引文没存档的已核实"，审计 R2 抓到的判据缺口（c-agent-para-01 实证）。
                # 补档后 scope/text 里的"待补档"消失，可重新升级。
                _joint = (e.get('text', '') + ' ' + (e.get('scope') or ''))
                if status == 'verified' and '待补档' in _joint:
                    refused.append((e.get('id'),
                                    '存在降级引文〔…——存档通道错配，待补档〕：'
                                    '核心引文还没在 raw 里逐字落档。先按引文通道补存档'
                                    '（引文通道=存档通道），再用 set-status --text 移除'
                                    '待补档标记，然后重跑本命令'))
                    continue
                if status == 'verified':
                    # v6.56 L3/I4：命中注入模式的 claim 不得升 verified——注入内容
                    # 不能靠来源数洗白成已核实。只降级不删除：甄别后用 --text 重写
                    # 原文（重扫干净）即可再升级。
                    hits = scan_untrusted(text if text else e.get('text', ''))
                    if hits:
                        refused.append((e.get('id'),
                                        f'L3 注入模式命中：{"、".join(hits)}——'
                                        '注入内容不能靠来源数洗白成已核实。'
                                        '甄别后用 set-status --text 重写原文'
                                        '（重扫干净）再升级'))
                        continue
                # v6.116：同一底层调研的双报道（scope 标 same_underlying_survey: true）
                # 不算独立互证——两个作品转述同一份问卷/报告，数字口径天然一致，
                # "来源数"是假的。第二手要是另一份独立调研。
                if status == 'verified' and 'same_underlying_survey: true' in (
                        (e.get('scope') or '')):
                    refused.append((e.get('id'),
                                    'scope 标了 same_underlying_survey: true：两个来源'
                                    '是同一份底层调研的不同报道，不算独立互证。'
                                    '找另一份独立调研，或维持 pending 如实标注'))
                    continue
                if status is not None:
                    e['status'] = status
                    e['promoted_at'] = _now()
                    if status == 'verified':
                        e['verified_via'] = str((extra or {}).get('verified_via')
                                                or 'set_status')
                if note:
                    e['note'] = note
                if text:
                    e['text'] = text
                    e['amended_at'] = _now()
                    hits = scan_untrusted(e['text'])
                    if hits:
                        e['untrusted'] = hits
                    else:
                        e.pop('untrusted', None)
                for k, v in (extra or {}).items():
                    e[k] = v
                changed += 1
        for cid, reason in refused:
            print(f'拒绝把 {cid} 升为 verified：{reason}', file=sys.stderr)
        if changed:
            tmp = self.entries_path.with_suffix('.jsonl.tmp')
            with open(tmp, 'w', encoding='utf-8') as f:
                for e in entries:
                    f.write(json.dumps(e, ensure_ascii=False) + '\n')
            os.replace(tmp, self.entries_path)
        return changed

    def link_identity(self, claim_ids, anchor_url, target_url, resolver=None) -> int:
        """把"锚点来源"与"反查网址"绑成同一作品，凭据落账（档 B 的跨标识符通道）。

        实跑剩下 6 条卡在这里：反查打在作者预印本 `arxiv.org/abs/2005.10732`，
        账本来源是期刊 DOI `doi.org/10.1162/qss_a_00112`——同一篇论文的两个标识符，
        从网址文本互推不出来。判据取 Semantic Scholar 的 externalIds：以账本已有
        来源为锚查一次，返回里就写着 ArXiv 字段。

        三条不许绕过的地方：① 锚点必须是该 claim 已有的来源（否则拿别人的记录背书）；
        ② 目标标识符必须真的出现在那条记录的 externalIds 里；③ 解析失败一律不绑。
        成功时写一条 identity 记录（含 record_url 与 corpus_id），事后能查是谁把
        哪两个标识符绑在一起的。
        """
        wanted = {c.strip() for c in claim_ids if c and c.strip()}
        if not wanted:
            return 0
        t_ids = _ids_of(target_url)
        if not t_ids:
            print(f"拒绝 link-identity：反查网址 {target_url} 里取不出任何标识符，"
                  f"没法与书目记录比对", file=sys.stderr)
            return 0
        entries = list(_iter_entries(self.entries_path))
        src_urls = {}
        for e in entries:
            if e.get('type') == 'source' and e.get('claim_id'):
                src_urls.setdefault(e['claim_id'], []).append(str(e.get('url', '')))
        linked = {(e.get('claim_id'), e.get('target'))
                  for e in entries if e.get('type') == 'identity'}
        resolve = resolver or _s2_record
        rec = resolve(anchor_url)
        ext = (rec or {}).get('externalIds') or {}
        if not ext:
            print("拒绝 link-identity：书目记录没返回 externalIds（解析失败或未收录），"
                  "跨标识符判同不许凭猜测成立", file=sys.stderr)
            return 0
        a_key = _artifact_key(anchor_url)
        done = 0
        for cid in wanted:
            if a_key not in {_artifact_key(u) for u in src_urls.get(cid, [])}:
                print(f"拒绝 link-identity：锚点 {anchor_url} 不是 claim {cid} 已有的来源",
                      file=sys.stderr)
                continue
            hit = ''
            for kind, val in t_ids.items():
                for ek, ev in ext.items():
                    if _EXT_TO_KIND.get(str(ek)) == kind and _same_id_val(kind, ev, val):
                        hit = f'{kind}:{val}'
                        break
                if hit:
                    break
            if not hit:
                print(f"拒绝 link-identity：记录 externalIds 里没有 claim {cid} 反查目标的"
                      f"标识符（{sorted(t_ids)}），不绑", file=sys.stderr)
                continue
            if (cid, _clean_url(target_url)) in linked:
                continue
            _atomic_append(self.entries_path, json.dumps({
                'type': 'identity', 'claim_id': cid, 'anchor': anchor_url,
                'target': _clean_url(target_url), 'matched': hit,
                'corpus_id': ext.get('CorpusId'), 'record_url': (rec or {}).get('record_url', ''),
                'created_at': _now(),
            }, ensure_ascii=False))
            done += 1
        return done



    def content_identity(self, claim_ids, anchor_url, target_url, body_of=None) -> int:
        """跨主机的同一份内容：凭这条 claim 的逐字片段在两条通道都命中来绑同一制品。

        实跑（2026-09-26）卡住的形态：来源是文档站页面
        `docs.vllm.ai/en/latest/getting_started/installation/gpu/index.html`，
        反查想打在仓库源文件 `raw.githubusercontent.com/.../docs/.../gpu.md` 上。
        两个主机、两条路径互推不出来，`_artifact_key` 判不同；`link-identity` 只认
        书目标识符，文档页没有 DOI/arXiv 号。这对"官方文档页 ↔ 官方仓库源文件"本该是
        最硬的自证组合，却永远走不通。

        凭据取内容本身，不猜路径、不看整体相似度（导航与页脚会让两个无关页面很像）：
        ① 锚点必须是这条 claim 已有的来源制品（不许拿别人的记录背书）；
        ② claim 原文里要有 ≥20 字的逐字片段——全是转述就没有可核证据；
        ③ 该片段必须在**两侧正文里都逐字命中**，指错文件（那句话写在别的文件里）照样拒；
        ④ 任一侧正文不足 400 字按空壳拒（404 / 风控页 / JS 壳都不算取到内容）。
        成功时写一条 identity 记录（matched 里带命中的片段），verify_primary 随后按这条记录放行。
        """
        wanted = {c.strip() for c in claim_ids if c and c.strip()}
        if not wanted or not str(target_url or '').strip():
            return 0
        body_of = body_of or _fetch_body
        entries = list(_iter_entries(self.entries_path))
        claims = {e['id']: e for e in entries
                  if e.get('type') == 'claim' and e.get('id')}
        src_keys: Dict[str, set] = {}
        for e in entries:
            if e.get('type') == 'source' and e.get('claim_id'):
                src_keys.setdefault(e['claim_id'], set()).add(
                    _artifact_key(e.get('url', '')))
        linked = {(e.get('claim_id'), e.get('target'))
                  for e in entries if e.get('type') == 'identity'}
        a_key = _artifact_key(anchor_url)
        t_key = _clean_url(target_url)
        done = 0
        for cid in sorted(wanted):
            c = claims.get(cid)
            if not c:
                print(f'拒绝 content-identity：账本里没有 claim {cid}', file=sys.stderr)
                continue
            if a_key not in src_keys.get(cid, set()):
                print(f'拒绝 content-identity：锚点 {anchor_url} 不是 claim {cid} 已有的来源'
                      f'制品，不能拿别的记录给它背书', file=sys.stderr)
                continue
            spans = _quote_spans(c.get('text', ''))
            if not spans:
                print(f'拒绝 content-identity：claim {cid} 原文里没有 ≥'
                      f'{MIN_IDENTITY_QUOTE} 字的逐字片段，转述不能当判同凭据',
                      file=sys.stderr)
                continue
            if (cid, t_key) in linked:
                done += 1
                continue
            abody, tbody = _norm_body(body_of(anchor_url)), _norm_body(body_of(target_url))
            if len(abody) < MIN_IDENTITY_BODY or len(tbody) < MIN_IDENTITY_BODY:
                print(f'拒绝 content-identity：claim {cid} 有一侧正文不足 '
                      f'{MIN_IDENTITY_BODY} 字（锚点 {len(abody)}／反查 {len(tbody)}），'
                      f'空壳页不算取到内容', file=sys.stderr)
                continue
            hit = next((s for s in spans if s in abody and s in tbody), None)
            if not hit:
                print(f'拒绝 content-identity：claim {cid} 的逐字片段没有一条在两侧都命中'
                      f'（试了 {len(spans)} 个片段）——反查大概打在了别的文件上，'
                      f'那句话不在这份内容里', file=sys.stderr)
                continue
            _atomic_append(self.entries_path, json.dumps({
                'type': 'identity', 'claim_id': cid, 'anchor': anchor_url,
                'target': t_key, 'matched': f'content:{hit[:120]}',
                'anchor_chars': len(abody), 'target_chars': len(tbody),
                'created_at': _now(),
            }, ensure_ascii=False))
            done += 1
        return done


    def verify_primary(self, claim_ids: List[str], check_url: str,
                       check_title: str = '', method: str = '') -> int:
        """档 B 验证：一手来源 + Lead 反查，用于归属型 claim。

        归属型 claim（"某仓库 README 现状是 X"/"某论文原文说 Y"）的对象就是那
        一个制品，要求第二个注册域来"交叉验证"它自身是判据错配——实测本次调研
        有 ~110 条这样的 claim 全被卡在 pending。

        为防止它变成"想升就升"的后门，这里硬性要求：
        1. claim 必须已有至少一条来源；
        2. 反查 URL 必须与既有来源之一指向**同一个制品**（见 `_artifact_key`：
           同域同路径，blob 页与 raw 字节流算同一个）。只比注册域会被批量误用——
           一次传多篇论文的 claim + 一个 check-url，域全对却把别人的证据记到自己头上。
        """
        wanted = {c.strip() for c in claim_ids if c and c.strip()}
        if not wanted or not check_url.strip():
            return 0
        entries = list(_iter_entries(self.entries_path))
        claims = {e['id']: e for e in entries
                  if e.get('type') == 'claim' and e.get('id')}
        src_hosts: Dict[str, set] = {}
        src_urls: Dict[str, set] = {}
        for e in entries:
            if e.get('type') == 'source' and e.get('claim_id'):
                src_hosts.setdefault(e['claim_id'], set()).add(
                    _artifact_key(e.get('url', '')))
                src_urls.setdefault(e['claim_id'], set()).add(
                    str(e.get('url', '')))
        check_host = _artifact_key(check_url)
        targets = []
        for cid in wanted:
            c = claims.get(cid)
            if not c or c.get('type') != 'claim':
                continue
            flag_hits = scan_untrusted(str(c.get('text', '')))
            if flag_hits:
                print(f"拒绝 verify-primary：claim {cid} 命中 L3 注入模式"
                      f"（{'、'.join(flag_hits)}）——归属型反查不能给注入内容背书；"
                      f"甄别后 set-status --text 重写原文再试", file=sys.stderr)
                continue
            hosts = src_hosts.get(cid, set())
            if not hosts:
                print(f"拒绝 verify-primary：claim {cid} 无任何来源，"
                      f"归属型断言也必须指向一个制品", file=sys.stderr)
                continue
            if any(_same_url(check_url, u) for u in src_urls.get(cid, set())):
                print(f"拒绝 verify-primary：claim {cid} 的反查 URL 与账本里已有的"
                      f"来源是同一条，重填它没有任何验证动作——换一个通道"
                      f"（同一篇论文的 /pdf、/html、OAI 接口，或同一文件的 raw / "
                      f"REST API）再报", file=sys.stderr)
                continue
            if check_host not in hosts and _clean_url(check_url) not in {
                    e.get('target') for e in entries
                    if e.get('type') == 'identity' and e.get('claim_id') == cid}:
                print(f"拒绝 verify-primary：claim {cid} 的反查制品 "
                      f"{check_host!r} 不在其来源制品 {sorted(hosts)} 内，"
                      f"也没有 link-identity 判同记录 —— 反查必须打在同一个制品上"
                      f"（跨标识符先跑 link-identity 拿第三方凭据）",
                      file=sys.stderr)
                continue
            targets.append(cid)
        if not targets:
            return 0
        changed = self.set_status(targets, 'verified',
                                  note=f'Lead 反查（{method or "unspecified"}）：'
                                       f'{check_url}',
                                  extra={'evidence_tier': 'B',
                                         'verify_method': method,
                                         'verified_via': 'verify_primary'})
        for cid in targets:
            self.add_source(cid, check_url, title=check_title, tier=1)
        return changed

    # ------------------------------------------------------------------
    # 合并（子 Agent 产物）
    # ------------------------------------------------------------------
    def _own_paths(self) -> set:
        """账本与护栏自己写出来的文件——归并扫目录时要跳过，按路径认不按文件名。

        子 Agent 的分片可以叫任何名字，包括恰好叫 ledger.jsonl；只按名字跳会把真分片丢掉。
        留痕账 injection_log.jsonl 也算自己的：它写在会话根或账本目录两处（与
        guard.load_log 同规格），实测一轮调研里它的 13 行被 merge 逐条计入"拒收"，
        "收到 8 份分片"比真实的 7 份多 1——Lead 按份数核对时每次都像有路子上报了废分片。
        """
        sess = self.root.parent if self.root.name == 'ledger' else self.root
        return {os.path.normcase(str(p.resolve()))
                for p in (self.entries_path, self.evidence_path, sess / 'session.json',
                          self.root / INJECTION_LOG, sess / INJECTION_LOG)}

    def merge(self, src_dir: str, claim_cap: Optional[int] = None) -> Tuple[int, int]:
        """合并 src_dir 下的全部子产物（.jsonl / .json），按 id 去重。

        src_dir 也可以是单个分片文件——把文件路径写成目录路径是最常见的误用，
        原先它对文件与不存在都回 "0 条 + 合并完成"，Lead 分不清"子 Agent 真没产出"
        和"我路径写错了"。

        返回 (新增 claim 数, 新增 source 数)；去重/拒收计数记在 self.last_merge，
        让"有多少噪声被挡在门外"看得见，而不是静默变少。
        """
        src = Path(src_dir)
        cap = self.SHARD_CLAIM_CAP if claim_cap is None else int(claim_cap)
        stats = {'files': 0, 'claims': 0, 'sources': 0, 'deduped': 0, 'rejected': 0,
                 'trails': 0}
        self.last_merge = stats
        if not src.exists():
            raise FileNotFoundError(
                f'分片路径不存在: {src}'
                f'（--dir 传放分片的目录，或直接传单个 .json/.jsonl 文件）')
        if src.is_file():
            files = [src]
        else:
            # --dir 与 --session 同目录是 SKILL.md 写的标准用法，此时 rglob 会扫到
            # 账本自己的文件——它们是合并的结果，不是子 Agent 的产物
            own = self._own_paths()
            candidates = [f for f in sorted(src.rglob('*.jsonl')) + sorted(src.rglob('*.json'))
                          if os.path.normcase(str(f.resolve())) not in own]
            # 留痕账（含各维度自留的 D5-injection.jsonl 这一族）不是分片：它们记录的是
            # "谁尝试了什么"，逐条按 claim 判形状必然全被拒收，还会把份数顶得对不上派发路数。
            # 只跳留痕账实际待的那一层（账本目录与会话目录直属）：子目录里叫这个名字的文件
            # 按 v6.15.4 的教训是真分片，按名字全域跳会把产物静默吞掉。
            trail_dirs = {self.root.resolve(),
                          (self.root.parent if self.root.name == 'ledger'
                           else self.root).resolve()}
            trails = [f for f in candidates
                      if is_audit_trail(f.name) and f.parent.resolve() in trail_dirs]
            self.last_merge['trails'] = len(trails)
            files = [f for f in candidates if f not in trails]
        stats['files'] = len(files)
        if not files:
            print(f'{src} 下没有 *.json / *.jsonl 分片，本次没有可合并的子产物',
                  file=sys.stderr)
        existing = self._ids()
        existing_src = existing_sources(self.root)
        rejects: Dict[Tuple[str, str], int] = {}
        per_file: Dict[str, int] = {}     # 每份分片收进账本的 claim 数（产能告警用）

        def reject(fname: str, reason: str):
            stats['rejected'] += 1
            rejects[(fname, reason)] = rejects.get((fname, reason), 0) + 1

        for f in files:
            if f.name == self.EVIDENCE:
                continue                       # 证据不是结论，永不进 claim/source 表
            items, errors = _load_shard(f)
            for msg in errors:
                reject(f.name, msg)
            for item in items:
                if not isinstance(item, dict):
                    reject(f.name, '记录不是 JSON 对象')
                    continue
                typ = item.get('type')
                if typ == 'evidence':
                    continue
                elif typ == 'claim':
                    if not str(item.get('text') or '').strip():
                        reject(f.name, 'claim 缺 text，空断言不进账本')
                        continue
                    # 上限量的是"这个维度写了多少条"，与是否首次合并无关：
                    # 重跑 merge 时全部走去重通道，按"新增入账"计数就会一声不响
                    per_file[f.name] = per_file.get(f.name, 0) + 1
                    if item.get('id') in existing:
                        stats['deduped'] += 1
                        continue
                    # 缺 status 一律 pending：合并动作不能自己批准结论
                    self.add_claim(
                        claim=item.get('text', ''), topic=item.get('topic', 'general'),
                        status=item.get('status') or 'pending',
                        perspective=item.get('perspective', 'general'),
                        confidence=item.get('confidence', 0.5),
                        claim_id=item.get('id'), note=item.get('note', ''),
                        scope=item.get('scope', ''),
                        # v6.158.11：分片里的断言类型与叶子归属一路带下去
                        # （之前 merge 只抄了 scope/note 这些，claim_type 与 leaf_id 丢了）
                        claim_type=str(item.get('claim_type') or ''),
                        leaf_id=str(item.get('leaf_id') or ''),
                        # v6.161.0：分片透传 verified 仍保留（老流程兼容），但落
                        # 审计字段标明它不是经 set_status 护栏升级的。
                        verified_via='merge_shard',
                    )
                    existing.add(item.get('id'))    # 同一份产物里重复 id 也算去重
                    stats['claims'] += 1
                elif typ == 'source':
                    cid = str(item.get('claim_id', ''))
                    url = str(item.get('url', ''))
                    if not cid:
                        reject(f.name, 'source 缺 claim_id，不知道这条来源支撑谁')
                        continue
                    if not _is_traceable(url):
                        reject(f.name, f'来源 {url[:60] or "(空)"} 点不回原文，是假溯源')
                        continue
                    key = (cid, url)
                    if key in existing_src:
                        stats['deduped'] += 1
                        continue
                    # v6.158.3：分片里给了 content（正文节选）就一路传下去 —— 账本据此
                    # 存 content_head，provenance 的正文近重复 / 自报转载、freshness 的
                    # 日期与效力标注才看得见它。没给就空着，不拿标题冒充正文。
                    self.add_source(cid, url, item.get('title', ''),
                                    item.get('tier'), item.get('craap_score'),
                                    content=str(item.get('content')
                                                or item.get('content_head') or ''),
                                    declared_origin=str(item.get('declared_origin') or ''))
                    existing_src.add(key)
                    stats['sources'] += 1
                else:
                    reject(f.name, '记录没有 type 字段：逐条记录要写 '
                                   '"type": "claim" / "source"，或用 '
                                   '{"claims": [...], "sources": [...]} 容器')
        for (fname, reason), n in sorted(rejects.items()):
            tail = f'（{n} 条）' if n > 1 else ''
            print(f'拒收 {fname}: {reason}{tail}', file=sys.stderr)
        for fname, n in sorted(per_file.items()):
            if n > cap:
                print(f'[WARN] {fname} 收到 {n} 条 claim，超每维度上限 '
                      f'{cap} 条：条数本身不进 verified 分子，只会把覆盖率'
                      '分母撑大。挑最硬的 '
                      f'{cap} 条留下（要带逐字引文），其余删除或按子主题拆维度'
                      '重派，别放着等发布门来问', file=sys.stderr)
                stats['over_cap'] = stats.get('over_cap', 0) + 1
        return stats['claims'], stats['sources']

    def _ids(self) -> set:
        return {e['id'] for e in self._all() if e.get('type') == 'claim'}

    # ------------------------------------------------------------------
    # 读取 / 统计
    # ------------------------------------------------------------------
    def _all(self) -> List[Dict[str, Any]]:
        return list(_iter_entries(self.entries_path))

    def claims(self, topic: Optional[str] = None) -> List[Dict[str, Any]]:
        out = [e for e in self._all() if e.get('type') == 'claim'
               and (topic is None or e.get('topic') == topic)]
        out.sort(key=lambda e: e.get('created_at', ''))
        return out

    def sources_for_claim(self, claim_id: str) -> List[Dict[str, Any]]:
        return [e for e in self._all()
                if e.get('type') == 'source' and e.get('claim_id') == claim_id]

    def sources(self) -> List[Dict[str, Any]]:
        """全部来源条目（v6.143：证据三色分级要一次性拿全，逐 claim 查会 O(n²)）。"""
        return [e for e in self._all() if e.get('type') == 'source']

    def supports(self, claim_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """全部 support 记录（可滤 claim）——claim→source→quote→span 关联（v6.158.14）。"""
        out = [e for e in self._all() if e.get('type') == 'support'
               and (claim_id is None or e.get('claim_id') == claim_id)]
        out.sort(key=lambda e: e.get('created_at', ''))
        return out

    def domains_by_claim(self, claim_ids: Optional[Iterable[str]] = None) -> Dict[str, List[str]]:
        """每条 claim 的**独立注册域**清单（v6.142 缺口判据的唯一口径）。

        为什么单独立这一个方法：`needs_cross_verification` 里那段算法是"档 B
        一致性"的判据（同域不同入口算一个来源），v6.142 的 drill 也要拿同一口径
        判"这条 claim 是不是只有 1 个独立来源"。两处各写一遍，迟早一处改了另一处
        没改，于是门禁说"已跨域"、drill 说"还缺"——同一条 claim 两个结论。
        所以口径收在这里，两边都调它。
        """
        wanted = {str(c) for c in (claim_ids or []) if c} or None
        out: Dict[str, List[str]] = {}
        for e in self._all():
            if e.get('type') != 'source':
                continue
            cid = str(e.get('claim_id') or '')
            if not cid or (wanted is not None and cid not in wanted):
                continue
            host = _registered_domain(e.get('url', ''))
            if not host:
                continue
            doms = out.setdefault(cid, [])
            if host not in doms:
                doms.append(host)
        for doms in out.values():
            doms.sort()
        return out

    def needs_cross_verification(self) -> List[Dict[str, Any]]:
        """逐条列出"只挂了一个注册域"的待验证 claim（v6.50）。

        `status()` 只按主题报总数与覆盖率，不指出**具体哪些 claim 只差一个跨域
        来源就能升 verified**。v6.49 实跑里 Lead 是人工翻82 条 claim、逐个查
        注册域，才判断出该派 D3X/D2X 两轮交叉补强——本该是机械输出。

        口径与档 B 一致：用 `_registered_domain()`——它把 `api.github.com` 与
        `github.com` 归一为同一域，因为同一份制品有仓库页 / REST API / raw 字节流
        三个合法入口，那是**一个**来源而不是三个。只统计 pending / supplementing：
        verified 已经过验证，conflict 是有意的对立面，两者都不该出现在待补清单里。

        （v6.50.1 修：初版这里另写了一个只剥 `www.` 的粗筛，把 `api.github.com`
        当成独立域，于是 `api.github.com` + `github.com` 这种同源配对被误判成
        "已跨域"——`needs_cross_verification` 会虚报孤证已解除。门禁口径只有一个，
        不许自己另立一套。）

        Returns:
            [{'claim_id', 'topic', 'domains', 'source_count', 'need_more_domains'}]
        """
        domains_by_claim: Dict[str, set] = {
            cid: set(doms) for cid, doms in (self.domains_by_claim() or {}).items()}

        out: List[Dict[str, Any]] = []
        for e in self._all():
            if e.get('type') != 'claim':
                continue
            if e.get('status') not in ('pending', 'supplementing'):
                continue
            cid = str(e.get('id') or '')
            doms = domains_by_claim.get(cid) or set()
            if len(doms) >= 2 or not doms:
                continue
            out.append({
                'claim_id': cid,
                'topic': e.get('topic', 'general'),
                'domains': sorted(doms),
                'source_count': len(doms),
                'need_more_domains': 2 - len(doms),
            })
        return out

    def status(self, topic: Optional[str] = None) -> Dict[str, Any]:
        """按 topic 统计状态与证据充分性。"""
        topics: Dict[str, Dict[str, Any]] = {}
        for e in self._all():
            if e.get('type') != 'claim':
                continue
            if topic is not None and e.get('topic') != topic:
                continue
            t = topics.setdefault(e.get('topic', 'general'), {
                'claims': 0, 'verified': 0, 'conflict': 0, 'supplementing': 0,
                'pending': 0, 'source_urls': set(), 'topics': set(),
            })
            t['claims'] += 1
            st = e.get('status', '')
            if st in t:
                t[st] += 1
        # 补来源统计（独立 URL 集合）
        src_map: Dict[str, set] = {}
        for e in self._all():
            if e.get('type') != 'source':
                continue
            cid = e.get('claim_id', '')
            url = e.get('url', '')
            src_map.setdefault(cid, set()).add(url)
        claim_topic = {e['id']: e.get('topic', 'general')
                       for e in self._all() if e.get('type') == 'claim'}
        for cid, urls in src_map.items():
            top = claim_topic.get(cid)
            if top in topics:
                topics[top]['source_urls'].update(urls)

        result = {}
        for t, s in topics.items():
            n = max(s['claims'], 1)
            # v6.4：独立来源用语义指纹去重（同一通稿跨站转载只算 1），
            # 取代 URL 并集计数——旧法把 N 个转载站当作 N 个独立来源
            verified_claims = [e for e in self.claims(t)
                               if e.get('status') == 'verified']
            insufficient = []
            for c in verified_claims:
                srcs = [{'title': src.get('title', ''), 'url': src.get('url', ''),
                         'tier': src.get('tier')}
                        for src in self.sources_for_claim(c['id'])]
                if effective_independent_count(srcs) < 2:
                    insufficient.append(c['id'])
            result[t] = {
                'claims': s['claims'],
                'verified': s['verified'],
                'conflict': s['conflict'],
                'supplementing': s['supplementing'],
                'pending': s['pending'],
                'independent_sources': len(s['source_urls']),   # 原始 URL 数（参考）
                'effective_sources': sum(
                    effective_independent_count(
                        [{'title': src.get('title', ''), 'url': src.get('url', ''),
                          'tier': src.get('tier')}
                         for src in self.sources_for_claim(c['id'])])
                    for c in self.claims(t)),
                'coverage': round(s['verified'] / n, 2),
                'sufficient': (s['verified'] >= 1 and not insufficient
                               and len(s['source_urls']) >= 2),
                'insufficient_claim_ids': insufficient,
            }
        if topic is not None:
            return result.get(topic, {})
        return result

    def export_json(self, path: Optional[str] = None) -> Dict[str, Any]:
        """导出为完整 JSON（供 validate_report 与报告引用锚定使用）。

        v6.3：为每条 source 注入稳定编号 primary_index（1 起始，按写入顺序），
        报告 [N] 引用与校验门反查共用此编号，实现"引用→具体来源 URL"强契约。
        """
        all_entries = self._all()
        claims = [e for e in all_entries if e.get('type') == 'claim']
        sources = []
        url_num: Dict[str, int] = {}
        for e in (e for e in all_entries if e.get('type') == 'source'):
            e = dict(e)
            key = (e.get('url') or '').strip()
            # v6.116：同 URL 复用同一编号——同一新闻稿被两条 claim 各登记一次时，
            # 登记表不再出现两行同 URL、状态互相矛盾的编号（R2 审计实证：
            # Gartner 40% 一侧 verified 一侧 pending）。
            if key and key in url_num:
                e['primary_index'] = url_num[key]
                e['duplicate_of'] = url_num[key]
            else:
                e['primary_index'] = len(url_num) + 1
                if key:
                    url_num[key] = e['primary_index']
            sources.append(e)
        data = {
            'exported_at': _now(),
            'stats': self.status(),
            'claims': claims,
            'sources': sources,
        }
        if path:
            Path(path).write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        return data

    def export_md(self, path: Optional[str] = None) -> str:
        """导出为 Markdown（按 topic 分组，claim + sources 表格）。"""
        lines = ['# 证据账本（Research Ledger）', '', f'导出时间：{_now()}', '']
        st = self.status()
        lines += ['| 子主题 | claims | verified | conflict | 独立来源 | 覆盖 | 充分 |',
                  '|--------|--------|----------|----------|----------|------|------|']
        for t, s in sorted(st.items()):
            lines.append(f"| {t} | {s['claims']} | {s['verified']} | {s['conflict']} "
                         f"| {s['independent_sources']} | {s['coverage']} | {'[OK]' if s['sufficient'] else '[WARN]'} |")
        lines.append('')
        for topic in sorted(set(c['topic'] for c in self.claims())):
            lines += [f"## {topic}", '']
            for c in self.claims(topic):
                lines.append(f"- [{c['id']}] **{c['text']}**"
                             f"（状态:{c['status']} 视角:{c['perspective']} 置信:{c['confidence']}）")
                for s in sorted(self.sources_for_claim(c['id']), key=lambda x: x['tier']):
                    lines.append(f"  - Tier{s['tier']} [{s['title'] or s['url']}]({s['url']})"
                                 + (f" CRAAP:{s['craap_score']}" if s.get('craap_score') is not None else ''))
            lines.append('')
        md = '\n'.join(lines)
        if path:
            Path(path).write_text(md, encoding='utf-8')
        return md


def existing_sources(root: Path) -> set:
    """已存在的 (claim_id, url) 集合（供 merge 去重）。"""
    out = set()
    if (root / ResearchLedger.ENTRIES).exists():
        for e in _iter_entries(root / ResearchLedger.ENTRIES):
            if e.get('type') == 'source':
                out.add((e.get('claim_id', ''), e.get('url', '')))
    return out


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _normalize_raw_after_merge(ledger):
    """v6.125（B9 写侧规范化）：merge 后自动对 raw/*.txt 去标签写回。

    子 Agent 引文来自渲染文本，raw 存 curl HTML 壳——跨形态比对假 MISS
    （R1-R4 四轮实证）。规范化后存档与引文形态天然一致，--demote 降级量
    降至接近 0。原始存 .bak 不丢。
    """
    import re as _re
    from html.parser import HTMLParser as _HP
    import html as _h

    root_resolved = Path(ledger.root).resolve()
    sess = root_resolved.parent if root_resolved.name == 'ledger' else root_resolved
    raw_dir = sess / 'raw'
    if not raw_dir.is_dir():
        return
    n_normalized = 0

    class _TE(_HP):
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

    for f in sorted(raw_dir.glob('*.txt')):
        body = f.read_text(encoding='utf-8', errors='replace')
        if not _re.search(r'<(html|div|body|table|p)[\s>]', body[:4000], _re.I):
            continue
        p = _TE()
        p.feed(body)
        text = _h.unescape('\n'.join(p.parts))
        text = _re.sub(r'\n{3,}', '\n\n', text)
        text = _re.sub(r' {2,}', ' ', text)
        backup = f.with_suffix('.html.bak')
        if not backup.exists():
            f.rename(backup)
            f.write_text(text, encoding='utf-8')
            n_normalized += 1
    if n_normalized:
        print(f'[FILE] raw 规范化：{n_normalized} 个文件去标签写回（原始存 .bak）',
              file=sys.stderr)


def _main(argv: Optional[List[str]] = None) -> int:
    args = argv if argv is not None else sys.argv[1:]

    def _value(name: str) -> str:
        """取 `name` 的值；值缺了、或长得像另一个选项，都必须在这里停住。

        v6.71（端到端验收实测）：旧版 `args[args.index(name) + 1]` 有两种静默失败——

        ① `--session` 出现在末尾 → 越界抛裸 IndexError traceback；
        ② `--session --text "..."` → 值取到了下一个选项名，于是**创建了一个
           叫 `--text` 的目录**并把账本写进去，全程 exit 0 且打印成功回执。

        ②比崩溃更糟：调用方看到的是"写成功了"，账本"有数据"，一路走到下游
        才被告知"账本为空"。参数拼接出错（shell 变量落空、脚本里少一个 $）是
        常态，不是边角，所以这里按"错一个就停"处理，不猜用户想说什么。
        """
        if name not in args:
            return ''
        i = args.index(name)
        if i + 1 >= len(args):
            print(f'{name} 后面缺值：应写成 {name} <...>', file=sys.stderr)
            sys.exit(2)
        val = args[i + 1]
        if len(val) > 1 and val.startswith('-'):
            # 措辞必须中性：_value 是所有选项共用的，_value 的上一版这里写死了
            # "不是路径 / <目录>"，于是 `--url` 落空时会提示"该收目录"——
            # 报错内容本身在说错的话，比不报错更容易把人带偏。
            print(
                f'{name} 的值是 {val!r}——那看起来是下一个选项，不是 {name} 该收的值。\n'
                f'常见成因：shell 变量落空（PowerShell 里 $L= 少写了 $），'
                f'于是 {val} 顶上来占了 {name} 的位置。\n'
                f'正确写法：{name} <值> {val} <值>（{name} 后面必须紧跟真实取值）',
                file=sys.stderr)
            sys.exit(2)
        return val

    def _session():
        """本脚本的账本目录。

        v6.72：加 `--ledger` 作为主名。`--session` 继续有效，但要说清它收的
        其实是**账本目录**不是会话目录——`ResearchLedger.root` 直接等于它，
        `entries_path = root / 'ledger.jsonl'`。这个名字从一开始就不副实，
        而 guard.py 的 `--session` 收的确实是会话目录。两个同名不同义的东西并存，
        正是"三副面孔"的来源。
        """
        v = _value('--ledger') or _value('--session')
        if not v:
            print('缺少账本目录：--ledger <目录>（--session 是旧名，等价）',
                  file=sys.stderr)
            sys.exit(2)
        return v

    def _opt(name: str, default: str = '') -> str:
        return _value(name) or default

    if not args or args[0] in ('-h', '--help'):
        print(__doc__)
        print('''\n用法:
  python ledger.py init --ledger <dir>          # --session <dir> 是旧名，等价
  python ledger.py add-claim --ledger <dir> --text <claim> [--topic <t>] [--status <s>]
                    [--perspective <p>] [--confidence <0-1>] [--id <id>] [--note <n>]
                    [--claim-type <type>] [--leaf-id <L1>] [--slots-json '{"槽": "值"}']
                    # --claim-type：断言类型（policy_rule/general/…，缺省按 general 判证据）
                    # --leaf-id：归属的叶子问题 id —— 给了 any_claim / verified_claim* /
                    # primary_claim 四条需求判据才判得了这个叶子
                    # --slots-json：政策六槽的取值（policy profile 扩展，槽名见 profile）
  python ledger.py add-source --ledger <dir> --claim-id <id> --url <u>
                    [--title <t>] [--tier <1-4>] [--craap <score>]
                    [--content <正文节选，≤400 字>]  # 给了才判得出根源/时效
                    # --url 只收 http(s) 绝对地址：站内相对链接、javascript:、
                    # "见前面报告"这类点不回原文的一律退 2 拒收，不占引用编号
  python ledger.py add-support --ledger <dir> --claim-id <id> --url <u>
                    --quote "<逐字片段>" [--raw-file <path>] [--raw-ref <ref>] [--slot <槽名>]
                    # Claim→Source→Quote→Span：挂了这条 claim 已登记的来源才收；
                    # --raw-file 给了才定位 span（引用坐标系=冻结规范化文本，带 text_sha256）
                    # --slot：这条引文锚定政策六槽的哪一槽（doc_number / effective_at / …）
  python ledger.py status --ledger <dir> [--topic <t>]
                    # 无 --topic：{"topics": {主题: 明细}, "totals": {全局合计}}
                    # 有 --topic：只出该主题的明细；主题名打错会列出现有主题并退 2
  python ledger.py set-status --ledger <dir> --claim-id <id>[,<id>...]
                    [--status <s>] [--note <n>] [--text <就地更正后的 claim 原文>]
                    # --status 与 --text 至少给一个；只给 --text 时状态原样不动
                    # 升 verified 时，原文行首自标【未复核】/【待办】的条目点名拒绝
                    # （登记待办不是结论，来源数再多也判不实；先核实再 --text 去掉标记）
  python ledger.py verify-primary --session <dir> --claim-id <id>[,<id>...] \
      --check-url <一手制品URL> [--check-title <t>] [--method repo_health]
  python ledger.py content-identity --session <dir> --claim-id <id>[,...] \
      --anchor <账本已有来源URL> --target <另一主机的同一内容URL>
                    # 跨主机判同（文档站页面↔仓库源文件）：凭这条 claim 的逐字片段
                    # 在两侧正文都命中；指错文件、空壳页、纯转述一律拒
  python ledger.py merge --session <dir> --dir <src_dir|分片文件>
                    # 递归收 *.json/*.jsonl（--dir 给单个文件也认）；只收 UTF-8 分片，
                    # 编码不对/路径不存在都点名回话，不会静默报"0 条"
                    # 记录形状两种都认：
                    # 逐条 {"type":"claim","id","text","topic"} /
                    #      {"type":"source","claim_id","url","title","tier"}
                    # 容器 {"claims":[...], "sources":[...]}（容器内可省 type）
  python ledger.py export --session <dir> [--format json|md] [--out <path>]''')
        return 0

    cmd = args[0]
    session = _session()
    ledger = ResearchLedger(session)

    if cmd == 'init':
        ledger.init()
        print(f'已初始化账本: {session}')
        return 0

    if cmd == 'add-claim':
        ledger.init()
        if '--text' not in args:
            print('缺少 --text <claim>', file=sys.stderr)
            return 2
        slots = None
        slots_raw = _opt('--slots-json')
        if slots_raw:
            try:
                slots = json.loads(slots_raw)
            except ValueError:
                print('--slots-json 不是合法 JSON', file=sys.stderr)
                return 2
            if not isinstance(slots, dict):
                print('--slots-json 必须是对象（{"槽名": "值"}）', file=sys.stderr)
                return 2
        # v6.159.0（自评 P1）：创建时不许直接写 verified——verified 必须走
        # set-status / verify-primary 的护栏（独立来源、逐字对账等），
        # 否则 add-claim 就是一条绕过验证的旁路（探针 C4）。
        _status = _opt('--status', 'pending')
        if str(_status).strip().lower() == 'verified':
            print('[ERROR] add-claim 不接受 --status verified：'
                  '请先用 pending 建 claim、挂来源，再用 set-status / verify-primary '
                  '通过校验护栏后转 verified', file=sys.stderr)
            return 2
        entry = ledger.add_claim(
            claim=args[args.index('--text') + 1],
            topic=_opt('--topic', 'general'),
            status=_status,
            perspective=_opt('--perspective', 'general'),
            confidence=float(_opt('--confidence', '0.5')),
            claim_id=_opt('--id', '') or None,
            note=_opt('--note', ''),
            scope=_opt('--scope', ''),
            claim_type=_opt('--claim-type', ''),
            leaf_id=_opt('--leaf-id', ''),
            slots=slots,
        )
        print(json.dumps(entry, ensure_ascii=False))
        return 0

    if cmd == 'add-source':
        ledger.init()
        cid = _opt('--claim-id')
        url = _opt('--url')
        if not cid or not url:
            print('缺少 --claim-id / --url', file=sys.stderr)
            return 2
        try:
            entry = ledger.add_source(
                claim_id=cid, url=url, title=_opt('--title'),
                tier=int(_opt('--tier')) if _opt('--tier') else None,
                craap_score=float(_opt('--craap')) if _opt('--craap') else None,
                # v6.158.3：正文节选（可省）。给了才存 content_head —— 根源/时效按正文判
                content=_opt('--content'),
                # v6.158.7：页面自报的转载出处（可省）。给了才判得出 syndicated
                declared_origin=_opt('--declared-origin'),
            )
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return 2
        print(json.dumps(entry, ensure_ascii=False))
        return 0

    if cmd == 'add-support':
        ledger.init()
        cid = _opt('--claim-id')
        url = _opt('--url')
        quote = _opt('--quote')
        if not cid or not url or not quote:
            print('缺少 --claim-id / --url / --quote', file=sys.stderr)
            return 2
        try:
            entry = ledger.add_support(
                cid, url, quote,
                raw_file=_opt('--raw-file'), raw_ref=_opt('--raw-ref'),
                slot=_opt('--slot'))
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return 2
        print(json.dumps(entry, ensure_ascii=False))
        return 0

    if cmd == 'link-identity':
        try:
            ledger.require()
        except FileNotFoundError as e:
            print(str(e), file=sys.stderr)
            return 2
        ids = [i.strip() for i in _opt('--claim-id').split(',') if i.strip()]
        n = ledger.link_identity(ids, _opt('--anchor'), _opt('--target'))
        if n:
            print(f"判同 {n} 条 claim：{ids} —— 凭据已落账（type=identity），"
                  f"现在可以对目标 URL 跑 verify-primary")
            return 0
        print("判同 0 条：没写任何 identity 记录（原因见上方拒绝信息）", file=sys.stderr)
        return 1

    if cmd == 'content-identity':
        try:
            ledger.require()
        except FileNotFoundError as e:
            print(str(e), file=sys.stderr)
            return 2
        ids = [i.strip() for i in _opt('--claim-id').split(',') if i.strip()]
        n = ledger.content_identity(ids, _opt('--anchor'), _opt('--target'))
        if n:
            print(f"内容判同 {n} 条 claim：{ids} —— 逐字片段已在两侧正文命中，凭据落账"
                  f"（type=identity），现在可以对目标 URL 跑 verify-primary")
            return 0
        print("判同 0 条：没写任何 identity 记录（原因见上方拒绝信息）", file=sys.stderr)
        return 1

    if cmd == 'verify-primary':
        try:
            ledger.require()
        except FileNotFoundError as e:
            print(str(e), file=sys.stderr)
            return 2
        ids = [i.strip() for i in _opt('--claim-id').split(',') if i.strip()]
        check_url = _opt('--check-url')
        if not ids or not check_url:
            print('缺少 --claim-id / --check-url', file=sys.stderr)
            return 2
        changed = ledger.verify_primary(
            ids, check_url, check_title=_opt('--check-title'),
            method=_opt('--method'))
        print(f'档 B 升级 {changed} 条 claim（反查：{check_url}）')
        return 0 if changed else 1

    if cmd == 'set-status':
        try:
            ledger.require()
        except FileNotFoundError as e:
            print(str(e), file=sys.stderr)
            return 2
        ids = [i.strip() for i in _opt('--claim-id').split(',') if i.strip()]
        status, text, scope = _opt('--status'), _opt('--text'), _opt('--scope')
        if not ids:
            print('缺少 --claim-id', file=sys.stderr)
            return 2
        if not status and not text and not scope:
            print('缺少 --status（改状态）、--text（就地更正原文）或 --scope（补成立范围），'
                  '至少给一个', file=sys.stderr)
            return 2
        changed = ledger.set_status(ids, status or None, note=_opt('--note'),
                                    text=text,
                                    extra={'scope': _one_line(scope)} if scope else None)
        print(f'已更新 {changed} 条 claim'
              + (f' → {status}' if status else '')
              + ('（原文已就地更正）' if text else '')
              + ('（已补成立范围）' if scope else ''))
        return 0 if changed else 1

    if cmd == 'status':
        topic = _opt('--topic', '') or None
        # v6.50：--needs-cross 把"该补交叉验证的孤证"逐条打出来。
        # status 只报主题总数，Lead 得人工翻 claim 才知道哪几条只差一个跨域
        # 来源——v6.49 实跑里就是这么人工找出 D3X/D2X 两轮补强目标的。
        if '--needs-cross' in args:
            gaps = ledger.needs_cross_verification()
            if topic is not None:
                gaps = [g for g in gaps if g['topic'] == topic]
            if not gaps:
                print('没有待补交叉验证的孤证'
                      '（每条待验证 claim 都已挂 ≥2 个不同注册域，或本身无来源）')
                return 0
            print(f'待补交叉验证：{len(gaps)} 条 claim 只挂了一个注册域，'
                  f'补一个不同域的独立来源即可升 verified\n')
            for g in gaps:
                print(f"  {g['claim_id']}  [{g['topic']}]  "
                      f"已有：{'、'.join(g['domains'])}  "
                      f"还差 {g['need_more_domains']} 个不同域")
            return 0
        data = ledger.status(topic)
        if topic is not None:
            if not data:
                names = ', '.join(sorted(ledger.status())) or '（账本里还没有 claim）'
                print(f'账本里没有主题「{topic}」，现有主题：{names}', file=sys.stderr)
                return 2
            print(json.dumps(data, ensure_ascii=False, indent=2))
            return 0
        # 固定信封：主题明细放 topics，全局合计放 totals。
        # 只改 CLI 出口——进程内 status() 仍是主题字典，发布门按它迭代主题。
        untrusted = sum(1 for e in _iter_entries(ledger.entries_path)
                        if e.get('type') == 'claim' and e.get('untrusted'))
        claims = sum(s.get('claims', 0) for s in data.values())
        verified = sum(s.get('verified', 0) for s in data.values())
        totals = {
            'topics': len(data),
            'claims': claims,
            'verified': verified,
            'conflict': sum(s.get('conflict', 0) for s in data.values()),
            'supplementing': sum(s.get('supplementing', 0) for s in data.values()),
            'pending': sum(s.get('pending', 0) for s in data.values()),
            'untrusted': untrusted,
            'coverage': round(verified / claims, 2) if claims else 0.0,
            'sufficient_topics': sum(1 for s in data.values() if s.get('sufficient')),
            'insufficient_topics': [t for t, s in data.items()
                                    if not s.get('sufficient')],
        }
        print(json.dumps({'topics': data, 'totals': totals},
                         ensure_ascii=False, indent=2))
        return 0

    if cmd == 'merge':
        src = _opt('--dir')
        if not src:
            print('缺少 --dir <src_dir>', file=sys.stderr)
            return 2
        cap_raw = _opt('--claim-cap')
        cap = None
        if cap_raw:
            if not cap_raw.isdigit() or int(cap_raw) <= 0:
                print(f'--claim-cap 要的是正整数（每条/维度），收到 "{cap_raw}"；'
                      f'不带这个参数就按默认 {ResearchLedger.SHARD_CLAIM_CAP} 条',
                      file=sys.stderr)
                return 2
            cap = int(cap_raw)
        try:
            c, s = ledger.merge(src, claim_cap=cap)
        except FileNotFoundError as e:
            print(str(e), file=sys.stderr)
            return 2
        st = ledger.last_merge
        if not st['files']:
            return 0        # 一份分片都没看见，别再打一行像是成功 receipts 的统计
        print(f'合并完成：收到 {st["files"]} 份分片'
              + (f'（另有 {st["trails"]} 份留痕账已排除，不当分片）' if st.get('trails') else '')
              + f'，新增 claim {c} 条，source {s} 条，'
              f'去重 {st["deduped"]} 条，拒收 {st["rejected"]} 条'
              '（拒收＝点不回原文、缺类型或编码不对的记录，不会进账本；逐条原因已按文件名打在 stderr）')
        # v6.125（B9 写侧规范化）：merge 后自动对 raw/*.txt 去标签写回
        # 子 Agent 引文来自渲染文本，raw 存 curl HTML 壳——跨形态比对假 MISS
        # （R1-R4 四轮实证）。规范化后存档与引文形态天然一致，--demote 降级量
        # 降至接近 0。原始存 .bak 不丢。
        _normalize_raw_after_merge(ledger)
        return 0

    if cmd == 'export':
        fmt = _opt('--format', 'json')
        out = _opt('--out', '') or None
        if fmt == 'md':
            print(ledger.export_md(out))
        else:
            data = ledger.export_json(out)
            if not out:
                print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0

    print(f'未知命令: {cmd}', file=sys.stderr)
    return 2


if __name__ == '__main__':
    from console import force_utf8
    force_utf8()
    sys.exit(_main())