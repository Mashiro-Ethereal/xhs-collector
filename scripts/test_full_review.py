"""临时归档覆盖采集、研判、补采和重审，无网络访问。"""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import detail_media
import fetch
import full_review as review
import screen
import search
import search_db as store
from test_fetch import IMAGE, URL, snapshot
from test_search import init_database, seed_batch


def fact(field='公司', value='甲'):
    return dict(字段=field,内容=value,口径='作者自述',来源=['正文'])


def question():
    return dict(轮次='一面',原始问法='怎么算平方根？',表述='原文',类型='手撕代码',
                知识方向='算法',上下文='自我介绍后',口径='作者自述',来源=['正文'])


class ReviewTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        admin = root/'管理'
        self.batch = admin/'采集批次/甲_搜索'
        self.batch.mkdir(parents=True)
        self.enterContext(patch.object(search,'ADMIN',admin))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        init_database(admin)
        for prompt in ('AI初筛提示词.md','AI全文研判提示词.md'):
            (admin/prompt).write_text('仅测试',encoding='utf-8')
        self.uid = '1'*24
        url = 'https://www.xiaohongshu.com/explore/' + self.uid + '?token=secret'
        seed_batch(admin,self.batch.name,{'词':[dict(url=url,title='面经',rank=1),
                                              dict(url=url.replace(self.uid,'2'*24),title='不相关',rank=2)]})
        screen.run(self.batch)
        screen.run(self.batch,[dict(编号=1,决策='普通采集',理由='候选'),dict(编号=2,决策='排除',理由='其他')])
        review.initialize()
        self.folder = admin/'notes'/self.uid
        self.page = self.enterContext(patch.object(fetch,'page'))
        self.enterContext(patch.object(fetch,'call',side_effect=AssertionError('意外请求')))
        self.enterContext(patch.object(detail_media,'image',
            side_effect=lambda pair: detail_media.store(pair[0], IMAGE, 'image')))
        self.note = snapshot(dict(url=url),['first','second'])
        s = self.note['data']
        s.update(content='甲公司一面：怎么算平方根？乙公司提供实习。',date='昨天')
        s['items'][0].update(userId='other',is_author=False,author='昵称',text='有转正机会吗？',images=[URL])
        s['items'][1].update(parent='first',is_reply=True,text='看名额',reply_to='昵称')

    def collect(self, gap=False):
        if gap:
            self.note['data'].update(comments='3',interactCount='3')
        self.page.side_effect = lambda *_: deepcopy(self.note)
        self.assertEqual(fetch.run(self.batch,'run',[]),2 if gap else 0)

    def rows(self,sql):
        with store.connect(search.ADMIN,readonly=True) as db:
            return [tuple(r) for r in db.execute(sql)]

    def packet(self,n=None):
        review.prepare(n,self.batch.name)
        return json.loads(self.out.getvalue().splitlines()[-1])

    def submission(self,n=None):
        p = self.packet(n)
        data = {k:p[k] for k in ('编号','上版','评论数','采集序号')}
        return dict(data,已读媒体=list(p['媒体']),技术面经=True,求职情报=True,
                    理由='两家公司有不同经历',来源=['正文'],经历=[
                        dict(信息=[fact()],问题=[question()]),
                        dict(信息=[fact(value='乙'),dict(字段='转正要求',内容='看名额',口径='作者自述',
                             来源=['评论#1','评论#2']),dict(字段='工作地点',内容='北京',
                             口径='读者评论',来源=['评论#1-图1'])],问题=[])])

    def test_material_and_multiple_experiences(self):
        self.collect()
        self.assertEqual(self.rows('SELECT n FROM review_queue'),[(1,)])
        p = self.packet()
        self.assertEqual(set(p['媒体']),{'图1','评论#1-图1'})
        self.assertEqual(p['评论'][1]['回复对象'],'读者1')
        self.assertEqual(p['评论'][1]['主楼'],1)
        self.assertNotIn('secret',str(p))
        self.assertNotIn('昵称',str(p))
        review.submit(self.submission())
        review.initialize()
        self.assertFalse(self.rows('SELECT n FROM review_queue'))
        self.assertEqual(self.rows("SELECT episode,content FROM review_current_items WHERE field='公司' ORDER BY episode"),
                         [(1,'甲'),(2,'乙')])
        self.assertEqual(self.rows("SELECT episode,round FROM review_current_items WHERE field='面试题'"),[(1,'一面')])
        self.assertEqual(self.rows("SELECT comment_id,media_path FROM review_evidence WHERE source='评论#1-图1'"),
                         [('first','评论附图/1-1.webp')])
        review.show(1)
        self.assertIn('看名额',self.out.getvalue())
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))
        with self.assertRaises(ValueError):
            review.prepare(2)

    def test_both_negative_and_each_single_track(self):
        self.collect()
        d = self.submission()
        d.update(技术面经=False,求职情报=False,经历=[],理由='岗位不匹配')
        review.submit(d)
        with self.assertRaises(ValueError):
            review.submit(d)
        self.assertFalse(self.rows('SELECT * FROM review_current_items'))
        d = self.submission(1)
        d.update(技术面经=False,经历=d['经历'][1:])
        review.submit(d)
        d = self.submission(1)
        d.update(求职情报=False,经历=[dict(信息=[],问题=[question()])])
        review.submit(d)
        self.assertEqual(self.rows('SELECT technical,intelligence FROM review_versions ORDER BY version'),
                         [(0,0),(0,1),(1,0)])
        self.assertEqual(self.rows('SELECT field FROM review_current_items'),[('面试题',)])

    def test_invalid_evidence_rolls_back(self):
        self.collect()
        d = self.submission()
        for change in (dict(来源=['评论#99']),dict(来源=['评论#1-图1']),dict(来源=['图2']),
                       dict(口径='研判推断'),dict(原始问法='编造原文')):
            bad = deepcopy(d)
            bad['经历'][0]['问题'][0].update(change)
            with self.assertRaises(ValueError):
                review.submit(bad)
        for change in (dict(技术面经=False),dict(已读媒体=['图1']),dict(来源=[]),dict(评论数=1),
                       dict(经历=[]),dict(理由=' ')):
            with self.assertRaises(ValueError):
                review.submit(dict(d,**change))
        self.assertFalse(self.rows('SELECT * FROM review_versions'))
        self.assertFalse(self.rows('SELECT * FROM review_items'))
        self.assertFalse(self.rows('SELECT * FROM review_evidence'))
        (self.folder/'评论附图/1-1.webp').unlink()
        with self.assertRaisesRegex(ValueError,'附图'):
            review.submit(d)

    def test_comment_recheck_and_stale_submission(self):
        self.collect(gap=True)
        self.assertTrue(self.packet()['采集缺口'])
        review.submit(self.submission())
        self.assertEqual(fetch.run(self.batch,'run',[]),2)
        self.assertFalse(self.rows('SELECT * FROM review_queue'))
        stale = self.submission(1)
        self.note['data']['items'].append(dict(self.note['data']['items'][1],rank=3,id='third',text='更新'))
        self.assertEqual(fetch.run(self.batch,'comments',[]),0)
        self.assertEqual(self.rows('SELECT n,state FROM review_queue'),[(1,'待更新')])
        self.assertFalse(self.rows('SELECT * FROM review_current_items'))
        with self.assertRaisesRegex(ValueError,'版本'):
            review.submit(stale)
        self.assertEqual(self.packet()['上版评论数'],2)
        review.submit(self.submission())
        self.assertFalse(self.rows('SELECT * FROM review_queue'))
        self.assertEqual(self.rows('SELECT count(*) FROM review_versions'),[(2,)])
        self.assertEqual(self.rows("SELECT count(*) FROM review_current_items WHERE field='面试题'"),[(1,)])


if __name__ == '__main__':
    unittest.main()
