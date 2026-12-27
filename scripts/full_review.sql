BEGIN IMMEDIATE;

-- 每次提交保留独立版本。旧版仅登记已有研判的采集基线，不猜测双线判断。
CREATE TABLE review_versions(
    version INTEGER PRIMARY KEY,
    id TEXT NOT NULL REFERENCES notes(id),
    fetch_seq INTEGER NOT NULL REFERENCES fetch_log(seq),
    captured TEXT NOT NULL,
    reviewed_at TEXT,
    technical INTEGER CHECK(technical IN (0,1)),
    intelligence INTEGER CHECK(intelligence IN (0,1)),
    reason TEXT,
    CHECK((reviewed_at IS NULL AND technical IS NULL AND intelligence IS NULL AND reason IS NULL)
       OR (reviewed_at IS NOT NULL AND technical IS NOT NULL AND intelligence IS NOT NULL AND reason IS NOT NULL))
);
CREATE INDEX review_history ON review_versions(id,version);

-- 同一笔记可包含多家公司的多段经历。归属、情报和问题均绑定到具体经历。
CREATE TABLE review_experiences(
    experience INTEGER PRIMARY KEY,
    version INTEGER NOT NULL REFERENCES review_versions(version),
    position INTEGER NOT NULL,
    UNIQUE(version,position)
);
CREATE TABLE review_items(
    item INTEGER PRIMARY KEY,
    experience INTEGER NOT NULL REFERENCES review_experiences(experience),
    field TEXT NOT NULL, content TEXT NOT NULL, voice TEXT NOT NULL,
    round TEXT, question_type TEXT, topic TEXT, context TEXT, wording TEXT
);
CREATE INDEX items_by_experience ON review_items(experience);
-- item 为空表示整篇取舍的依据。保留平台评论 ID 和当时的引用序号。
CREATE TABLE review_evidence(
    version INTEGER NOT NULL REFERENCES review_versions(version),
    item INTEGER REFERENCES review_items(item),
    source TEXT NOT NULL, comment_id TEXT, media_path TEXT
);
CREATE INDEX evidence_by_version ON review_evidence(version,item);

CREATE VIEW review_status AS
SELECT n.id,n.n,n.title,c.captured,c.top_level+c.replies AS comments,
       f.seq AS fetch_seq,f.issue,v.version,v.technical,v.intelligence,
       CASE WHEN f.seq IS NULL OR f.status='异常' THEN '采集异常'
            WHEN v.version IS NULL THEN '待研判'
            WHEN v.captured IS NOT c.captured OR prev.archived IS NOT c.top_level+c.replies
              OR prev.issue IS NOT f.issue THEN '待更新'
            WHEN v.reviewed_at IS NULL THEN '沿用历史'
            ELSE '已研判' END AS state
FROM capture c JOIN notes n USING(id)
LEFT JOIN fetch_log f ON f.seq=(SELECT max(seq) FROM fetch_log WHERE id=n.id)
LEFT JOIN review_versions v ON v.version=(SELECT max(version) FROM review_versions WHERE id=n.id)
LEFT JOIN fetch_log prev ON prev.seq=v.fetch_seq;

CREATE VIEW review_queue AS SELECT * FROM review_status WHERE state IN ('待研判','待更新');

-- 下游只读取当前有效的新版结果。原 questions 与 question_map 留给题库归并流程。
CREATE VIEW review_current_items AS
SELECT s.n,s.id,s.version,e.position AS episode,i.*
FROM review_status s JOIN review_experiences e USING(version)
JOIN review_items i USING(experience) WHERE s.state='已研判';
