"""临时批次和模拟页面，不联网，不写真实笔记。"""
import io
import tempfile
import subprocess
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import detail_media
import pacing
import fetch
import screen
import search
import search_db as store
from test_search import init_database, seed_batch
from search import read, write

IMAGE = b'RIFF' + (16).to_bytes(4, 'little') + b'WEBP' + b'A' * 12
URL = 'https://test.xhscdn.com/a'


def snapshot(row, ids=('a',), total=None, end=True):
    items = [dict(id=uid, rank=i, parent=uid, is_reply=False, userId='writer', is_author=True,
                  text='内容', images=[]) for i, uid in enumerate(ids, 1)]
    count = str(len(items) if total is None else total)
    return dict(ok=True, data=dict(title='面经', content='原文', authorID='writer', url=row['url'],
                                   slides=['0'], media=[dict(type='image', url=URL)], items=items,
                                   comments=count, interactCount=count, end=end, remaining=[]))


class ImageTests(unittest.TestCase):
    def test_curl_status_separated_from_binary(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(subprocess, 'run') as curl:
            stem = Path(tmp)/'图1'
            curl.return_value = subprocess.CompletedProcess([],0,IMAGE+b'200')
            detail_media.image((stem, URL))
            self.assertEqual(stem.with_suffix('.webp').read_bytes(),IMAGE)
            curl.return_value = subprocess.CompletedProcess([],22,b'429')
            with self.assertRaisesRegex(pacing.Pause,'429'):
                detail_media.image((stem, URL))


class FetchTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(search, 'ADMIN', root / '管理'))
        self.batch = search.ADMIN / '采集批次/丙_搜索'
        self.batch.mkdir(parents=True)
        self.rows = [dict(n=n, id=f'{n:024x}', hits=[dict(author_url='/user/profile/writer')],
                          url=f'https://www.xiaohongshu.com/explore/{n:024x}?token=secret')
                     for n in (1, 2, 3)]
        self.row = self.rows[0]
        self.root = search.ADMIN / 'notes'
        self.d = self.root / self.row['id']
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        init_database(search.ADMIN)
        seed_batch(search.ADMIN,self.batch.name,{'词':[dict(url=r['url'], title='面经', rank=r['n'],
                   author_url='/user/profile/writer') for r in self.rows]})
        screen.run(self.batch)
        self.screen(['优先采集','排除','普通采集'])
        self.page = self.enterContext(patch.object(fetch, 'page', return_value=snapshot(self.row)))
        self.call = self.enterContext(patch.object(fetch, 'call', side_effect=AssertionError('意外请求')))
        self.image = self.enterContext(patch.object(detail_media, 'image',
            side_effect=lambda pair: detail_media.store(pair[0], IMAGE, 'image')))

    def run_batch(self, action='run', numbers=(1,)):
        return fetch.run(self.batch, action, numbers)

    def screen(self, choices):
        screen.run(self.batch, [dict(编号=n,决策=c,理由='测试') for n,c in enumerate(choices,1)])

    def test_screen_to_archive(self):
        with store.connect(search.ADMIN) as db:
            db.execute('UPDATE batch_notes SET decision=NULL,reason=NULL')
            db.execute('UPDATE search_batches SET screened=NULL')
        self.screen(['普通采集','排除','优先采集'])
        self.page.side_effect = lambda r, _: snapshot(r)
        self.assertEqual(self.run_batch(numbers=[]), 0)
        self.assertEqual([args.args[0]['n'] for args in self.page.call_args_list], [3, 1])
        self.assertFalse((self.root / self.rows[1]['id']).exists())
        screen.run(self.batch)
        with store.connect(search.ADMIN) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM fetch_queue WHERE reuse=0').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT sum(top_level) FROM capture').fetchone()[0],2)
        self.assertEqual(list(self.batch.iterdir()),[])
        self.assertEqual(self.run_batch('check', []), 0)

    def test_queue_and_readonly(self):
        self.assertEqual([r['n'] for r in fetch.queue(self.batch, [])], [1,3])
        with self.assertRaises(ValueError):
            self.run_batch(numbers=[2])
        self.assertEqual(self.run_batch('check', []), 1)
        self.assertFalse(self.root.exists())
        with store.connect(search.ADMIN) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM fetch_log').fetchone()[0],0)
        self.page.assert_not_called()
        with store.connect(search.ADMIN) as db:
            db.execute('UPDATE search_batches SET screened=NULL')
        with self.assertRaises(ValueError):
            self.run_batch()

    def test_pause_then_resume(self):
        self.page.side_effect = [snapshot(self.row), dict(ok=True, data={'error': '请登录'})]
        self.assertEqual(self.run_batch(numbers=[]), 1)
        self.assertFalse((self.root / self.rows[2]['id'] / '页面.json').exists())
        self.page.side_effect = [snapshot(self.rows[2])]
        self.assertEqual(self.run_batch(numbers=[]), 0)
        self.assertEqual(self.page.call_count, 3)
        with store.connect(search.ADMIN) as db:
            log = [tuple(r) for r in db.execute('SELECT status,issue FROM fetch_log ORDER BY seq')]
        self.assertNotIn('secret', str(log))
        self.assertEqual([r[0] for r in log], ['完整','异常','完整','完整'])

    def test_bad_page_never_published(self):
        for key, value in [('authorID', 'other'), ('url', self.rows[1]['url']), ('slides', ['0','1']),
                           ('items', snapshot(self.row, ['a','a'])['data']['items'])]:
            self.page.return_value = snapshot(self.row)
            self.page.return_value['data'][key] = value
            self.assertEqual(self.run_batch(), 1)
            self.assertFalse((self.d / '页面.json').exists())

    def test_media_and_files_repaired_only_when_missing(self):
        self.assertEqual(self.run_batch(), 0)
        self.assertEqual(self.run_batch(), 0)
        self.image.assert_called_once()
        f = self.d / '图片/图1.webp'
        for damage in (None, b'<html>blocked</html>', IMAGE[:12]):
            if damage is None:
                f.unlink()
            else:
                write(f, damage)
            self.assertEqual(self.run_batch('check'), 1)
            self.assertEqual(self.run_batch(), 0)
            self.assertEqual(f.read_bytes(), IMAGE)
        self.assertFalse((self.d / '下载结果.json').exists())
        with store.connect(search.ADMIN) as db:
            db.execute('DELETE FROM capture_media')
        self.assertEqual(self.run_batch('check'), 1)
        for name in ('评论.json', '正文.json'):
            (self.d / name).unlink()
        self.assertEqual(self.run_batch(), 0)
        self.assertEqual(self.run_batch('check'), 0)
        self.page.assert_called_once()
        self.assertEqual(self.image.call_count, 4)

    def test_reordered_comments_and_replay(self):
        later = snapshot(self.row, ['b','c','a'], total=4)
        later['data']['items'][1].update(is_reply=True, parent='b', images=[URL], text='')
        self.page.side_effect = [snapshot(self.row, ['a','b'], total=4, end=False), later]
        # 回复的父评论保持不变。
        self.assertEqual(self.run_batch(), 2)
        self.assertEqual(self.run_batch(), 2)
        after = snapshot(self.row, ['b','a','d','c'])
        after['data']['items'][3].update(is_reply=True, parent='b', images=[URL])
        self.page.side_effect = [after]
        self.assertEqual(self.run_batch('comments'), 0)
        self.assertEqual(self.page.call_count, 3)
        self.assertEqual([x['id'] for x in read(self.d / '评论初次.json')], ['a','b'])
        expected = read(self.d / '评论.json')
        self.assertEqual([(x['id'], x['rank']) for x in expected], [('a',1),('b',2),('c',3),('d',4)])
        (self.d / '评论附图/3-1.webp').unlink()
        write(self.d / '评论.json', expected[:3])
        write(self.d / '正文.json', read(self.d / '正文初次.json'))
        self.assertEqual(self.run_batch(), 0)
        self.assertEqual(expected, read(self.d / '评论.json'))
        self.assertTrue((self.d / '评论附图/3-1.webp').is_file())
        self.assertEqual(self.page.call_count, 3)

    def test_unfinished_and_disappeared(self):
        partial = snapshot(self.row, ['a','b'], end=False)
        latest = snapshot(self.row, ['a','c'], total=3)
        self.page.side_effect = [partial, latest]
        self.assertEqual(self.run_batch(), 2)
        self.assertEqual(len(read(self.d / '评论.json')), 3)
        self.assertIn('本次读到 2 条', self.out.getvalue())
        self.assertEqual(self.run_batch('check'), 2)

    def test_first_pass_committed_before_deferred_review(self):
        def page(row, retry):
            if not retry:
                return snapshot(row, ['a'], total=2, end=False)
            with store.connect(search.ADMIN, True) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM capture_media').fetchone()[0],2)
                self.assertEqual(db.execute('SELECT count(*) FROM capture').fetchone()[0],2)
            return snapshot(row, ['a','b'])
        self.page.side_effect = page
        self.assertEqual(self.run_batch(numbers=[]),0)
        self.assertEqual([(r['n'],rev) for (r,rev),_ in self.page.call_args_list],
                         [(1,False),(3,False),(1,True),(3,True)])
        with store.connect(search.ADMIN, True) as db:
            self.assertEqual([r[0] for r in db.execute('SELECT pending FROM fetch_steps ORDER BY seq')],
                             ['comments','comments',None,None])
        self.assertEqual(self.run_batch('check',[]),0)

    def test_end_with_only_count_difference_requires_explicit_review(self):
        self.page.side_effect = [snapshot(self.row,total=2),snapshot(self.row,['a','b'])]
        self.assertEqual(self.run_batch(),2)
        self.assertEqual(self.run_batch(),2)
        self.page.assert_called_once()
        self.assertEqual(self.run_batch('comments'),0)
        self.assertEqual(self.page.call_count,2)

    def test_deferred_limit_preserves_prior_capture(self):
        self.page.side_effect = [snapshot(self.row,total=2,end=False),
                                 dict(ok=True,data={'error':'300013'}),
                                 snapshot(self.row,['a','b'])]
        self.assertEqual(self.run_batch(),1)
        self.assertEqual(self.run_batch('check'),2)
        with store.connect(search.ADMIN, True) as db:
            self.assertEqual(db.execute("SELECT status FROM collection_status WHERE n=1").fetchone()[0],'评论待核对')
            self.assertIn('300013',db.execute("SELECT issue FROM fetch_log WHERE status='异常'").fetchone()[0])
        self.assertEqual(self.run_batch(),0)
        self.assertEqual([args.args[1] for args in self.page.call_args_list],[False,True,True])
        self.image.assert_called_once()

    def test_media_error_does_not_stop_following_note(self):
        def image(pair):
            if self.d in pair[0].parents:
                raise ValueError('失效')
            detail_media.store(pair[0],IMAGE,'image')
        self.image.side_effect = image
        self.page.side_effect = lambda r,_:snapshot(r)
        self.call.side_effect = ValueError('OpenCLI 请求失败')
        self.assertEqual(self.run_batch(numbers=[]),1)
        self.assertEqual(self.run_batch('check',[3]),0)
        self.assertTrue((self.d/'正文.json').exists())
        self.image.side_effect = lambda pair:detail_media.store(pair[0],IMAGE,'image')
        self.assertEqual(self.run_batch(numbers=[]),0)
        self.assertEqual(self.page.call_count,2)
        self.assertEqual(self.image.call_count,3)

    def test_media_limit_stops_before_fallback_and_blocks_search(self):
        self.page.side_effect = lambda r,_:snapshot(r)
        self.image.side_effect = pacing.Pause('图片请求限流 HTTP 429')
        self.assertEqual(self.run_batch(numbers=[]),1)
        self.call.assert_not_called()
        self.page.assert_called_once()
        with self.assertRaisesRegex(pacing.Pause,'限流暂停'):
            with pacing.access(search.ADMIN,'搜索','1'):
                self.fail('限流后不应继续访问')
        self.assertTrue((self.d/'正文.json').exists())

    def test_twenty_sample_and_short_read_review(self):
        first = snapshot(self.row,list('abcdef'),total=100,end=False)
        first['data']['items'][4].update(parent='d',is_reply=True)
        later = snapshot(self.row,list('abcdefghijklmnopqrst'),total=100,end=False)
        later['data']['items'][4].update(parent='d',is_reply=True)
        for v in [first,later]:
            v['data'].update(commentLimit=20,remaining=['展开更多回复'])
        self.page.side_effect = [first,later]
        self.assertEqual(self.run_batch(),0)
        self.assertEqual(self.page.call_args.args[0]['commentLimit'],20)
        self.assertEqual(read(self.d/'正文.json')['commentLimit'],20)
        self.assertEqual(len(read(self.d/'评论.json')),20)
        self.assertEqual(self.run_batch('check'),0)
        self.assertEqual(self.run_batch(),0)
        self.assertEqual(self.page.call_count,2)

    def test_zero_requires_confirmation(self):
        self.page.return_value = snapshot(self.row, [], '评论', False)
        self.call.side_effect = [dict(ok=True, data=[])]
        self.assertEqual(self.run_batch(), 0)
        self.assertEqual(self.run_batch('check'), 0)
        self.call.assert_called_once()
        write(self.d / '评论复核.json', dict(ok=True, data=[{'id':'a'}]))
        self.assertEqual(self.run_batch('check'), 2)

    def test_sample_counts_replies_and_is_not_an_incomplete_archive(self):
        v = snapshot(self.row, list('abcde'), total=120, end=False)
        v['data'].update(commentLimit=5, remaining=['展开剩余回复'])
        v['data']['items'][1].update(is_reply=True, parent='a')
        self.page.return_value = v
        for action in ('run', 'comments', 'check', 'run'):
            self.assertEqual(self.run_batch(action), 0)
        self.page.assert_called_once()
        self.call.assert_not_called()
        with store.connect(search.ADMIN, True) as db:
            status = db.execute('SELECT status,issue FROM collection_status WHERE n=1').fetchone()
            self.assertEqual(tuple(status), ('评论抽样', ''))
            self.assertEqual(tuple(db.execute('SELECT top_level,replies FROM capture').fetchone()), (4,1))
        self.assertEqual(len(read(self.d / '评论.json')), 5)

    def test_sample_checks_short_reads_without_zero_recheck(self):
        for total in (0, 3, 4, 5, 12):
            for count in (0, 3, 5):
                v = snapshot(self.row, list('abcde')[:count], total, False)['data']
                v['commentLimit'] = 5
                issues = fetch.gaps(self.d, self.row, v, count, True)
                self.assertEqual(bool(issues), count != min(total, 5))
        self.call.assert_not_called()
        v = snapshot(self.row, list('abcdef'))
        v['data']['commentLimit'] = 5
        with self.assertRaises(ValueError):
            fetch.validate(v, self.row)

    def test_upgrade_reused_sample_to_full(self):
        first = snapshot(self.row, list('abcde'), total=6, end=False)
        first['data']['commentLimit'] = 5
        self.page.side_effect = [first, snapshot(self.row, list('abcdef'))]
        self.assertEqual(self.run_batch(), 0)
        with store.connect(search.ADMIN) as db:
            store.put_inputs(db, self.batch.name, '搜索配置', {'评论模式': 'full'})
        self.assertEqual(self.run_batch('check'), 2)
        self.assertEqual(self.run_batch(), 0)
        self.assertTrue(self.page.call_args.args[0]['full_comments'])
        self.assertEqual(len(read(self.d / '评论.json')), 6)
        self.assertEqual(self.run_batch('check'), 0)

    def test_legacy_full_comments_preserved(self):
        self.page.return_value = snapshot(self.row, list('abcdefg'))
        self.assertEqual(self.run_batch(), 0)
        before = (self.d/'评论.json').read_bytes()
        for action in ('run', 'comments', 'check'):
            self.assertEqual(self.run_batch(action), 0)
        self.page.assert_called_once()
        self.assertEqual((self.d/'评论.json').read_bytes(), before)
        self.assertEqual(len(read(self.d/'评论.json')), 7)

    def test_fallback_on_partial_download(self):
        v = self.page.return_value['data']
        v['slides'].append('1')
        v['media'].append(dict(type='image', url=URL))
        def download(*args):
            dest = Path(args[args.index('--output')+1]) / self.row['id']
            dest.mkdir()
            write(dest / 'test_2.jpg', IMAGE)
            return dict(ok=True, data=[dict(type='image', status='success', index=i) for i in (1,2)])
        def partial(pair):
            if pair[0].name == '图2':
                raise ValueError('失效')
            detail_media.store(pair[0], IMAGE, 'image')

        self.image.side_effect = partial
        self.call.side_effect = [ValueError('中断')]
        self.assertEqual(self.run_batch(), 1)
        self.call.side_effect = download
        self.assertEqual(self.run_batch(), 0)
        self.assertEqual(self.image.call_count, 3)
        self.assertEqual(self.run_batch('check'), 0)
        self.page.assert_called_once()


if __name__ == '__main__':
    unittest.main()
