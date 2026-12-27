BEGIN IMMEDIATE;
-- 一篇笔记可以提供多个岗位，同一岗位也可由多篇笔记支持。
CREATE TABLE job_legacy(id TEXT PRIMARY KEY REFERENCES notes(id));
CREATE TABLE job_checks(
    seq INTEGER PRIMARY KEY, id TEXT NOT NULL REFERENCES notes(id), at TEXT NOT NULL,
    snapshot TEXT NOT NULL, changed INTEGER NOT NULL
);
CREATE TABLE job_media(seq INTEGER REFERENCES job_checks(seq),pos INTEGER,kind TEXT,bytes INTEGER,PRIMARY KEY(seq,pos));
CREATE INDEX job_check_note ON job_checks(id,changed,seq);
CREATE TABLE job_reviews(
    rev INTEGER PRIMARY KEY, id TEXT NOT NULL REFERENCES notes(id),
    version INTEGER NOT NULL REFERENCES review_versions(version),
    snapshot INTEGER REFERENCES job_checks(seq), reviewed TEXT NOT NULL, reason TEXT NOT NULL
);
CREATE INDEX job_review_note ON job_reviews(id,rev);
CREATE TABLE job_ids(job INTEGER PRIMARY KEY,company TEXT NOT NULL);
CREATE TABLE job_entries(
    rev INTEGER REFERENCES job_reviews(rev), job INTEGER REFERENCES job_ids(job),
    team TEXT, role TEXT NOT NULL, category TEXT NOT NULL, direction TEXT, city TEXT, cohort TEXT, duration TEXT,
    qualifications TEXT, conversion TEXT, channel TEXT, instructions TEXT, fit TEXT NOT NULL,
    advice TEXT NOT NULL, voice TEXT NOT NULL, signal TEXT NOT NULL, signal_date TEXT,
    deadline TEXT, proof TEXT, PRIMARY KEY(rev,job)
);
CREATE INDEX job_history ON job_entries(job,rev);
CREATE TABLE job_refs(
    rev INTEGER, job INTEGER, source TEXT, PRIMARY KEY(rev,job,source),
    FOREIGN KEY(rev,job) REFERENCES job_entries(rev,job)
);

-- 每次查询直接对照上游的最新版本，避免补采后还在展示旧的申请入口。
CREATE VIEW job_inbox AS
WITH leads AS (
    SELECT id FROM job_legacy
    UNION SELECT id FROM job_reviews
    UNION SELECT DISTINCT b.id FROM batch_notes b JOIN search_terms t ON t.batch=b.batch AND t.pos=1
          WHERE t.filters='招聘·最新' AND coalesce(b.decision,'')<>'排除'
    UNION SELECT id FROM review_current_items WHERE voice='招聘者自述'
          OR (field='其他' AND content LIKE '招聘机会%')
          OR field IN ('实习要求','投递渠道','投递时间')
), base AS (
    SELECT n.id,n.n,n.title,s.captured,s.comments,s.state,s.version,s.fetch_seq,s.issue,
        (SELECT max(seq) FROM job_checks c WHERE c.id=n.id AND c.changed) AS snapshot,
        (SELECT max(rev) FROM job_reviews j WHERE j.id=n.id) AS rev,
        (SELECT h.published_at FROM search_hits h JOIN search_batches b USING(batch)
          WHERE h.id=n.id AND b.publication IS NOT NULL AND h.published_at<>''
          ORDER BY b.publication,h.pos,h.ordinal LIMIT 1) AS published
    FROM leads JOIN notes n USING(id) LEFT JOIN review_status s USING(id)
)
SELECT a.*,CASE
    WHEN state IS NULL THEN CASE
        WHEN EXISTS(SELECT 1 FROM fetch_queue q WHERE q.id=a.id) THEN '待采集'
        WHEN EXISTS(SELECT 1 FROM job_legacy l WHERE l.id=a.id) THEN '仅标题'
        ELSE '待初筛' END
    WHEN state NOT IN ('已研判','沿用历史') THEN state
    WHEN j.rev IS NULL OR j.version<>a.version OR j.snapshot IS NOT a.snapshot THEN '待提取'
    WHEN EXISTS(SELECT 1 FROM job_entries e WHERE e.rev=a.rev) THEN '已收录'
    ELSE '不收录' END AS stage
FROM base a LEFT JOIN job_reviews j ON j.rev=a.rev;

CREATE VIEW job_sources AS
SELECT i.company,b.id,b.n,b.published,b.stage,b.issue,b.snapshot,j.reviewed,e.*,
 (SELECT max(at) FROM job_checks c WHERE c.id=b.id) AS checked
FROM job_inbox b JOIN job_reviews j USING(rev) JOIN job_entries e USING(rev) JOIN job_ids i USING(job);

-- 以最近一次有日期的明确发布方信号为准。未标日期的截止优先保守处理。
CREATE VIEW job_current AS
WITH ranked AS (
 SELECT s.*,row_number() OVER(PARTITION BY job ORDER BY
    (signal IN ('已截止','已招满') AND signal_date IS NULL) DESC,
    (signal<>'待核实') DESC,signal_date DESC,(signal IN ('已截止','已招满')) DESC,
    (voice='直招') DESC,published DESC,rev DESC) AS rn,
    max(stage<>'已收录') OVER(PARTITION BY job) AS blocked,
    count(*) OVER(PARTITION BY job) AS sources
 FROM job_sources s
)
SELECT *,CASE
    WHEN blocked THEN '待重审'
    WHEN signal IN ('已截止','已招满') THEN signal
    WHEN deadline<date('now','localtime') THEN '已过期'
    WHEN signal_date IS NULL OR signal='待核实' THEN '待核实'
    WHEN date(signal_date,'+7 days')<=date('now','localtime') THEN '待复核'
    ELSE '在招' END AS status,
    CASE WHEN signal='在招' THEN date(signal_date,'+7 days') END AS recheck
FROM ranked WHERE rn=1;
