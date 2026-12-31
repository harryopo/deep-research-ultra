"""宣传页事实核对：页面上的每个数字都要能由代码或注册表推出来。

真实故障：页面曾写"30 个数据源""本机可用 20/32""v6.14"，都是手抄旧文案留下的。
其中"可用 N 个"这类数还根本不该印——它取决于此刻的网络（见 test_v6162）。
所以这里不比对快照，而是把页面声明与注册表实际值对撞。
"""

import re
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

REPO_ROOT = Path(__file__).resolve().parents[4]
PAGE = REPO_ROOT / 'index.html'

import pytest  # noqa: E402


@pytest.fixture(scope='module')
def html():
    assert PAGE.exists(), f'找不到宣传页 {PAGE}'
    return PAGE.read_text(encoding='utf-8')


def _registry():
    from research import build_registry
    return build_registry()


# ------------------------------------------------------------
# 数据源清单：数量与"需配置"标记
# ------------------------------------------------------------

def test_chip_count_matches_registry(html):
    chips = re.findall(r'<span class="chip([^"]*)">([^<]+)</span>', html)
    assert len(chips) == len(_registry().get_all()), \
        '页面上的源数量与注册表不一致'


def test_key_marked_chips_are_exactly_the_required_config_engines(html):
    """虚线框（chip key）＝真的需要配 key 才能用。判据与 --list 同源。"""
    from engines.base import missing_required_config
    chips = re.findall(r'<span class="chip([^"]*)">([^<]+)</span>', html)
    marked = {n.strip().lower() for cls, n in chips if 'key' in cls}
    import os
    reg = _registry()
    env_keys = {k for e in reg.get_all() for k in e.metadata.config_keys}
    saved = dict(os.environ)
    try:
        for k in env_keys:
            os.environ.pop(k, None)
        need = {e.get_name() for e in reg.get_all()
                if missing_required_config(e.metadata)}
    finally:
        os.environ.clear()
        os.environ.update(saved)
    # 页面用商品名（Tavily），注册表用引擎名（tavily）——归一化大小写/空格/连字符后对齐
    def _norm(s):
        return re.sub(r'[\s_\-—（）()]+', '', s.lower())

    assert marked, '一个 key 标记都没有，选择器可能失效了'
    aliases = {_norm(n) for n in need | {'crawl4ai', 'searxng'}}
    for name in marked:
        key = _norm(name)
        assert any(key in n or n in key for n in aliases), \
            f'页面把 {name} 标成需配置，注册表里它并不需要'
    assert len(marked) == len(need), f'页面标了 {len(marked)} 个，实际需要 {len(need)} 个'


def test_layer_totals_match_registry_and_sum_to_chip_count(html):
    chips = re.findall(r'<span class="chip[^"]*">[^<]+</span>', html)
    cnts = [int(x) for x in re.findall(r'<span class="cnt">(\d+) 个</span>', html)]
    assert len(cnts) == 4, f'四层计数没齐：{cnts}'
    assert sum(cnts) == len(chips), f'四层之和 {sum(cnts)} != 清单条数 {len(chips)}'
    import collections
    real = collections.Counter(e.get_layer() for e in _registry().get_all())
    assert cnts == [real[1], real[2], real[3], real[4]], \
        f'页面四层 {cnts} 与注册表 {[real[i] for i in (1,2,3,4)]} 不符'


def test_meta_big_number_matches_registry(html):
    """meta 区大数字是手抄旧文案的高发位——「数据源」曾从 30 漂到 32 没人拦。"""
    m = re.search(r'<strong>(\d+)</strong><span>数据源', html)
    assert m, 'meta 区的「数据源」大数字不见了'
    assert int(m.group(1)) == len(_registry().get_all()), \
        f'meta 大数字写 {m.group(1)}，注册表共 {len(_registry().get_all())} 个'


# ------------------------------------------------------------
# 不许出现"取决于此刻网络"的静态数
# ------------------------------------------------------------

def test_page_does_not_print_a_live_availability_count(html):
    for pat in (r'\b\d+\s*/\s*32', r'当前可用', r'本机可用'):
        assert not re.search(pat, html), f'页面又在印实时可达类计数：{pat}'


# ------------------------------------------------------------
# 版本与测试数：必须与代码一致，且不留旧值
# ------------------------------------------------------------
# 注意：本仓库的版本纪律是「内核版本（SKILL.md frontmatter）打包时才抬，
# CHANGELOG 走细」（见 CHANGELOG v6.97/v6.100 与 preflight.check_metadata
# 判据 1——只要求 SKILL.md 版本在 CHANGELOG 里有对应段，不要求等于 HEAD）。
# 所以这里**故意不设**「CHANGELOG 头 == SKILL.md 版本」的钉子：
# 那会把每次工作提交都逼成立刻抬版本，与纪律相反。
# 2026-10-24 曾误判 6.88≠6.107 为漂移并加了这枚钉，读回 v6.97/v6.100
# 后确认是纪律，已撤回（详见 CHANGELOG v6.109.0 的更正段）。


