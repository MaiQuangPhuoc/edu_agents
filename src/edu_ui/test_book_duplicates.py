import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from src.edu_ui import book_api


class BookDuplicateTests(unittest.TestCase):
    def test_existing_book_identity_is_rejected_before_indexing(self):
        with tempfile.TemporaryDirectory() as temporary:
            data_root = Path(temporary) / 'data'
            book_api.write_items(data_root / 'hs_002.json', [{
                'kind': 'book',
                'document_id': 'existing-doc-id',
                'title': 'Toán 10',
                'subject': 'Toán',
                'series': 'chan_troi',
            }])
            with patch.object(book_api, 'DATA', data_root):
                with self.assertRaises(HTTPException) as raised:
                    asyncio.run(book_api.upload_and_index_book(
                        file=None,
                        student_id='hs_002',
                        title='Toán 10',
                        subject='Toán',
                        series='chan_troi',
                        display_name='Toán 10',
                        description='',
                        document_id=None,
                        stream=False,
                    ))

            self.assertEqual(raised.exception.status_code, 409)
            self.assertEqual(len(book_api.read_items(data_root / 'hs_002.json')), 1)

    def test_fully_existing_qdrant_book_is_not_added_to_library(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data_root = root / 'data'
            upload_root = root / 'uploads'
            upload_root.mkdir()
            pdf_path = upload_root / 'duplicate.pdf'
            pdf_path.write_bytes(b'%PDF-test')
            result = {
                'book_name': 'Toán 10',
                'subject': 'toan_10',
                'textbook_series': 'chan_troi_sang_tao',
                'uploaded_pdf_path': str(pdf_path),
                'total_chunks': 116,
                'qdrant': {
                    'collection_name': 'books',
                    'total_chunks': 116,
                    'uploaded_chunks': 0,
                    'existing_chunks_skipped': 116,
                },
            }

            with patch.object(book_api, 'DATA', data_root), patch.object(
                book_api, 'UPLOAD_ROOT', upload_root
            ):
                with self.assertRaises(HTTPException) as raised:
                    book_api.save_indexed_book(
                        'hs_002',
                        'new-doc-id',
                        'Toán 10',
                        '',
                        result,
                    )

                self.assertEqual(raised.exception.status_code, 409)
                self.assertFalse(pdf_path.exists())
                self.assertEqual(book_api.read_items(data_root / 'hs_002.json'), [])


if __name__ == '__main__':
    unittest.main()
