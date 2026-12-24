import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from src.edu_ui import exam_api


class ExamMetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.source_dir = Path(self.temp_dir.name)
        self.exam_path = self.source_dir / "toan_ui_test.json"
        self.questions = [{
            "question": "1 + 1 = ?",
            "options": {"A": "1", "B": "2"},
            "answer": "B",
        }]
        self.exam_path.write_text(
            json.dumps({"title": "Đề cũ", "questions": self.questions}, ensure_ascii=False),
            encoding="utf-8",
        )
        self.source_patch = patch.object(exam_api, "SOURCE_DIR", self.source_dir)
        self.source_patch.start()
        self.exam_id = "test_exam--toan_ui_test"

    def tearDown(self):
        self.source_patch.stop()
        self.temp_dir.cleanup()

    def test_metadata_update_preserves_questions_and_writes_description(self):
        result = exam_api.update_exam_metadata(
            self.exam_id,
            exam_api.ExamMetadata(title="  Đề mới  ", description="  Ôn tập chương 1  "),
        )

        saved = json.loads(self.exam_path.read_text(encoding="utf-8"))
        self.assertEqual(result["title"], "Đề mới")
        self.assertEqual(saved["description"], "Ôn tập chương 1")
        self.assertEqual(saved["questions"], self.questions)
        loaded, _ = exam_api.find_exam(self.exam_id)
        self.assertEqual(loaded["description"], "Ôn tập chương 1")

    def test_metadata_update_rejects_empty_title(self):
        with self.assertRaises(HTTPException) as raised:
            exam_api.update_exam_metadata(
                self.exam_id,
                exam_api.ExamMetadata(title=" ", description=""),
            )
        self.assertEqual(raised.exception.status_code, 422)

    def test_delete_removes_only_the_selected_source_exam(self):
        untouched = self.source_dir / "toan_other.json"
        untouched.write_text(json.dumps(self.questions), encoding="utf-8")

        result = exam_api.delete_exam(self.exam_id)

        self.assertTrue(result["deleted"])
        self.assertFalse(self.exam_path.exists())
        self.assertTrue(untouched.exists())

    def test_metadata_update_preserves_legacy_list_format(self):
        self.exam_path.write_text(json.dumps(self.questions), encoding="utf-8")

        exam_api.update_exam_metadata(
            self.exam_id,
            exam_api.ExamMetadata(title="Đề từ danh sách", description="Mô tả"),
        )

        saved = json.loads(self.exam_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["questions"], self.questions)
        self.assertEqual(saved["title"], "Đề từ danh sách")


if __name__ == "__main__":
    unittest.main()
