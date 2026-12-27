"""从 Markdown 讲解构建题号与章节的双向索引。"""
import re
from collections import defaultdict
import study


def parse(path):
    lines = path.read_text().strip().splitlines()
    if not lines or not lines[0].startswith('# '):
        raise ValueError(f'{path} 缺少篇名')
    sections = []
    fence = False
    for line in lines[1:]:
        if line.startswith('```'):
            fence = not fence
        if not fence and line.startswith('## '):
            slug, title, codes = (s.strip() for s in line[3:].split('|'))
            if not re.fullmatch('[a-z0-9-]+',slug) or not title or not codes:
                raise ValueError(f'{path} {line}')
            sections.append(dict(id=path.stem+'/'+slug,title=title,codes=codes.split(),body=[]))
        elif sections:
            sections[-1]['body'].append(line)
        elif line.strip():
            raise ValueError(f'{path} 正文须在节标题后')
    if not sections or fence:
        raise ValueError(f'{path} 空篇或围栏未闭合')
    for sec in sections:
        sec['body'] = '\n'.join(sec['body']).strip()
        if not sec['body']:
            raise ValueError(f"{sec['id']} 缺正文")
    return dict(id=path.stem,title=lines[0][2:].strip(),sections=sections)


def prepare(base, bank):
    current = {q['code'] for q in bank}
    books, seen, links = [], set(), defaultdict(list)
    for path in sorted((base / study.FOLDER / '知识').glob('*.md')):
        if not re.fullmatch('[a-z0-9-]+', path.stem):
            raise ValueError(f'{path} 文件名请使用小写英文、数字和连字符')
        book = parse(path)
        for section in book['sections']:
            if section['id'] in seen:
                raise ValueError(f"{path} 章节编号重复 {section['id']}")
            seen.add(section['id'])
            for code in section['codes']:
                if not re.fullmatch('[A-Z]{2}[0-9]+', code):
                    raise ValueError(f'{path} 无效题号 {code}')
                if code in current:
                    links[code].append(section['id'])
        books.append(book)
    routes = [dict(name='专题讲解', intro='按文件名排序', books=books)] if books else []
    return dict(routes=routes, links=links)
