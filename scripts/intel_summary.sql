BEGIN IMMEDIATE;
-- 研判条目会随重审更换编号。这里按内容保留可引用的情报，并记录上次处理到的版本。
CREATE TABLE intel_targets(
    company TEXT, team TEXT, PRIMARY KEY(company,team)
);
CREATE TABLE intel_seen(
    id TEXT PRIMARY KEY REFERENCES notes(id), version INTEGER NOT NULL REFERENCES review_versions(version)
);
CREATE TABLE intel_facts(
    fact INTEGER PRIMARY KEY, id TEXT NOT NULL REFERENCES notes(id), episode INTEGER NOT NULL,
    company TEXT NOT NULL, team TEXT NOT NULL, topic TEXT NOT NULL,
    field TEXT NOT NULL, content TEXT NOT NULL, voice TEXT NOT NULL, evidence TEXT NOT NULL,
    published TEXT NOT NULL, context TEXT NOT NULL, issue TEXT NOT NULL,
    item INTEGER REFERENCES review_items(item), active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX intel_by_note ON intel_facts(id,active);
CREATE INDEX intel_by_scope ON intel_facts(company,topic,team,active);
CREATE TABLE intel_tasks(
    task INTEGER PRIMARY KEY, company TEXT NOT NULL, team TEXT NOT NULL, topic TEXT NOT NULL,
    created TEXT NOT NULL, finished TEXT
);
CREATE INDEX intel_by_task ON intel_tasks(company,team,topic,task);
CREATE TABLE intel_inputs(
    task INTEGER REFERENCES intel_tasks(task), fact INTEGER REFERENCES intel_facts(fact),
    PRIMARY KEY(task,fact)
);
CREATE TABLE intel_claims(
    task INTEGER REFERENCES intel_tasks(task), pos INTEGER, kind TEXT NOT NULL, content TEXT NOT NULL,
    PRIMARY KEY(task,pos)
);
CREATE TABLE intel_citations(
    task INTEGER, pos INTEGER, fact INTEGER, PRIMARY KEY(task,pos,fact),
    FOREIGN KEY(task,pos) REFERENCES intel_claims(task,pos),
    FOREIGN KEY(task,fact) REFERENCES intel_inputs(task,fact)
);
CREATE VIEW intel_status AS
WITH latest AS (
    SELECT max(task) AS task FROM intel_tasks GROUP BY company,team,topic
), blocked AS (
    SELECT DISTINCT i.task FROM latest l JOIN intel_inputs i USING(task)
    JOIN intel_facts f USING(fact) JOIN intel_seen s USING(id)
    JOIN review_status r ON r.id=f.id
    WHERE s.version<>r.version OR r.state NOT IN ('沿用历史','已研判')
)
SELECT t.*,
    CASE WHEN NOT EXISTS (SELECT 1 FROM intel_inputs i WHERE i.task=t.task) THEN '已撤回'
         WHEN b.task IS NOT NULL THEN '等待研判'
         WHEN t.finished IS NULL THEN '待汇总' ELSE '已汇总' END AS state
FROM latest l JOIN intel_tasks t USING(task) LEFT JOIN blocked b USING(task);

CREATE VIEW intel_queue AS SELECT * FROM intel_status WHERE state='待汇总';
CREATE VIEW intel_current AS
SELECT t.company,t.team,t.topic,t.task,t.finished,c.pos,c.kind,c.content
FROM intel_status t JOIN intel_claims c USING(task)
WHERE t.state='已汇总' AND c.kind<>'不采用';
