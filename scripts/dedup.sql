BEGIN IMMEDIATE;

CREATE TABLE bank_aliases(
    alias TEXT PRIMARY KEY, keyword TEXT NOT NULL
);
CREATE TABLE bank_keywords(
    code TEXT REFERENCES standard_questions(code), keyword TEXT NOT NULL,
    PRIMARY KEY(code,keyword)
);
CREATE INDEX bank_keywords_lookup ON bank_keywords(keyword,code);

-- 新题源直接指向全文研判条目，不再用笔记号和两位题序拼接新编号。
CREATE TABLE bank_decisions(
    seq INTEGER PRIMARY KEY, item INTEGER UNIQUE NOT NULL REFERENCES review_items(item),
    code TEXT NOT NULL REFERENCES standard_questions(code),
    decision TEXT NOT NULL CHECK(decision IN ('归入','新建')),
    reason TEXT NOT NULL, decided_at TEXT NOT NULL
);
CREATE INDEX bank_by_code ON bank_decisions(code);
CREATE TABLE bank_item_keywords(
    item INTEGER REFERENCES bank_decisions(item), keyword TEXT NOT NULL,
    PRIMARY KEY(item,keyword)
);

CREATE VIEW bank_queue AS
SELECT r.* FROM review_current_items r
LEFT JOIN bank_decisions d ON d.item=r.item
WHERE r.field='面试题' AND d.item IS NULL;

-- 一个笔记只采用一版题源。整篇归完才切换，避免重审中出现半篇新题、半篇旧题。
-- 重审确认没有技术问题时，新版的空结果也生效。
CREATE VIEW bank_published AS
SELECT v.id,max(v.version) AS version FROM review_versions v
WHERE v.reviewed_at IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM review_experiences e JOIN review_items i USING(experience)
    WHERE e.version=v.version AND i.field='面试题'
    AND NOT EXISTS (SELECT 1 FROM bank_decisions d WHERE d.item=i.item)
) GROUP BY v.id;

CREATE VIEW bank_sources AS
SELECT m.code,n.id,n.n,NULL AS version,NULL AS episode,NULL AS item,
       q.seq AS legacy_seq,q.round,q.text,q.source
FROM questions q JOIN question_map m USING(id,seq) JOIN notes n USING(id)
LEFT JOIN bank_published p ON p.id=q.id WHERE p.id IS NULL
UNION ALL
SELECT d.code,n.id,n.n,p.version,e.position,i.item,NULL,i.round,i.content,
       (SELECT group_concat(r.source,'、') FROM review_evidence r
        WHERE r.version=p.version AND r.item=i.item)
FROM bank_published p JOIN notes n USING(id) JOIN review_experiences e USING(version)
JOIN review_items i USING(experience) JOIN bank_decisions d ON d.item=i.item;

CREATE VIEW bank_counts AS
SELECT s.code,s.section,s.topic,s.question,count(b.id) AS wordings,count(DISTINCT b.id) AS notes
FROM standard_questions s LEFT JOIN bank_sources b ON b.code=s.code GROUP BY s.code;
