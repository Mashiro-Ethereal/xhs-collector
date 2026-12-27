"""把已归档的笔记生成本地阅读页，仅引用 data/ 下的媒体。"""
from html import escape
from pathlib import Path
import sqlite3

import search
import search_db as store


def media(directory, pattern):
    files = sorted(directory.glob(pattern), key=lambda p: (len(p.stem), p.stem))
    links = []
    for path in files:
        if path.suffix not in ('.jpg', '.png', '.webp', '.gif', '.avif', '.mp4'):
            continue
        src = escape(path.relative_to(search.ADMIN).as_posix())
        if path.suffix == '.mp4':
            links.append(f'<video controls preload="none" src="{src}"></video>')
        else:
            links.append(f'<a href="{src}"><img loading="lazy" src="{src}" alt="{escape(path.stem)}"></a>')
    return ''.join(links)


def render(row):
    folder = search.ADMIN / 'notes' / row['id']
    body = search.read(folder / '正文.json')
    comments = search.read(folder / '评论.json')
    title = escape(body['title'] or row['title'])
    info = ' · '.join(str(v) for v in (body.get('author'), body.get('date'), row['status'],
                                   row['issue'], f'{len(comments)} 条评论') if v)
    parts = [f'<details><summary><b>#{row["n"]}</b> {title}<small>{escape(info)}</small></summary>',
             f'<p>{escape(body["content"])}</p>', media(folder / '图片', '图*')]
    for c in comments:
        label = '作者' if c['is_author'] else c.get('author', '')
        if c.get('reply_to'):
            label += ' 回复 ' + c['reply_to']
        parts.append(f'<div class="{"reply" if c["is_reply"] else "comment"}">'
                     f'<b>{int(c["rank"])} · {escape(label)}</b><p>{escape(c["text"])}</p>'
                     + media(folder / '评论附图', f'{c["rank"]}-*') + '</div>')
    return ''.join(parts) + '</details>'


def build():
    with store.connect(search.ADMIN, readonly=True) as db:
        blocks = [render(row) for row in db.execute(
            'SELECT * FROM collection_status WHERE captured IS NOT NULL ORDER BY n DESC')]
    template = Path(__file__).with_name('reader.html').read_text(encoding='utf-8')
    target = search.ADMIN / 'index.html'
    search.write(target, template.replace('<!--NOTES-->', '\n'.join(blocks)).encode())
    print(f'已生成 {len(blocks)} 篇笔记', target)


if __name__ == '__main__':
    try:
        build()
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        raise SystemExit(f'阅读页生成失败，{exc}')
