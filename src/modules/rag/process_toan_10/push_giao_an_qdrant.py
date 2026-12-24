"""Chunk giáo án Markdown và push Qdrant. Có thể gọi từ UI hoặc chạy riêng."""
from pathlib import Path
import uuid

ROOT_DIR = Path(__file__).resolve().parents[4]
LESSON_PLAN_DIR = ROOT_DIR / 'src/modules/documents/lesson_plans/chan_troi_sang_tao/ngu_van_10'


def build_all_chunks(folder=LESSON_PLAN_DIR, *, files=None, on_progress=None):
    from src.modules.rag.process_toan_10.chunk_markdown_giao_an import chunk_file
    paths = [Path(path) for path in files] if files is not None else sorted(Path(folder).glob('*.md'))
    if not paths:
        raise ValueError(f'Không tìm thấy file .md trong: {folder}')
    chunks = []
    for file_index, path in enumerate(paths, 1):
        result = chunk_file(path)
        chunks.extend(result['chunks'])
        print(f'{path.name}: {len(result["chunks"])} chunks')
        if on_progress:
            on_progress({'stage': 'chunking_prepared_markdown', 'message': f'{path.name}: {len(result["chunks"])} chunks',
                         'current': file_index, 'total': len(paths), 'total_chunks': len(chunks)})
    return chunks


def point_id(chunk):
    metadata = chunk['metadata']
    fields = ('document_id', 'document_type', 'subject', 'textbook_series', 'chunk_id')
    if any(not metadata.get(key) for key in fields):
        raise ValueError('Chunk thiếu metadata để tạo ID.')
    identity = '\x1f'.join(str(metadata[key]) for key in fields)
    if metadata.get('lesson_plan_id'):
        identity += '\x1f' + str(metadata['lesson_plan_id'])
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'eduagent:prepared_markdown:' + identity))


def ensure_chunk_id_index(client, collection_name, collection_info=None):
    """Create the keyword payload index required by exact chunk_id filters."""
    from qdrant_client import models

    info = collection_info or client.get_collection(collection_name)
    key = 'metadata.chunk_id'
    existing = (info.payload_schema or {}).get(key)
    if existing is not None and existing.data_type != models.PayloadSchemaType.KEYWORD:
        raise ValueError(f'Index {key} phải là keyword.')
    if existing is None:
        client.create_payload_index(
            collection_name,
            key,
            models.PayloadSchemaType.KEYWORD,
            wait=True,
        )


def retrieve_existing_chunk_ids(client, collection_name, chunk_ids, *, batch_size=256):
    """Find exact chunk_id payload matches in Qdrant without loading vectors."""
    from qdrant_client import models

    existing = set()
    unique_ids = list(dict.fromkeys(chunk_ids))
    for start in range(0, len(unique_ids), batch_size):
        requested = unique_ids[start:start + batch_size]
        query = models.Filter(must=[
            models.FieldCondition(
                key='metadata.chunk_id',
                match=models.MatchAny(any=requested),
            )
        ])
        offset = None
        while True:
            points, next_offset = client.scroll(
                collection_name=collection_name,
                scroll_filter=query,
                limit=256,
                offset=offset,
                with_payload=['metadata.chunk_id'],
                with_vectors=False,
            )
            for point in points:
                metadata = (point.payload or {}).get('metadata') or {}
                chunk_id = metadata.get('chunk_id')
                if chunk_id is not None:
                    existing.add(str(chunk_id))
            if next_offset is None:
                break
            offset = next_offset
    return existing


