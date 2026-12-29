"""一个请求关联一份不可变的任务清单。沿用单机 SQLite 和单 Worker。"""
import json
import logging
from time import perf_counter
from app.core.telemetry import trace, record

from app.services import video_jobs as jobs

log = logging.getLogger(__name__)


def init_flows():
    with jobs.database() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS video_flows (
                request_id TEXT PRIMARY KEY,
                cid TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
                job_ids TEXT NOT NULL,
                message_id INTEGER UNIQUE REFERENCES messages(message_id) ON DELETE CASCADE,
                question TEXT, llm TEXT,
                state TEXT NOT NULL DEFAULT 'staged' CHECK(state IN (
                    'staged','waiting','running','done','partial','cancelled','expired')),
                tries INTEGER NOT NULL DEFAULT 0,
                answer TEXT NOT NULL DEFAULT '',
                sources TEXT NOT NULL DEFAULT '[]',
                expires INTEGER NOT NULL DEFAULT (unixepoch()+3600)
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS flow_queue ON video_flows(state, message_id)
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS video_origins (
                job_id TEXT PRIMARY KEY REFERENCES video_jobs(job_id) ON DELETE CASCADE,
                request_id TEXT NOT NULL
            )
        """)
        # 同一会话、相同任务、问题及模型只保留一份有效解读。
        db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS flow_once
            ON video_flows(cid, job_ids, question, llm)
            WHERE state NOT IN ('staged','cancelled','expired')
        """)
        db.execute("""
            CREATE TRIGGER IF NOT EXISTS resume_retried_flow
            AFTER UPDATE OF status ON video_jobs
            WHEN OLD.status='failed' AND NEW.status='queued'
            BEGIN
                UPDATE video_flows SET state='waiting', answer='', sources='[]'
                WHERE state IN ('partial','running') AND expires>unixepoch()
                  AND EXISTS (SELECT 1 FROM json_each(video_flows.job_ids) WHERE value=NEW.job_id);
            END
        """)


def capture(db, ctx, batch):
    rows = db.execute("""
        SELECT l.job_id FROM chat_video_jobs l JOIN video_jobs j USING(job_id)
        WHERE l.conversation_id=? AND l.batch=? AND j.user_id=? ORDER BY l.job_id
    """, (ctx.conversation_id, batch, ctx.user_id)).fetchall()
    if not rows:
        raise ValueError("未找到本次任务")
    ids = json.dumps([r["job_id"] for r in rows])
    db.executemany("INSERT OR IGNORE INTO video_origins VALUES(?,?)",
                   [(r["job_id"], ctx.request_id) for r in rows])
    db.execute("""
        INSERT INTO video_flows(request_id,cid,job_ids) VALUES (?,?,?)
        ON CONFLICT(request_id) DO NOTHING
    """, (ctx.request_id, ctx.conversation_id, ids))


def activate(db, uid, cid, message_id, question, request_id, llm):
    # 仍在 save_turn 的事务内，不能另开写连接。
    changed = db.execute("""
        UPDATE OR IGNORE video_flows
        SET message_id=?, question=?, llm=?, state='waiting'
        WHERE request_id=? AND cid=? AND state='staged' AND expires>unixepoch()
        AND EXISTS (SELECT 1 FROM conversations WHERE conversation_id=? AND user_id=?)
    """, (message_id, question, llm, request_id, cid, cid, uid))
    if not changed.rowcount:
        # 相同输入已经有一条有效解读，继续在原回执下显示。
        db.execute("DELETE FROM video_flows WHERE request_id=? AND cid=? AND state='staged'",
                   (request_id, cid))


def recover():
    # 仅在原 Worker 成功取得独占进程锁后运行一次。
    with jobs.database() as db:
        db.execute("""
            UPDATE video_flows SET state=CASE WHEN tries<2 THEN 'waiting' ELSE 'partial' END,
                answer=CASE WHEN tries<2 THEN '' ELSE '解读多次中断，请查看检测报告。' END
            WHERE state='running'
        """)


