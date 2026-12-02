"""로컬에서 실제 LLM으로 온톨로지 답변을 확인하는 명령.

    cd backend && python -m app.ontology.rag.ask "쿠팡에서 키보드를 사도 되나요?"

OPENAI_API_KEY와 빌드된 ontology.db가 필요하다. 연결·판정이 안 되면 기존 RAG로 넘길 질문이라고 알려준다.
"""

from __future__ import annotations

import sys

from app.ontology.rag.service import create_answerer


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print('사용법: python -m app.ontology.rag.ask "질문"')
        return 2
    result = create_answerer().answer(" ".join(argv[1:]))
    if result is None:
        print("온톨로지로 판정하지 않는 질문입니다(기존 RAG로 넘길 대상).")
        return 0
    print(f"[{result.action} → {result.verdict}]")
    print(result.answer)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
