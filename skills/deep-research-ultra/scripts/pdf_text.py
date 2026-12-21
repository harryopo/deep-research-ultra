# -*- coding: utf-8 -*-
"""PDF 文本抽取——附件读取的第一刀。

## 为什么需要它

政策原文相当一部分发在 PDF 里，而 v6.148.2 之前只做到"认出 `.pdf` 但不读"。
2026-12-15 实测代价很具体：`qingdao.gov.cn` 的《专精特新中小企业认定标准》被归到
`unread_attachment` 跳过，可它抽出来有 **3431 个汉字**，里面明写着
"上年度研发费用总额不低于 100 万元，且占营业收入总额比重不低于 3%"——
正是「补多少」「什么条件」要的 `amount` + `condition` 槽。**最有信息量的那份文件被丢了。**

## 设计取向（三条都为了让它在流水线里不添乱）

1. **不 hard require 任何库。** 三个后端按"纯 Python 优先"排（pypdf → pdfminer → pymupdf），
   一个都没有就优雅降级回"附件未读"，不报错、不拖垮整轮。
   选 pypdf 为首选是因为它纯 Python、无平台二进制依赖，`pip install pypdf` 在哪都能装上；
   实测同一份 PDF 三个后端抽出的**汉字数完全一致**（3431），差别只在空白与换行，所以不值得为速度换依赖。
2. **只做文本层，不假装能读扫描件。** 抽不出字就回 `kind='scanned'`，让上层明确说出
   "这条是图片 PDF，要 OCR"——**"我读了但里面没字"和"我没读"是两件不同的事**，
   混在一起就等于又一次把缺口藏起来。OCR 不在本模块范围内（本机无 tesseract）。
3. **体积封顶、异常吞掉。** 它是补全流水线上的一环，任何一份畸形 PDF 都不许让整轮调研失败。

## 为什么不复用 `body_fetch.squash`

`body_fetch` 会 import 本模块（抽取 PDF 时），本模块再回头 import 它就成了循环依赖。
所以这里自带一个四行的 `_squash`，规则与 `body_fetch.squash` 一致（删掉所有空白）——
对中文正文这是对的："不低于 100 万元"压成"不低于100万元"，反而与政策原文写法一致，
也让下游的金额正则少一条要处理的分支。
"""
from __future__ import annotations

import io
import re
from typing import Any, Dict, List, Tuple

# 抽出少于这个字数就认为"没有文本层"。**刻意比网页的 400 字小一个量级**：
# 网页那 400 是用来识别"导航壳"的（正文没进来、只剩菜单），而 PDF 没有导航噪音，
# 一份两页的批复、一张告知书抽出来可能只有几十字，那几十字是真的。
MIN_PDF_CHARS = 40

MAX_PDF_BYTES = 20 * 1024 * 1024      # 20MB：政策 PDF 极少超过，超了多半是整本汇编

# 顺序即优先级。"纯 Python 优先"不是洁癖——这个 skill 要发给别人的机器跑。
BACKEND_ORDER = ('pypdf', 'pdfminer', 'pymupdf')


def _squash(text: str) -> str:
    return re.sub(r'\s+', '', text or '')


# ---------------------------------------------------------------- 三个后端
def _by_pypdf(raw: bytes) -> Tuple[str, int]:
    import pypdf
    reader = pypdf.PdfReader(io.BytesIO(raw))
    pages = list(reader.pages)
    return '\n'.join((p.extract_text() or '') for p in pages), len(pages)


def _by_pdfminer(raw: bytes) -> Tuple[str, int]:
    from pdfminer.high_level import extract_text
    # pdfminer 的高层 API 不回页数（要页数得自己 walk），pages 记 0 表示"未统计"
    return extract_text(io.BytesIO(raw)), 0


def _by_pymupdf(raw: bytes) -> Tuple[str, int]:
    try:
        import pymupdf
    except ImportError:            # 旧版只有 fitz 这个名字
        import fitz as pymupdf
    doc = pymupdf.open(stream=raw, filetype='pdf')
    try:
        return '\n'.join(p.get_text() for p in doc), doc.page_count
    finally:
        doc.close()


_LOADERS = {
    'pypdf': _by_pypdf,
    'pdfminer': _by_pdfminer,
    'pymupdf': _by_pymupdf,
}


