import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.modules.rag.auto_indexing.pipeline import run_auto_indexing


class DocumentIdFlowTests(unittest.TestCase):
    def test_upload_document_id_is_written_to_each_prepared_chunk(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_root = root / 'source'
            output_root = root / 'output'
            source_root.mkdir()
            source_file = source_root / 'lesson.md'
            source_file.write_text('prepared source', encoding='utf-8')
            chunk = {
                'content': 'chunk text',
                'metadata': {
                    'document_id': 'source-document',
                    'document_type': 'book',
                    'subject': 'Toán',
                    'textbook_series': 'ctst',
                    'chunk_id': 'chunk-1',
                },
            }

            with patch(
                'src.modules.rag.auto_indexing.pipeline.select_sources',
                return_value=('Toán', 'chan_troi_sang_tao', [source_file]),
            ), patch(
                'src.modules.rag.process_toan_10.push_giao_an_qdrant.build_all_chunks',
                return_value=[chunk],
            ):
                report = run_auto_indexing(
                    None,
                    book_name='Toán 10',
                    source_root=source_root,
                    output_root=output_root,
                    upload=False,
                    source_subject='Toán',
                    source_series='chan_troi_sang_tao',
                    document_id='library-document-123',
                )

            saved_chunks = json.loads(
                Path(report['prepared_chunks_path']).read_text(encoding='utf-8')
            )
            self.assertEqual(saved_chunks[0]['metadata']['document_id'], 'library-document-123')
            self.assertEqual(report['document_id'], 'library-document-123')


if __name__ == '__main__':
    unittest.main()
