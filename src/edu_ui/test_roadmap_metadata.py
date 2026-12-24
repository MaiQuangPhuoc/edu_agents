import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from src.edu_planning import path_store
from src.edu_ui import roadmap_api


class LearningPathMetadataTests(unittest.TestCase):
    student_id = "metadata_test_student"

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path_dir_patch = patch.object(path_store, "PATH_DIR", Path(self.temp_dir.name))
        self.student_patch = patch.object(roadmap_api, "student_id", return_value=self.student_id)
        self.path_dir_patch.start()
        self.student_patch.start()

    def tearDown(self):
        self.student_patch.stop()
        self.path_dir_patch.stop()
        self.temp_dir.cleanup()

    def create_plan(self, title):
        plan_id = str(uuid.uuid4())
        data = {
            "plan_id": plan_id,
            "student_id": self.student_id,
            "subject": "Toán",
            "title": title,
            "current_phase": 1,
            "schedule": {
                "start_date": "2026-01-01",
                "end_date": "2026-01-07",
                "sessions_per_week": 2,
                "minutes_per_session": 45,
                "total_weeks": 1,
            },
            "overview": {"muc_tieu_tong": "Mục tiêu cũ"},
            "weeks": [{
                "week_no": 1,
                "start_date": "2026-01-01",
                "end_date": "2026-01-07",
                "goal": "Hoàn thành mục tiêu",
                "sessions": [{
                    "session_id": "session-1",
                    "date": "2026-01-01",
                    "start_time": "08:00",
                    "minutes": 45,
                    "type": "lesson",
                    "difficulty": "easy",
                    "chapter_id": "1",
                    "lesson": "Bài học",
                    "key_points": [],
                    "must_know": [],
                    "must_understand": [],
                    "related": [],
                    "activities": [],
                    "resources": [],
                    "completed": False,
                }],
            }],
        }
        return plan_id, path_store.save_learning_path(self.student_id, data)

    def test_metadata_update_preserves_sessions_and_updates_latest_mirror(self):
        plan_id, archive = self.create_plan("Tên cũ")

        updated = roadmap_api.update_metadata(
            plan_id,
            roadmap_api.LearningPathMetadata(title="  Tên mới  "),
        )

        saved = path_store.load_learning_path(self.student_id, plan_id)
        latest = path_store.load_learning_path(self.student_id)
        self.assertEqual(updated["path"]["title"], "Tên mới")
        self.assertEqual(saved["overview"]["muc_tieu_tong"], "Mục tiêu cũ")
        self.assertEqual(saved["weeks"], latest["weeks"])
        self.assertEqual(latest["title"], "Tên mới")
        self.assertEqual(latest["overview"]["muc_tieu_tong"], "Mục tiêu cũ")
        self.assertTrue(archive.exists())

    def test_update_rejects_blank_title(self):
        plan_id, _ = self.create_plan("Tên")

        with self.assertRaises(HTTPException) as raised:
            roadmap_api.update_metadata(
                plan_id,
                roadmap_api.LearningPathMetadata(title=" "),
            )

        self.assertEqual(raised.exception.status_code, 422)

    def test_metadata_http_route_updates_only_the_title(self):
        plan_id, _ = self.create_plan("Tên ban đầu")
        app = FastAPI()
        app.include_router(roadmap_api.router)

        with TestClient(app) as client:
            response = client.put(
                f"/api/ui/roadmaps/{plan_id}/metadata",
                json={"title": "Tên đã đổi"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["path"]["title"], "Tên đã đổi")
        saved = path_store.load_learning_path(self.student_id, plan_id)
        self.assertEqual(saved["overview"]["muc_tieu_tong"], "Mục tiêu cũ")

    def test_delete_removes_selected_plan_and_restores_another_latest_plan(self):
        first_id, first_archive = self.create_plan("Lộ trình đầu")
        second_id, second_archive = self.create_plan("Lộ trình kế")

        result = roadmap_api.remove(second_id)

        self.assertTrue(result["deleted"])
        self.assertFalse(second_archive.exists())
        self.assertTrue(first_archive.exists())
        self.assertEqual(path_store.load_learning_path(self.student_id)["plan_id"], first_id)

    def test_delete_last_plan_removes_its_latest_mirror(self):
        plan_id, archive = self.create_plan("Lộ trình duy nhất")

        roadmap_api.remove(plan_id)

        self.assertFalse(archive.exists())
        self.assertIsNone(path_store.load_learning_path(self.student_id))


if __name__ == "__main__":
    unittest.main()
