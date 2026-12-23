"""Run with python -m unittest discover -s tests. No live credentials or services."""
import json
import secrets
import tempfile
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.agents import research
from app.core.config import settings
from app.main import app
from app.routers import conversations as routes
from app.services import conversations, llm, video_jobs


def chunk(text, finish=None):
    choice = SimpleNamespace(delta=SimpleNamespace(content=text), finish_reason=finish)
    return SimpleNamespace(choices=[choice])


async def retrieve(condition):
    row = dict(url="https://openaccess.thecvf.com/test.pdf", page=5, table_no=1,
               left_map=98.46, right_map=70.46, gap_pp=28.0)
    return {
        "compare_d3": {"status": "ok" if condition == "benchmark" else "no_pair", "row": row},
        "search_d3": {"status": "ok", "hits": [
            {"text": "sample", "chunk_id": "t1", "url": row["url"], "page": 1},
        ]},
    }


class StreamTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.multiple(video_jobs, DATA_DIR=root, VIDEO_DIR=root / "videos"))
        stack.enter_context(patch.object(settings, "REDIS_ENABLED", False))
        stack.enter_context(patch.object(research, "retrieve", retrieve))
        reply = dict(answer="测试说明", total_tokens=1, model="mock")
        stack.enter_context(patch.object(research, "generate", return_value=reply))
        config = dict(api_key="test", base_url="test", model_name="test", extra_body={})
        stack.enter_context(patch.object(llm, "get_model_config", return_value=config))
        client = stack.enter_context(patch.object(llm, "OpenAI"))
        self.create = client.return_value.__enter__.return_value.chat.completions.create
        self.create.return_value = nullcontext([chunk("测试"), chunk("回答\n"), chunk("", "stop")])
        self.c = stack.enter_context(TestClient(app))
        self.login("owner")
        chat = self.c.post("/conversations", json={"title": "测试"}).json()
        self.path = "/conversations/" + chat["conversation_id"]

    def login(self, name):
        auth = {"username": name, "password": secrets.token_urlsafe(14)}
        self.assertEqual(self.c.post("/auth/register", json=auth).status_code, 201)
        self.assertEqual(self.c.post("/auth/login", json=auth).status_code, 200)

    def events(self, condition=None):
        body = {"content": "hello", "research_condition": condition}
        response = self.c.post(self.path + "/chat/stream", json=body)
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/event-stream", response.headers["content-type"])
        return [json.loads(line[6:]) for line in response.text.splitlines() if line]

    def history(self):
        return self.c.get(self.path).json()["messages"]

    def test_stream_and_reload(self):
        for condition in (None, "benchmark", "jpeg_q60"):
            events = self.events(condition)
            self.assertEqual(events[-1]["type"], "done")
            saved = self.history()[-1]
            self.assertEqual(saved["content"], "".join(
                e["text"] for e in events if e["type"] == "delta"
            ))
            self.assertEqual(saved["sources"], events[-1]["sources"])
            if condition is None:
                self.assertEqual(saved["content"], "测试回答\n")
                self.assertTrue(self.create.call_args.kwargs["stream"])
            elif condition == "benchmark":
                self.assertEqual(len(saved["sources"]), 2)
                self.assertIn("28.00", saved["content"])
            else:
                self.assertIn("无法给出", saved["content"])
                self.assertNotIn("28.00", saved["content"])
                self.assertEqual(len(saved["sources"]), 1)
        self.assertEqual(len(self.history()), 6)
        old = self.c.post(self.path + "/chat", json={"content": "test", "research_condition": "benchmark"})
        self.assertEqual(old.status_code, 200)
        self.assertEqual(self.history()[-1]["sources"], old.json()["sources"])

    def test_incomplete_and_conflict(self):
        self.create.return_value = nullcontext([chunk("partial"), chunk("", "length")])
        self.assertEqual(self.events()[-1]["type"], "error")
        with patch.object(routes, "stream_text", return_value=iter(["ok"])), \
                patch.object(conversations, "save_turn", return_value=None):
            self.assertEqual(self.events()[-1]["type"], "error")
        self.assertEqual(self.history(), [])

    def test_access(self):
        path = self.path + "/chat/stream"
        self.assertEqual(self.c.post(path, json={"content": "a", "research_condition": "bad"}).status_code, 422)
        self.c.post("/auth/logout")
        self.assertEqual(self.c.post(path, json={"content": "a"}).status_code, 401)
        self.login("other")
        self.assertEqual(self.c.post(path, json={"content": "a"}).status_code, 404)
        self.create.assert_not_called()

    def test_migration_keeps_history(self):
        self.events()
        with video_jobs.database() as db:
            db.execute("ALTER TABLE messages DROP COLUMN sources_json")
        conversations.init_conversations()
        conversations.init_conversations()
        self.assertEqual(self.history()[-1]["content"], "测试回答\n")
        self.assertEqual(self.history()[-1]["sources"], [])
