"""用两篇虚构面经和一条虚构招聘跑通空库到离线网页，全程不联网。"""
import base64
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import dedup
import detail_media
import fetch
import finish
import intel_summary
import jobs
import screen
import search
import search_db as store

COMPANY = '示例科技'
TEAM = '搜索组'
QUESTIONS = ['如何在有序数组中找到第一个不小于目标值的位置？', '手写二分查找，返回首个大于等于目标值的下标。']
HIRING = '搜索组招聘算法实习生，每周至少三天，具体名额待确认。'
# 模拟图文帖里的媒体文件，仅用于走通下载、校验和归档。
GIF = base64.b64decode('R0lGODlhAQABAIAAAGC9qwAAACwAAAAAAQABAAACAkQBADs=')


def page(row, recheck):
    n = row['n']
    title = row['title']
    text = COMPANY + TEAM + '，一面。' + QUESTIONS[n-1] if n < 3 else COMPANY + HIRING
    comment = dict(rank=1, id='c1', parent='c1', userId='writer', is_author=True, is_reply=False,
                   author='示例作者', text='补充说明，以上为虚构案例。', images=[], time='', reply_to='')
    return dict(ok=True, data=dict(title=title, content=text, authorID='writer', author='示例作者',
        url=row['url'], date='示例日期', slides=['0'], items=[comment], comments='1', interactCount='1',
        media=[dict(type='image', url='https://example.org/demo.gif')], end=True, remaining=[]))


def answer(task):
    stage, n, _ = task
    with store.connect(search.ADMIN, True) as db:
        if stage == '全文研判':
            row = db.execute('SELECT * FROM review_status WHERE n=?', (n,)).fetchone()
            facts = [dict(字段=k, 内容=v, 口径='作者自述', 来源=['正文'])
                     for k, v in [('公司', COMPANY), ('团队', TEAM)]]
            questions = []
            if n < 3:
                questions.append(dict(轮次='一面', 原始问法=QUESTIONS[n-1], 表述='原文', 类型='手撕代码',
                                      知识方向='二分查找', 上下文='未披露', 口径='作者自述', 来源=['正文']))
            else:
                facts.append(dict(字段='其他', 内容='招聘机会，' + HIRING, 口径='招聘者自述', 来源=['正文']))
            return dict(编号=n, 上版=0, 评论数=row['comments'], 采集序号=row['fetch_seq'],
                        技术面经=n < 3, 求职情报=n == 3, 已读媒体=['图1'], 理由='示例面经' if n < 3 else '示例直招',
                        来源=['正文'], 经历=[dict(信息=facts, 问题=questions)])
        if stage == '归题':
            m = dedup.match(n, ['二分查找'])
            item = dict(条目=n, 库版本=m['库版本'], 关键词=m['关键词'], 理由='考察有序数组左边界查找')
            if m['候选']:
                return dict(item, 决定='归入', 题号=m['候选'][0]['题号'])
            return dict(item, 决定='新建', 模块='CO', 分类='二分查找', 标准题=QUESTIONS[0])
        if stage == '招聘信息整理':
            offer = dict(机会=0, 公司=COMPANY, 团队=TEAM, 岗位='算法实习生', 性质='实习', 时长='每周至少三天',
                         匹配='待确认', 建议='核对名额和申请日期', 口径='直招', 状态='待核实', 来源=['正文'])
            return dict(**jobs.guard(jobs.lead(db, n)), 理由='示例招募未标注日期', 岗位列表=[offer])
        if stage == '公司情报汇总':
            return dict(任务=n, 结论=[dict(类型='资料结论', 内容=HIRING, 证据=list(intel_summary.sources(db,n)))])
        raise ValueError(stage)


def build(root):
    with patch.object(search, 'ADMIN', root), patch.object(search, 'BATCHES', root / '采集批次'):
        search.initialize()
        with store.connect(root) as db:
            store.configure(db, '公司', COMPANY, {'公司':COMPANY, '目标团队':[TEAM]})
            store.configure(db, '主题', COMPANY, {'主题':COMPANY, '搜索词':['示例搜索'], '每词条数':'3'})
        titles = ['算法一面 · 返回左边界', '搜索组面试 · 二分查找', '搜索组实习招募']
        hits = [dict(rank=i, title=t, url=f'https://www.xiaohongshu.com/explore/{i:024x}')
                for i,t in enumerate(titles, 1)]
        with patch.object(search, 'request', return_value=json.dumps(dict(ok=True, data=hits))):
            batch = search.run('run', COMPANY)
        folder = search.BATCHES / batch
        screen.run(folder, selected=[1,2,3])
        with patch.object(fetch, 'page', side_effect=page), patch.object(fetch, 'call', side_effect=AssertionError), \
                patch.object(detail_media, 'image', side_effect=lambda item: detail_media.store(item[0], GIF, 'image')):
            if fetch.run(folder, 'run', []) or fetch.run(folder, 'check', []):
                raise ValueError('模拟采集未通过')
        samples = {
            '分级/示例.tsv':'CO01\tP0\t两篇面经都考察了边界条件。\n',
            '答案/CO01.md':'维护左闭右开区间。若中点元素小于目标，就把左端移到中点后一位，否则把右端移到中点。两端相遇时返回左端。时间复杂度 O(log n)。',
            '知识/binary-search.md':'# 二分查找\n## bounds | 为什么能找到最左位置 | CO01\n始终保持左端之前的数都小于目标，右端及之后的数都大于等于目标。遇到相等时继续向左收缩。空数组返回 0，所有元素都小于目标时返回数组长度。'
        }
        for file, text in samples.items():
            dest = root / 'study' / file
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding='utf-8')
        with patch.object(finish, 'decide', side_effect=answer):
            if finish.run(batch, [], session=False):
                raise ValueError('模拟整理未通过')
        print('虚构示例已生成，仅用于预览。请打开', root / '求职知识库.html')


if __name__ == '__main__':
    search.ADMIN.mkdir(exist_ok=True)
    build(Path(tempfile.mkdtemp(dir=search.ADMIN, prefix='demo-')))
