"""FAISS 인덱스 파일을 검증하고 연다. 신뢰 경계 안의 인덱스만 역직렬화한다.

RetrievalUnavailableError의 문구는 `retrieval.py`가 로그에 그대로 남기므로, 경로나 설정값을 넣지 않고 고정 문구만 쓴다.
"""

import hashlib
from pathlib import Path

from langchain_community.vectorstores import FAISS
from langchain_core.documents import Document

from app.core.config import BACKEND_DIR, PROJECT_ROOT
from app.core.errors import IndexMissingError, RetrievalUnavailableError

TRUSTED_FAISS_INDEX_ROOT = BACKEND_DIR.resolve()
FAISS_INDEX_FILENAMES = ("index.faiss", "index.pkl")


def _is_path_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def resolve_trusted_faiss_index_dir(index_dir: Path) -> Path:
    """배포자가 관리하는 backend 루트 내부의 고정 인덱스만 허용한다."""
    candidate = Path(index_dir)
    if not candidate.is_absolute():
        candidate = PROJECT_ROOT / candidate
    resolved_index_dir = candidate.resolve()
    trusted_root = TRUSTED_FAISS_INDEX_ROOT.resolve()
    if not _is_path_within(resolved_index_dir, trusted_root):
        raise RetrievalUnavailableError(
            "FAISS 인덱스 경로가 애플리케이션 관리 범위를 벗어났습니다."
        )
    return resolved_index_dir


def assert_faiss_index_exists(index_dir: Path) -> Path:
    resolved_index_dir = resolve_trusted_faiss_index_dir(index_dir)
    if not resolved_index_dir.exists():
        raise IndexMissingError("FAISS 인덱스가 없습니다. 먼저 FAISS indexing을 실행하세요.")
    if not resolved_index_dir.is_dir():
        raise RetrievalUnavailableError("FAISS 인덱스 경로가 디렉터리가 아닙니다.")

    for filename in FAISS_INDEX_FILENAMES:
        index_file = resolved_index_dir / filename
        if not index_file.exists():
            raise IndexMissingError("FAISS 인덱스가 없습니다. 먼저 FAISS indexing을 실행하세요.")
        # symlink가 신뢰 루트 밖 파일을 가리키는 경우도 역직렬화 전에 차단한다.
        if (
            index_file.is_symlink()
            or not index_file.is_file()
            or not _is_path_within(
                index_file.resolve(),
                TRUSTED_FAISS_INDEX_ROOT.resolve(),
            )
        ):
            raise RetrievalUnavailableError("FAISS 인덱스 파일이 신뢰 경계를 벗어났습니다.")
    return resolved_index_dir


def fingerprint_index(index_dir: Path) -> str:
    """인덱스 파일 내용의 식별값. 인덱스를 다시 만들면 달라진다."""
    digest = hashlib.sha256()
    for filename in FAISS_INDEX_FILENAMES:
        digest.update(hashlib.sha256((index_dir / filename).read_bytes()).digest())
    return digest.hexdigest()


def load_trusted_faiss_store(index_dir: Path, embeddings):
    """검증된 로컬 인덱스에 한해서만 LangChain의 pickle 기반 포맷을 연다."""
    trusted_index_dir = assert_faiss_index_exists(index_dir)
    return FAISS.load_local(
        str(trusted_index_dir),
        embeddings,
        # 현행 포맷은 docstore와 ID 매핑을 index.pkl로 저장한다.
        # 신뢰 경계를 통과한 애플리케이션 생성 인덱스에만 pickle 로드를 허용한다.
        allow_dangerous_deserialization=True,
    )


def load_documents_from_faiss_store(vector_store) -> list[Document]:
    docstore_items = getattr(vector_store.docstore, "_dict", {})
    documents = [
        document
        for document in docstore_items.values()
        if isinstance(document, Document) and document.page_content
    ]
    if not documents:
        raise IndexMissingError("FAISS 인덱스에 BM25 retriever를 만들 문서가 없습니다.")
    return documents
