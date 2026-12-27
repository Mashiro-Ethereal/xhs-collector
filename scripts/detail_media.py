"""核对详情媒体的实际文件，按原序号补缺。"""
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import pacing
import search
from search import write


def media_type(data):
    if len(data) < 16:
        return None
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP' and int.from_bytes(data[4:8], 'little') + 8 == len(data):
        return '.webp'
    if data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9'):
        return '.jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n') and data[-8:-4] == b'IEND':
        return '.png'
    if data.startswith((b'GIF87a', b'GIF89a')) and data.endswith(b';'):
        return '.gif'
    if data[4:8] == b'ftyp':
        if data[8:12] in (b'avif', b'avis'):
            return '.avif'
        if b'mdat' in data and b'moov' in data:
            return '.mp4'
    return None


def file_for(stem, kind, size=None):
    paths = list(stem.parent.glob(stem.name + '.*'))
    if len(paths) > 1:
        raise ValueError(f'{stem.name} 对应多个文件，需核对')
    if paths:
        f = paths[0]
        if isinstance(size, int) and f.stat().st_size != size:
            return None
        if media_type(f.read_bytes()) == f.suffix and (f.suffix == '.mp4') == (kind == 'video'):
            return f
    return None


def store(stem, data, kind):
    suffix = media_type(data)
    if not suffix or (suffix == '.mp4') != (kind == 'video'):
        raise ValueError(f'{stem.name} 下载内容不是有效的{kind}')
    stem.parent.mkdir(exist_ok=True)
    path = stem.with_suffix(suffix)
    if any(f != path for f in stem.parent.glob(stem.name + '.*')):
        raise ValueError(f'{stem.name} 已有其他格式，需核对')
    write(path, data)


def image(item):
    stem, url = item
    u = urlsplit(url)
    if not (u.hostname or '').endswith(('.xhscdn.com', '.xiaohongshu.com')):
        raise ValueError(f'{stem.name} 缺少可用图片地址')
    p = subprocess.run(['curl', '--fail', '--silent', '--max-time', '22', '--write-out', '%{http_code}',
                        '--referer', 'https://www.xiaohongshu.com/', u._replace(scheme='https').geturl()],
                       capture_output=True, timeout=55)
    data, status = p.stdout[:-3], p.stdout[-3:]
    if status == b'429':
        raise pacing.Pause('图片请求限流 HTTP 429')
    if p.returncode:
        raise ValueError(f'{stem.name} 图片请求失败，curl {p.returncode}')
    store(stem, data, 'image')


def fallback(call, row, missing, kinds):
    # 旧归档可能没有媒体地址，OpenCLI 返回的文件扩展名也可能与实际格式不同。
    with tempfile.TemporaryDirectory() as tmp:
        response = call('xiaohongshu', 'download', row['url'], '--output', tmp,
                        '--window', 'background', '-f', 'json')
        items = response['data']
        if [(x['index'], x['type']) for x in items] != list(enumerate(kinds, 1)):
            raise ValueError('媒体数量或顺序变化，暂停补图')
        for i, stem in missing:
            paths = list((Path(tmp) / row['id']).glob(f'*_{i}.*'))
            if len(paths) != 1 or items[i-1]['status'] != 'success':
                raise ValueError(f'OpenCLI 未能补齐第 {i} 个文件')
            store(stem, paths[0].read_bytes(), kinds[i-1])


def media_plan(body):
    media = body.get('media', [])
    kinds = [m['type'] for m in media] or ['image'] * len(body['slides'])
    if any(not isinstance(m.get('url'), str) or not m['url'] for m in media):
        raise ValueError('缺少原始媒体地址')
    if not kinds or any(t not in ('image', 'video') for t in kinds):
        raise ValueError('页面未提供可验证的图片或视频')
    if 'video' not in kinds and len(kinds) != len(body['slides']):
        raise ValueError('原图地址数与轮播图数不符，需重新读取页面')
    return media, kinds


def ensure_media(folder, row, body, comments, entries, call=None, visible=()):
    """call 为空时只核验本地。旧版 OpenCLI 的 size 为格式化文本。"""
    directory = folder / '图片'
    media, kinds = media_plan(body)
    files = list(directory.glob('图*'))
    # 早期视频帖把相同封面同时保存为图1和图2，保留二者及原下载记录。
    legacy = (kinds == ['video', 'image'] and len(files) == 3
              and (directory / '图1.mp4').exists() and (directory / '图1.webp').exists()
              and (directory / '图2.webp').exists()
              and (directory / '图1.webp').read_bytes() == (directory / '图2.webp').read_bytes())
    missing, records = [], []
    for i, kind in enumerate(kinds, 1):
        logged_kind, size = entries.get(i, (None, None))
        stem = directory / f'图{i}'
        path = stem.with_suffix('.mp4') if legacy and i == 1 else file_for(stem, kind, size)
        if legacy and i == 1 and media_type(path.read_bytes()) != '.mp4':
            raise ValueError('视频文件损坏')
        if not path:
            missing.append((i, stem))
        elif logged_kind == kind:
            records.append((i, kind, path.stat().st_size))
    if missing:
        if call is None:
            raise ValueError('原图或视频缺失、损坏：' + ','.join(str(i) for i, _ in missing))
        if media and 'video' not in kinds:
            failed = []
            with pacing.access(search.ADMIN, '原图直取', row['id']) as metrics, ThreadPoolExecutor(3) as pool:
                metrics['images'] = len(missing)
                futures = [(i, stem, pool.submit(image, (stem, media[i-1]['url']))) for i, stem in missing]
                for i, stem, task in futures:
                    try:
                        task.result()
                    except pacing.Pause:
                        for _, _, pending in futures:
                            pending.cancel()
                        raise
                    except (ValueError, subprocess.TimeoutExpired):
                        failed.append((i, stem))
                metrics['failed'] = len(failed)
            missing = failed
        if missing:
            fallback(call, row, missing, kinds)
    if len(list(directory.glob('图*'))) != len(kinds) + int(legacy):
        raise ValueError('图片目录与页面媒体数不符')
    if len(records) != len(kinds) or len(entries) != len(kinds):
        if call is None:
            raise ValueError('下载记录缺失或有失败项')
        records = []
        for i, kind in enumerate(kinds, 1):
            path = directory / '图1.mp4' if legacy and i == 1 else file_for(directory / f'图{i}', kind)
            if not path:
                raise ValueError(f'第 {i} 个媒体未通过校验')
            records.append((i, kind, path.stat().st_size))

    attachments = folder / '评论附图'
    current = {x['id']: x['images'] for x in visible}
    expected = 0
    downloads = []
    for x in comments:
        for i, url in enumerate(x['images'], 1):
            expected += 1
            stem = attachments / f"{x['rank']}-{i}"
            if not file_for(stem, 'image'):
                if call is None:
                    raise ValueError(f'评论附图 {stem.name} 缺失或损坏')
                # 复核后签名参数可能变化，只对同一评论、同一图片路径使用新地址。
                fresh = current.get(x['id'], [])
                if len(fresh) >= i and urlsplit(fresh[i-1]).path == urlsplit(url).path:
                    url = fresh[i-1]
                downloads.append((stem, url))
    if downloads:
        with pacing.access(search.ADMIN, '评论附图', row['id']) as metrics:
            metrics['images'] = len(downloads)
            for item in downloads:
                image(item)
    if len(list(attachments.glob('[0-9]*-*'))) != expected:
        raise ValueError('评论附图数量与评论记录不符')
    return records
