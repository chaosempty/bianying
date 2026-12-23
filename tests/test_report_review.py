"""报告判读与账号隔离。使用临时 SQLite，无需权重或云端服务。"""
from contextlib import ExitStack
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.review_demo import sample
from app.services import reports, video_jobs
from app.services.report_review import PROFILES, file_meta, review


class ReviewTests(unittest.TestCase):
    def test_signals_and_boundaries(self):
        left = sample("CNNDetection", 0.91)
        for score, expected in [
            (0.92, "agree"), (0.0, "disagree"), (0.5, "insufficient"),
            (float("nan"), "insufficient"), (1.4, "insufficient"),
        ]:
            with self.subTest(score=score):
                result = review([left, sample("UniversalFakeDetect", score)])
                self.assertEqual(result["relation"], expected)
                self.assertEqual(result["verdict"], "uncertain")

    def test_same_bytes_not_same_filename(self):
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / "a.png", Path(td) / "b.png"
            a.write_bytes(b"sample")
            b.write_bytes(a.read_bytes())
            left = sample("CNNDetection", 0.1)
            right = sample("UniversalFakeDetect", 0.2)
            left["result"].update(filename=a.name, **file_meta(a, "CNNDetection"))
            right["result"].update(filename=b.name, **file_meta(b, "UniversalFakeDetect"))
            self.assertEqual(review([left, right])["relation"], "agree")
            b.write_bytes(b"other")
            right["result"].update(filename=a.name, **file_meta(b, "UniversalFakeDetect"))
            self.assertEqual(review([left, right])["relation"], "insufficient")
            right["result"].pop("input_sha256")
            self.assertEqual(review([left, right])["relation"], "insufficient")

    def test_old_reports_and_incompatible_configs(self):
        left = sample("CNNDetection", 0.9)
        right = sample("UniversalFakeDetect", 0.8)
        right["result"].pop("profile")
        result = review([left, right])
        self.assertEqual(result["relation"], "insufficient")
        self.assertEqual(result["rows"][1]["score"], 0.8)
        self.assertEqual(result["rows"][1]["signal"], "unknown")
        self.assertEqual(review([left, left])["relation"], "insufficient")

    def test_d3_has_direction_without_threshold(self):
        video = {
            "media_type": "video",
            "result": dict(model="D3", raw_score=1.55635, sampled_frames=16,
                           score_direction="lower_more_synthetic", profile=PROFILES["D3"],
                           input_sha256="a" * 64, last_sample_seconds=1.875),
        }
        row = review([video])["rows"][0]
        self.assertEqual(row["direction"], "lower_more_synthetic")
        self.assertIsNone(row["reference"])
        self.assertEqual(row["signal"], "unknown")
        self.assertEqual(row["sampling"]["last_sample_seconds"], 1.875)
        self.assertEqual(review([video, sample("CNNDetection", 0.9)])["relation"], "insufficient")


class CompareApiTests(unittest.TestCase):
    def test_report_access_and_validation(self):
        with ExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(patch.multiple(video_jobs, DATA_DIR=root, VIDEO_DIR=root / "videos"))
            stack.enter_context(patch.object(settings, "REDIS_ENABLED", False))
            client = stack.enter_context(TestClient(app))

            def compare(ids, **extra):
                return client.post("/reports/compare", json={"report_ids": ids, **extra})

            def create_user_report(name, model):
                auth = {"username": name, "password": secrets.token_urlsafe(16)}
                client.post("/auth/register", json=auth).raise_for_status()
                client.post("/auth/login", json=auth).raise_for_status()
                with video_jobs.database() as db:
                    uid = db.execute("SELECT user_id FROM users WHERE username=?", (name,)).fetchone()[0]
                return reports.save_image_report(sample(model, 0.9)["result"], uid)

            self.assertEqual(compare(["missing"]).status_code, 401)
            a = create_user_report("alice", "CNNDetection")
            response = compare([a])
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("input_sha256", response.text)
            self.assertEqual(compare([a], score=0.9).status_code, 422)
            for invalid in ([], [a, a], [a, "b", "c"]):
                self.assertEqual(compare(invalid).status_code, 422)
            b = create_user_report("bob", "UniversalFakeDetect")
            self.assertEqual(compare([b, a]).status_code, 404)
            self.assertEqual(compare([b, a]).json(), compare([b, "missing"]).json())