def test_public_copy_versions_and_paths_match_the_repo(html):
    """对外文案（宣传页 + README）里的版本号和相对路径都得对得上仓库现状。"""
    from research import skill_version
    import json
    shell = json.loads((REPO_ROOT / '.qoder-plugin' / 'plugin.json')
                       .read_text(encoding='utf-8'))['version']
    assert skill_version() in html, \
        f'页面没提当前内核版本 {skill_version()}（改了版本要同步页面）'
    assert shell in html, f'页面没提插件壳版本 {shell}'
    stale = re.findall(r'内核\s*(\d+\.\d+\.\d+)', html)
    assert stale and set(stale) <= {skill_version()}, \
        f'页面残留旧内核版本号 {set(stale) - {skill_version()}}'
    # README 是同一份对外文案的另一半：徽章与标题也停在旧版本过（6.14 而内核已 6.34）
    readme = (REPO_ROOT / 'README.md').read_text(encoding='utf-8')
    badge = re.search(r'version-([0-9]+\.[0-9]+\.[0-9]+)', readme)
    assert badge and badge.group(1) == skill_version(), \
        f'README 徽章是 {badge and badge.group(1)}，当前内核 {skill_version()}'
    major_minor = '.'.join(skill_version().split('.')[:2])
    assert f'v{major_minor}' in readme.splitlines()[0], \
        f'README 标题没跟着版本走：{readme.splitlines()[0]}'
    # v7 把 skill 下沉到 skills/ 子目录，README 里按旧根布局写的链接会点空
    broken = [p for p in set(re.findall(r'\]\((?!https?:|#)([^)#]+)', readme))
              if not (REPO_ROOT / p).exists()]
    assert not broken, f'README 里的相对链接指不到文件：{sorted(broken)}'
    # 安装位必须"替换"而不是"合并"：cp -r / xcopy 会把旧版已删除的文件留在原地，
    # 装完就是"版本号相同、内容不同"的漂移副本
    block = re.search(r'### 方式一.*?```bash(.*?)```', readme, re.S)
    assert block, '找不到方式一的安装命令块'
    assert re.search(r'rm -rf|rsync .*--delete', block.group(1)), \
        '方式一的拷贝命令是合并式的，升级会留下旧版残留文件'
    win = re.search(r'Windows 下([\s\S]{0,200})', readme)
    assert win and re.search(r'/MIR|robocopy', win.group(1)), \
        'Windows 那条也得用替换式拷贝（xcopy 是合并）'
    # 本机实测：/MIR 真同步成功返回的是 3（复制了文件 **且** 删掉目标里多出来的文件），
    # 只写"1 代表复制了文件"会让人把安装成功读成失败
    assert re.search(r'返回码[\s\S]{0,120}(?<!\d)3(?!\d)', win.group(1)), \
        'Windows 那条的返回码说明没覆盖 /MIR 的 3，升级成功会被读成失败'


def test_test_count_matches_what_is_on_disk(html):
    """页面写"N 项测试"就必须等于仓库里真的能收集到的用例数。"""
    m = re.search(r'<strong>(\d+)</strong><span>项测试', html)
    assert m, '页面上的测试数声明不见了'
    claimed = int(m.group(1))
    import subprocess
    out = subprocess.run(
        [sys.executable, '-m', 'pytest', '--collect-only', '-q', '--no-header',
         'tests', str(REPO_ROOT / 'tests'), '-p', 'no:cacheprovider'],
        cwd=SCRIPTS, capture_output=True).stdout.decode('utf-8', 'replace')
    got = re.findall(r'(\d+) tests? collected', out)
    assert got, f'收集用例失败：{out[-300:]}'
    assert claimed == sum(int(x) for x in got), \
        f'页面写 {claimed} 项，实际收集到 {sum(int(x) for x in got)} 项'


# ------------------------------------------------------------
# 链接与结构完整性
# ------------------------------------------------------------

def test_no_unbalanced_tags_or_dead_anchors(html):
    for t in ('div', 'section', 'p', 'span', 'a', 'h1', 'h2', 'h3', 'pre', 'button'):
        o = len(re.findall(r'<%s[\s>]' % t, html))
        c = len(re.findall(r'</%s>' % t, html))
        assert o == c, f'标签不闭合：{t} 开 {o} 闭 {c}'
    ids = set(re.findall(r'id="([^"]+)"', html))
    for h in re.findall(r'href="#([^"]+)"', html):
        assert h in ids, f'页内锚点 #{h} 没有对应元素'


def test_only_expected_external_hosts_are_linked(html):
    hosts = set(re.findall(r'href="https?://([^/"]+)', html))
    allowed = {'github.com', 'fonts.googleapis.com', 'fonts.gstatic.com'}
    assert hosts <= allowed, f'页面出现意外外链：{hosts - allowed}'


def test_install_commands_point_at_paths_that_exist(html):
    for rel in ('skills/deep-research-ultra/requirements.txt',
                'skills/deep-research-ultra/scripts/research.py'):
        assert rel in html, f'页面少了安装命令 {rel}'
        assert (REPO_ROOT / rel).exists(), f'页面让用户执行 {rel}，但仓库里没有这个路径'
    # 页面上的拷贝命令必须是替换式的：合并式落到已有安装位会把旧版已删除的文件留在原地，
    # 装完就是"版本号相同、内容不同"的漂移副本（README 同一处修过，页面是漏网的另一半）
    for m in re.finditer(r'cp -r skills/deep-research-ultra', html):
        head = html[max(0, m.start() - 120):m.start()]
        assert 'rm -rf' in head, '页面里的 cp -r 前面没有 rm -rf，升级会留下旧版残留文件'
    assert 'xcopy' not in html, '页面还在推荐合并式的 xcopy'
    win = re.search(r'robocopy[\s\S]{0,220}', html)
    assert win and '/MIR' in win.group(0), '页面缺 Windows 的替换式拷贝（robocopy /MIR）'
    assert re.search(r'返回码[\s\S]{0,120}(?<!\d)3(?!\d)', win.group(0)), \
        '页面的 robocopy 说明没覆盖 /MIR 的 3，升级成功会被读成失败'


def test_page_ends_cleanly(html):
    assert html.rstrip().endswith('</html>')
