"""로컬에서 실제 LLM으로 온톨로지 답변을 확인하는 명령.

    cd backend && python -m app.ontology.rag.ask "쿠팡에서 키보드를 사도 되나요?"

OPENAI_API_KEY와 빌드된 ontology.db가 필요하다. 답의 종류(판정·조회·안내·RAG에 맡김)를 함께 보여준다.
"""

from __future__ import annotations

import sys

from app.core.config import get_settings
from app.core.tracing import configure_tracing
from app.ontology.rag.service import create_answerer


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print('사용법: python -m app.ontology.rag.ask "질문"')
        return 2
    configure_tracing(get_settings())
    result = create_answerer().answer(" ".join(argv[1:]))
    if result.kind == "defer_to_rag":
        print("[정보 질문 → 온톨로지 조회로 못 찾음] 챗봇에서는 기존 RAG(정보 모드)가 답합니다.")
        return 0
    print(f"[{result.kind}: {result.action} → {result.verdict}]")
    print(result.answer)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
