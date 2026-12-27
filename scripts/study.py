"""合并本地分级和参考答案，按已发布题源生成模块统计。"""
from html import escape
from urllib.parse import urlencode
import re
from collections import defaultdict
from pathlib import Path

FOLDER = Path('study')
LEVELS = ('P0', 'P1', 'P2', 'P3')
META = re.compile(r'^(出处|需本人确认|核查|测试|核验)[：:]\s*(.+)')


def answer(path):
    body, meta = [], {}
    fenced = False
    for line in path.read_text().splitlines():
        if line.startswith('```'):
            fenced = not fenced
        match = None if fenced else META.fullmatch(line)
        if match:
            meta.setdefault(match[1], []).append(match[2].strip())
        else:
            body.append(line)
    if fenced:
        raise ValueError(f'{path} 代码块未闭合')
    return dict(body='\n'.join(body).strip(), meta=meta)


def load(folder):
    marks = {}
    for path in sorted((folder/'分级').glob('*.tsv')):
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            code, level, why, *notes = line.strip().split('\t')
            if level not in LEVELS or code in marks or not why.strip():
                raise ValueError(f'{path} 分级无效或重复 {code}')
            marks[code] = dict(level=level, why=why, note=' '.join(notes))
    for path in sorted((folder/'答案').glob('*.md')):
        if path.stem not in marks:
            raise ValueError(f'{path} 缺少有效分级')
        marks[path.stem].update(answer(path))
    return marks


def prepare(base, bank):
    marks = load(base / FOLDER)
    current = {q['code'] for q in bank}
    return {'items': {k: v for k, v in marks.items() if k in current}}


def digest(dest, bank):
    groups = defaultdict(list)
    for q in bank:
        posts = len({s['n'] for s in q['sources'] if s['origin'] != '参考题单'})
        groups[q['section']].append((posts, q['code'], q['title']))
    lines = ['<!doctype html><html lang="zh-CN"><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width,initial-scale=1">',
             '<title>题库总结</title><style>body{font:16px/1.8 system-ui;max-width:820px;margin:auto;'
             'padding:24px;color:#183939}a{color:#006e60}small{color:#536867}li{margin:9px 0}</style>',
             '<nav><a href="求职知识库.html">求职知识库</a>　<a href="统一题库.html">统一题库</a></nav>',
             f'<h1>题库总结</h1><p>{len(groups)} 个模块，共 {len(bank)} 道标准题。按独立面经篇数降序排列，参考题单不计入篇数。</p>']
    for name, rows in sorted(groups.items(), key=lambda pair: -len(pair[1])):
        url = urlencode({'section': name})
        lines.append(f'<h2><a href="统一题库.html#{url}">{escape(name)}</a> · {len(rows)} 题</h2><ol>')
        for posts, code, title in sorted(rows, key=lambda r: (-r[0],r[1]))[:10]:
            lines.append(f'<li><a href="统一题库.html#{code}">{code}　{escape(title)}</a> <small>{posts} 篇面经</small></li>')
        lines.append('</ol>')
    (dest / '题库总结.html').write_text('\n'.join(lines) + '</html>', encoding='utf-8')
