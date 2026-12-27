"""招聘流程仅在隔离库测试。"""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import detail_media
import fetch
import full_review
import jobs
import screen
import search
import search_db as store
from test_fetch import IMAGE, snapshot
from test_search import init_database, response


class JobsTests(unittest.TestCase):
    def setUp(self):
        admin=Path(self.enterContext(tempfile.TemporaryDirectory()))/'管理'
        admin.mkdir()
        self.enterContext(patch.object(search,'ADMIN',admin))
        self.enterContext(patch.object(search,'BATCHES',admin/'采集批次'))
        self.enterContext(patch.object(search.time,'sleep'))
        self.out=self.enterContext(redirect_stdout(io.StringIO()))
        init_database(admin)
        for f in ('AI初筛提示词.md','AI招聘机会提示词.md'):
            (admin/f).write_text('测试')
        with store.connect(admin) as db:
            store.configure(db, '公司', '甲', {'公司':'甲','目标团队':[], '人才计划':[]})
        full_review.initialize()
        jobs.initialize()
        jobs.initialize()
        self.request=self.enterContext(patch.object(search,'request',return_value=response(1,2)))
        self.note={'url':f'https://www.xiaohongshu.com/explore/{1:024x}'}
        self.page=self.enterContext(patch.object(fetch,'page',
            side_effect=lambda r,c:snapshot(r)))
        self.enterContext(patch.object(detail_media,'image',
            side_effect=lambda pair: detail_media.store(pair[0],IMAGE,'image')))
        self.enterContext(patch.object(fetch,'call',side_effect=AssertionError('不应联网')))
        self.root=admin/'notes'

    def rows(self,sql):
        with store.connect(search.ADMIN,True) as db:
            return [tuple(r) for r in db.execute(sql)]

    def review(self,n,include=True):
        with store.connect(search.ADMIN,True) as db:
            row=full_review.select_notes(db,number=n)[0]
        payload=dict(编号=n,上版=row['version'] or 0,评论数=row['comments'],采集序号=row['fetch_seq'],
            技术面经=False,求职情报=include,已读媒体=['图1'],理由='团队直招',来源=['正文'],
            经历=[dict(信息=[dict(字段='其他',内容='招聘机会，团队招聘',口径='招聘者自述',来源=['正文'])],
                     问题=[])] if include else [])
        full_review.submit(payload)

    def pipeline(self,special=True):
        batch=search.run('run','甲',special)
        folder=search.BATCHES/batch
        screen.run(folder)
        screen.run(folder,[dict(编号=n,决策='优先采集',理由='招聘') for n in (1,2)])
        if special:
            self.assertTrue(self.request.call_args.kwargs['latest'])
            self.assertEqual(self.rows("SELECT stage FROM job_inbox"),[('待采集',)]*2)
            jobs.fetch_one(1)
        self.assertEqual(fetch.run(folder,'run',[]),0)
        for n in (1,2):
            self.review(n)

    def draft(self,n=1,job=0):
        with store.connect(search.ADMIN,True) as db:
            r=jobs.lead(db,n)
            return dict(**jobs.guard(r),理由='测试',岗位列表=[dict(机会=job,公司='甲',团队='A',岗位='算法',
                性质='实习',匹配='优先',建议='问清时长',口径='直招',状态='在招',状态依据='正文',
                依据日期=date.today().isoformat(),来源=['正文'])])

    def save(self,draft):
        with store.connect(search.ADMIN) as db:
            db.execute('BEGIN IMMEDIATE')
            jobs.submit(db,self.root,draft)

    def test_search_resume(self):
        self.request.side_effect=[ValueError('中断')]
        with self.assertRaises(ValueError):
            search.run('run','甲',True)
        with self.assertRaises(ValueError):
            search.run('run','甲')
        self.request.side_effect=None
        batch=search.run('run','甲',True)
        self.assertTrue(self.request.call_args.kwargs['latest'])
        self.assertEqual(self.rows('select count(*) from notes'),[(2,)])
        self.assertTrue(batch.endswith('_招聘_搜索'))
        self.assertEqual(search.load_plan('甲')['queries'],['词1','词2'])

    def test_review_only_and_withdrawal(self):
        self.pipeline(False)
        self.assertEqual(self.rows('SELECT stage FROM job_inbox'),[('待提取',)]*2)
        draft=self.draft()
        self.save(draft)
        with self.assertRaises(ValueError):
            self.save(draft)
        self.review(1,False)
        self.assertEqual(self.rows('select status from job_current'),[('待重审',)])
        self.save(dict(self.draft(),岗位列表=[]))
        self.assertFalse(self.rows('select * from job_current'))
        self.assertEqual(self.rows('select count(*) from job_entries'),[(1,)])

    def test_multi_role_duplicate_and_timing(self):
        self.pipeline()
        d=self.draft()
        now=date.today()
        item=d['岗位列表'][0]
        d['岗位列表']+=[dict(item,岗位='评测',依据日期=str(now-timedelta(days=7))),
                       dict(item,岗位='训练',依据日期=str(now-timedelta(days=3)),截止日=str(now-timedelta(days=1)))]
        item['截止日']=str(now)
        self.save(d)
        dup=self.draft(2,1)
        dup['岗位列表'][0].update(口径='转发',状态='待核实')
        self.save(dup)
        self.assertEqual(self.rows('select status,sources from job_current order by job'),
                         [('在招',2),('待复核',1),('已过期',1)])
        search.run('run','甲',True)
        self.assertEqual(self.rows('select count(*) from job_current'),[(3,)])
        self.assertEqual(self.rows('select count(*) from job_inbox'),[(2,)])
        self.assertFalse(self.rows('pragma foreign_key_check'))

    def test_reuse_on_rereview_and_temporary_block(self):
        self.pipeline()
        self.save(self.draft())
        with store.connect(search.ADMIN) as db:
            db.execute("UPDATE capture SET replies=1 WHERE id=?",(f'{1:024x}',))
        self.assertEqual(self.rows('SELECT status FROM job_current'),[('待重审',)])
        with store.connect(search.ADMIN) as db:
            db.execute("UPDATE capture SET replies=0 WHERE id=?",(f'{1:024x}',))
        self.review(1)
        self.save(self.draft())
        self.assertEqual(self.rows('SELECT job,status FROM job_current'),[(1,'在招')])
        self.assertEqual(self.rows('SELECT count(*) FROM job_ids'),[(1,)])

    def test_renewal_and_validation(self):
        self.pipeline()
        d=self.draft()
        for delta in [dict(来源=['评论#90']),dict(状态依据='图1'),dict(口径='转发'),
                      dict(依据日期='2999-01-01'),dict(截止日='2027-02-30')]:
            with self.assertRaises(ValueError):
                self.save(dict(d,岗位列表=[dict(d['岗位列表'][0],**delta)]))
        self.assertFalse(self.rows('select * from job_reviews'))
        d['岗位列表'][0].update(状态='已截止',依据日期=str(date.today()-timedelta(1)))
        self.save(d)
        self.assertEqual(self.rows('select status from job_current'),[('已截止',)])
        old=self.draft(job=1)
        jobs.refresh(1)
        self.assertEqual(self.rows('select status from job_current'),[('已截止',)])
        update=snapshot(self.note)
        update['data']['items'][0]['text']='重新开放'
        self.page.side_effect=None
        self.page.return_value=update
        jobs.refresh(1)
        self.assertEqual(self.rows('select status from job_current'),[('待重审',)])
        with self.assertRaises(ValueError):
            self.save(old)
        with store.connect(search.ADMIN,True) as db:
            jobs.prepare(db,self.root,1)
        packet=json.loads(self.out.getvalue().splitlines()[-1])
        self.assertEqual(packet['资料']['招聘复核']['评论'][0]['内容'],'重新开放')
        new=self.draft(job=1)
        with self.assertRaises(ValueError):
            self.save(new)
        new['岗位列表'][0].update(状态依据='复核评论#1',来源=['复核评论#1'])
        self.save(new)
        self.assertEqual(self.rows('select status from job_current'),[('在招',)])
        self.assertEqual(self.rows('select count(*) from job_refs'),[(2,)])
        self.assertEqual(search.read(self.root/f'{1:024x}'/'评论.json')[0]['text'],'内容')