def push_chunks(chunks, *, collection_name, batch_size=16, client=None,
                embeddings=None, sparse_embedding=None, on_progress=None):
    """Push các chunk vào collection đã tạo; IDs ổn định trong collection đó."""
    if not chunks or batch_size < 1:
        raise ValueError('Cần có chunks và batch_size > 0.')
    ids = [point_id(chunk) for chunk in chunks]
    if len(set(ids)) != len(ids):
        raise ValueError('Trùng chunk ID; chưa upload.')
    chunk_ids = [str(chunk['metadata'].get('chunk_id') or '').strip() for chunk in chunks]
    if any(not chunk_id for chunk_id in chunk_ids):
        raise ValueError('Chunk thiếu metadata.chunk_id; chưa upload.')
    if len(set(chunk_ids)) != len(chunk_ids):
        raise ValueError('Trùng metadata.chunk_id; chưa upload.')
    from langchain_core.documents import Document
    from langchain_qdrant import QdrantVectorStore, RetrievalMode, FastEmbedSparse
    from qdrant_client import QdrantClient
    owned = client is None
    if owned:
        from src.configs import env_config
        client = QdrantClient(url=env_config.qdrant_url, api_key=env_config.qdrant_api_key, check_compatibility=False)
    try:
        info = client.get_collection(collection_name)
        vectors = info.config.params.vectors
        if not isinstance(vectors, dict) or 'dense' not in vectors or 'sparse' not in (info.config.params.sparse_vectors or {}):
            raise ValueError("Collection phải có named vectors 'dense' và 'sparse'.")
        ensure_chunk_id_index(client, collection_name, info)
        if on_progress:
            on_progress({'stage': 'preparing_index', 'message': 'Kiểm tra chunk đã có trong Qdrant.'})
        existing_chunk_ids = retrieve_existing_chunk_ids(client, collection_name, chunk_ids)
        pending = [
            (chunk, point_id_value)
            for chunk, point_id_value, chunk_id in zip(chunks, ids, chunk_ids)
            if chunk_id not in existing_chunk_ids
        ]
        skipped = len(chunks) - len(pending)
        print(
            f"Qdrant chunk check | collection={collection_name} "
            f"total={len(chunks)} existing={skipped} to_upload={len(pending)}"
        )
        if not pending:
            if on_progress:
                on_progress({'stage': 'uploading_prepared_markdown',
                             'message': f'Bỏ qua toàn bộ {skipped} chunks đã tồn tại.',
                             'current': 0, 'total': 0})
            return {
                'collection_name': collection_name,
                'uploaded_chunks': 0,
                'existing_chunks_skipped': skipped,
                'total_chunks': len(chunks),
                'point_ids': [],
                'source_mode': 'prepared_markdown',
            }
        if embeddings is None:
            from src.clients.embedding import embeddings_qa
            embeddings = embeddings_qa
        store = QdrantVectorStore(client=client, collection_name=collection_name,
            embedding=embeddings, vector_name='dense', sparse_vector_name='sparse',
            retrieval_mode=RetrievalMode.HYBRID, distance=vectors['dense'].distance,
            sparse_embedding=sparse_embedding if sparse_embedding is not None else FastEmbedSparse(model_name='Qdrant/bm25'))
        if on_progress:
            on_progress({'stage': 'uploading_prepared_markdown', 'message': f'Bắt đầu xử lý {len(pending)} chunks mới.',
                         'current': 0, 'total': len(pending)})
        pending_ids = [point_id_value for _, point_id_value in pending]
        write_batch_size = 1 if on_progress else batch_size
        for start in range(0, len(pending), write_batch_size):
            batch = pending[start:start + write_batch_size]
            store.add_documents(
                [Document(page_content=chunk['content'], metadata=chunk['metadata']) for chunk, _ in batch],
                ids=pending_ids[start:start + write_batch_size],
                batch_size=batch_size,
            )
            if on_progress:
                done = start + len(batch)
                on_progress({'stage': 'uploading_prepared_markdown',
                             'message': f'Đã embedding và ghi {done}/{len(pending)} chunks mới.',
                             'current': done, 'total': len(pending)})
        return {
            'collection_name': collection_name,
            'uploaded_chunks': len(pending),
            'existing_chunks_skipped': skipped,
            'total_chunks': len(chunks),
            'point_ids': pending_ids,
            'source_mode': 'prepared_markdown',
        }
    finally:
        if owned:
            client.close()


def main():
    from src.configs import env_config
    if not env_config.collect_name.strip():
        raise ValueError('Chưa cấu hình COLLECT_NAME trong src/.env')
    result = push_chunks(build_all_chunks(), collection_name=env_config.collect_name)
    print(
        f"Hoàn tất: {result['uploaded_chunks']} chunks mới, "
        f"{result['existing_chunks_skipped']} chunks đã có được bỏ qua."
    )


if __name__ == '__main__':
    main()



#  python -m src.modules.rag.process_toan_10.push_giao_an_qdrant
