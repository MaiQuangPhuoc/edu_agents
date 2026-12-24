import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.modules.rag.process_toan_10.push_giao_an_qdrant import (
    push_chunks,
    retrieve_existing_chunk_ids,
)


class ScrollClient:
    def __init__(self):
        self.calls = []

    def scroll(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs['offset'] is None:
            return [SimpleNamespace(payload={'metadata': {'chunk_id': 'chunk-a'}})], 'next'
        return [SimpleNamespace(payload={'metadata': {'chunk_id': 'chunk-b'}})], None


class CollectionClient:
    def __init__(self):
        self.payload_indexes = []

    def get_collection(self, collection_name):
        vectors = {
            'dense': SimpleNamespace(distance='cosine'),
        }
        return SimpleNamespace(
            config=SimpleNamespace(
                params=SimpleNamespace(vectors=vectors, sparse_vectors={'sparse': object()})
            ),
            payload_schema={},
        )

    def create_payload_index(self, collection_name, key, schema, wait):
        self.payload_indexes.append((collection_name, key, schema, wait))


class QdrantChunkDedupTests(unittest.TestCase):
    def test_retrieves_exact_chunk_ids_across_scroll_pages(self):
        client = ScrollClient()

        found = retrieve_existing_chunk_ids(
            client, 'collection', ['chunk-a', 'missing', 'chunk-b']
        )

        self.assertEqual(found, {'chunk-a', 'chunk-b'})
        self.assertEqual(len(client.calls), 2)
        condition = client.calls[0]['scroll_filter'].must[0]
        self.assertEqual(condition.key, 'metadata.chunk_id')
        self.assertEqual(condition.match.any, ['chunk-a', 'missing', 'chunk-b'])
        self.assertFalse(client.calls[0]['with_vectors'])

    def test_pushes_only_chunks_not_already_in_qdrant(self):
        chunks = [
            {
                'content': 'already stored',
                'metadata': {
                    'document_id': 'doc-1',
                    'document_type': 'book',
                    'subject': 'Toán',
                    'textbook_series': 'ctst',
                    'chunk_id': 'chunk-existing',
                },
            },
            {
                'content': 'new content',
                'metadata': {
                    'document_id': 'doc-1',
                    'document_type': 'book',
                    'subject': 'Toán',
                    'textbook_series': 'ctst',
                    'chunk_id': 'chunk-new',
                },
            },
            {
                'content': 'more new content',
                'metadata': {
                    'document_id': 'doc-1',
                    'document_type': 'book',
                    'subject': 'Toán',
                    'textbook_series': 'ctst',
                    'chunk_id': 'chunk-new-2',
                },
            },
        ]
        client = CollectionClient()
        uploaded = []
        progress = []

        class FakeStore:
            def __init__(self, **kwargs):
                pass

            def add_documents(self, documents, ids, batch_size):
                uploaded.extend(zip(documents, ids))

        with patch(
            'src.modules.rag.process_toan_10.push_giao_an_qdrant.retrieve_existing_chunk_ids',
            return_value={'chunk-existing'},
        ), patch('langchain_qdrant.QdrantVectorStore', FakeStore):
            result = push_chunks(
                chunks,
                collection_name='collection',
                client=client,
                embeddings=object(),
                sparse_embedding=object(),
                on_progress=progress.append,
            )

        self.assertEqual(result['total_chunks'], 3)
        self.assertEqual(result['uploaded_chunks'], 2)
        self.assertEqual(result['existing_chunks_skipped'], 1)
        self.assertEqual(len(uploaded), 2)
        self.assertEqual(uploaded[0][0].page_content, 'new content')
        upload_progress = [
            event for event in progress
            if event['stage'] == 'uploading_prepared_markdown'
        ]
        self.assertEqual([event['current'] for event in upload_progress], [0, 1, 2])
        self.assertIn('1/2', upload_progress[1]['message'])
        self.assertIn('2/2', upload_progress[2]['message'])
        self.assertEqual(client.payload_indexes[0][1], 'metadata.chunk_id')
        self.assertTrue(client.payload_indexes[0][3])


if __name__ == '__main__':
    unittest.main()
