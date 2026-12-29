"""单 API 进程的滑动窗口限流，以及可跨重启的请求去重。"""
from collections import deque
import math
import re
from threading import Lock
from time import monotonic

from fastapi import HTTPException

from app.services.video_jobs import database


class WriteLimits:
    def __init__(self):
        self.windows = {}
        self.lock = Lock()
        self.last_gc = 0

    def check(self, bucket, identity, limit):
        with self.lock:
            now = monotonic()
            if now - self.last_gc >= 60:
                self.windows = {k: q for k, q in self.windows.items() if q[-1] > now - 60}
                self.last_gc = now
            q = self.windows.setdefault((bucket, identity), deque())
            while q and q[0] <= now - 60:
                q.popleft()
            if len(q) >= limit:
                delay = max(1, math.ceil(q[0] + 60 - now))
                raise HTTPException(429, f"请求频繁，请在 {delay} 秒后重试",
                                    headers={"Retry-After": str(delay)})
            q.append(now)


def init_receipts():
    with database() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS chat_receipts (
                user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                cid TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
                nonce TEXT NOT NULL, expires INTEGER NOT NULL,
                PRIMARY KEY(user_id,cid,nonce)
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS receipt_expiry ON chat_receipts(expires)")


def reserve(uid, cid, key):
    # 在会话归属校验后、预览/附件/推理之前占位。同一键不重放 SSE 或确认票据。
    if key is None:
        return
    if not re.fullmatch(r"[a-zA-Z0-9_-]{16,80}", key):
        raise HTTPException(422, "请求标识无效")
    with database() as db:
        db.execute("DELETE FROM chat_receipts WHERE expires<=unixepoch()")
        inserted = db.execute("""
            INSERT INTO chat_receipts VALUES(?,?,?,unixepoch()+86400)
            ON CONFLICT(user_id,cid,nonce) DO NOTHING
        """, (uid, cid, key))
        if not inserted.rowcount:
            raise HTTPException(409, "本次请求已受理，请刷新核对会话记录")
