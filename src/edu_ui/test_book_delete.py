import tempfile
import unittest
from pathlib import Path
from contextlib import contextmanager
from unittest.mock import patch

from fastapi import HTTPException

from src.edu_ui import book_api
from src.modules.rag.auto_indexing import collections


class FakeQdrantClient:
    fail_delete = False
    selector = None

    def __init__(self, **kwargs):
        self.closed = False

    def collection_exists(self, collection_name):
        return True

    def scroll(self, **kwargs):
        return [object()], None

    def delete(self, collection_name, points_selector, wait):
        type(self).selector = points_selector
        if type(self).fail_delete:
            raise RuntimeError('Qdrant unavailable')

    def close(self):
        self.closed = True


class BookDeleteTests(unittest.TestCase):
    def setUp(self):
        FakeQdrantClient.fail_delete = False
        FakeQdrantClient.selector = None

    @contextmanager
    def _configured_record(self, fail_delete=False):
        temporary = tempfile.TemporaryDirectory()
        root = Path(temporary.name)
        upload_root = root / 'uploads'
        upload_root.mkdir()
        pdf_path = upload_root / 'book.pdf'
        pdf_path.write_bytes(b'%PDF-test')
        record = {
            'document_id': 'library-document-123',
            'display_name': 'Toán 10',
            'rag_ready': True,
            'collection_name': 'books',
            'uploaded_pdf_path': str(pdf_path),
        }
        FakeQdrantClient.fail_delete = fail_delete
        try:
            with patch.object(book_api, 'DATA', root / 'data'), patch.object(
                book_api, 'UPLOAD_ROOT', upload_root
            ), patch.object(
                collections,
                'validate_qdrant_configuration',
                return_value=('http://qdrant.invalid', None, 'default'),
            ), patch(
                'qdrant_client.QdrantClient', FakeQdrantClient
            ):
                book_api.write_items(book_api.storage('hs_002'), [record])
                yield pdf_path, record
        finally:
            temporary.cleanup()

    def test_deletes_qdrant_points_pdf_and_library_record(self):
        with self._configured_record() as (pdf_path, _):
            result = book_api.delete_book('library-document-123', 'hs_002')

            self.assertEqual(result, {'removed': True, 'deleted_qdrant_points': 1})
            self.assertFalse(pdf_path.exists())
            self.assertEqual(book_api.read_items(book_api.storage('hs_002')), [])
            condition = FakeQdrantClient.selector.filter.must[0]
            self.assertEqual(condition.key, 'metadata.document_id')
            self.assertEqual(condition.match.value, 'library-document-123')

    def test_keeps_library_record_and_pdf_when_qdrant_delete_fails(self):
        with self._configured_record(fail_delete=True) as (pdf_path, record):
            with self.assertRaises(HTTPException) as raised:
                book_api.delete_book('library-document-123', 'hs_002')

            self.assertEqual(raised.exception.status_code, 502)
            self.assertTrue(pdf_path.exists())
            self.assertEqual(book_api.read_items(book_api.storage('hs_002')), [record])


if __name__ == '__main__':
    unittest.main()