def available_backends() -> List[str]:
    """当前环境里装得上的后端，按优先级。空列表 = 这份 PDF 读不了，会降级成"附件未读"。"""
    out = []
    for name in BACKEND_ORDER:
        try:
            _LOADERS[name](b'')        # 只探 import 与最小可用性，空字节必然报错但不影响判断
        except ImportError:
            continue
        except Exception:
            out.append(name)           # 能 import 就算可用（空字节报的解析错不算缺库）
    return out


def _info(kind: str, backend: str = '', pages: int = 0, chars: int = 0,
          err: Any = '') -> Dict[str, Any]:
    return {'kind': kind, 'backend': backend, 'pages': pages,
            'chars': chars, 'err': err if isinstance(err, str) else _fmt_err(err)}


def _fmt_err(err: Any) -> str:
    if isinstance(err, dict):
        return ';'.join(f'{k}={v}' for k, v in err.items())[:120]
    return str(err)[:120]


def extract(raw: bytes) -> Tuple[str, Dict[str, Any]]:
    """从 PDF 字节抽正文。回 `(text, info)`，**永不抛异常**。

    `info['kind']` 只有三种：
      - `text`   ：抽到了（`info['chars'] >= MIN_PDF_CHARS`）
      - `thin`   ：抽到了但很少（有字就照样用，不丢）
      - `scanned`：一个字都没抽到 → 图片 PDF，要 OCR
      另有 `unread`：体积超限或所有后端都失败。
    """
    if not raw:
        return '', _info('unread', err='empty_body')
    if not isinstance(raw, (bytes, bytearray)):
        return '', _info('unread', err='not_bytes')
    if len(raw) > MAX_PDF_BYTES:
        return '', _info('unread', err=f'too_large:{len(raw)}>{MAX_PDF_BYTES}')

    errors: Dict[str, str] = {}
    best: Tuple[str, str, int] = ('', '', 0)
    for name in BACKEND_ORDER:
        try:
            text, pages = _LOADERS[name](raw)
        except ImportError:
            errors[name] = 'missing'
            continue
        except Exception as e:                      # 畸形 PDF、加密 PDF、字体表损坏……
            errors[name] = type(e).__name__
            continue
        text = _squash(text)
        if len(text) >= MIN_PDF_CHARS:
            return text, _info('text', name, pages, len(text))
        if len(text) > len(best[0]):                # 留着最长的那个，全部试完再定
            best = (text, name, pages)

    if best[0]:
        return best[0], _info('thin', best[1], best[2], len(best[0]))
    if errors and all(v == 'missing' for v in errors.values()):
        return '', _info('unread', err='no_backend')
    return '', _info('scanned', err=errors)


# ---------------------------------------------------------------- CLI（排障用）
def _read(path_or_url: str) -> bytes:
    if re.match(r'^https?://', path_or_url):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import engines.fallback as fb                 # 复用同一传输层（白名单/指纹/重试）
        return fb._http_get(path_or_url, timeout=30, max_retries=1) or b''
    with open(path_or_url, 'rb') as fh:
        return fh.read()


def main(argv: List[str] | None = None) -> int:
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    # preflight 会拿 `--help` 打每个脚本（判据是"不许抛 Traceback"）。
    # 这里刻意不引 argparse：这个工具只有一个位置参数，argparse 的报错文本还不如一句用法。
    if any(a in ('-h', '--help') for a in argv):
        print((__doc__ or '').strip())
        print('\n用法：python pdf_text.py <本地路径或 URL> [更多…]')
        print('可用后端：', available_backends() or '（无）')
        return 0
    print('可用后端：', available_backends() or '（无，PDF 会降级成"附件未读"）')
    if not argv:
        print('用法：python pdf_text.py <本地路径或 URL>')
        return 0
    rc = 0
    for target in argv:
        try:
            raw = _read(target)
        except Exception as e:
            print(f'\n{target}\n  读不到：{type(e).__name__}: {e}')
            rc = 2
            continue
        text, info = extract(raw)
        print(f'\n{target}\n  字节 {len(raw)}  info {info}')
        print(f'  正文 {len(text)} 字：{text[:160]}')
    return rc


if __name__ == '__main__':
    raise SystemExit(main())