def claim():
    with jobs.database() as db:
        # 启动脚本可能先拉起 Worker，首次建库时等待 FastAPI 准备完业务表。
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='chat_video_jobs'").fetchone():
            return None
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM video_flows WHERE state='staged' AND expires<=unixepoch()")
        db.execute("""
            UPDATE video_flows SET state='expired', answer='等待解读已过期，检测报告仍可查询。'
            WHERE state='waiting' AND expires<=unixepoch()
        """)
        row = db.execute("""
            SELECT f.*, c.user_id AS uid FROM video_flows f
            JOIN conversations c ON c.conversation_id=f.cid
            WHERE f.state='waiting' AND json_array_length(f.job_ids) BETWEEN 1 AND 2
              AND NOT EXISTS (
                SELECT 1 FROM json_each(f.job_ids) AS x
                LEFT JOIN chat_video_jobs l ON l.job_id=x.value AND l.conversation_id=f.cid
                LEFT JOIN video_jobs j ON j.job_id=l.job_id AND j.user_id=c.user_id
                WHERE j.job_id IS NULL OR j.status NOT IN ('succeeded','failed')
              )
            ORDER BY f.message_id LIMIT 1
        """).fetchone()
        if not row:
            return None
        db.execute("""
            UPDATE video_flows SET state='running', tries=tries+1
            WHERE request_id=? AND state='waiting'
        """, (row["request_id"],))
        rows = db.execute("""
            SELECT j.model, j.status, j.result_json FROM video_jobs j
            JOIN chat_video_jobs l ON l.job_id=j.job_id
            WHERE l.conversation_id=? AND j.user_id=?
              AND j.job_id IN (SELECT value FROM json_each(?))
            ORDER BY j.model DESC
        """, (row["cid"], row["uid"], row["job_ids"])).fetchall()
        return dict(row), [dict(r) for r in rows]


def run_one():
    item = claim()
    if not item:
        return False
    plan, rows = item
    with trace(plan["request_id"], "followup"):
        return _finish(plan, rows)


def _finish(plan, rows):
    started = perf_counter()
    try:
        from app.agents.video_supervisor import resume
        reports, failed = [], []
        for r in rows:
            if r["status"] == "succeeded" and r["result_json"]:
                reports.append({"media_type": "video", "result": json.loads(r["result_json"])})
            else:
                failed.append(r["model"])
        answer, sources = resume(plan, reports, failed)
        state = "partial" if failed else "done"
    except Exception as exc:
        log.warning("视频解读异常 %s", type(exc).__name__)
        answer, sources, state = "解读未完成，请查看原报告。", [], "partial"

    with jobs.database() as db:
        saved = db.execute("""
            UPDATE video_flows SET state=?, answer=?, sources=?
            WHERE request_id=? AND state='running' AND tries=?
        """, (state, answer, json.dumps(sources, ensure_ascii=False),
              plan["request_id"], plan["tries"] + 1))
    record("insight_saved", started=started, status=state if saved.rowcount else "superseded")
    return True


def list_flows(uid, cid):
    with jobs.database() as db:
        rows = db.execute("""
            SELECT f.message_id, f.state, f.answer, f.sources
            FROM video_flows f JOIN conversations c ON c.conversation_id=f.cid
            WHERE c.user_id=? AND f.cid=? AND f.message_id IS NOT NULL
            ORDER BY f.message_id
        """, (uid, cid)).fetchall()
    return [{**dict(r), "sources": json.loads(r["sources"])} for r in rows]


def cancel(uid, cid, mid):
    with jobs.database() as db:
        return db.execute("""
            UPDATE video_flows SET state='cancelled', answer='已取消后续解读。'
            WHERE cid=? AND message_id=? AND state='waiting' AND expires>unixepoch()
              AND EXISTS (SELECT 1 FROM conversations WHERE conversation_id=? AND user_id=?)
        """, (cid, mid, cid, uid)).rowcount == 1
