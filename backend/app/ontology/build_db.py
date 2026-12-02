"""온톨로지 DB 빌드 CLI.

    cd backend && python -m app.ontology.build_db

schema.yaml과 instances/*.yaml을 검증해 ONTOLOGY_DB_PATH에 빌드한다.
위반이 있으면 기존 DB를 그대로 두고 종료 코드 1로 끝난다.
"""

from __future__ import annotations

import sys
from pathlib import Path

from app.core.config import Settings
from app.ontology.loader import build_ontology_db

ONTOLOGY_DIR = Path(__file__).resolve().parent
SCHEMA_PATH = ONTOLOGY_DIR / "schema.yaml"
INSTANCES_DIR = ONTOLOGY_DIR / "instances"


def _paths() -> tuple[Path, Path]:
    # OPENAI_API_KEY 없이도 빌드할 수 있게 DB 경로만 읽는다.
    fields = Settings.model_fields
    try:
        settings = Settings()
        return settings.ontology_db_path, settings.ontology_audit_db_path
    except Exception:  # 키가 없는 로컬 환경: 기본 경로를 쓴다
        return fields["ontology_db_path"].default, fields["ontology_audit_db_path"].default


def main() -> int:
    db_path, audit_path = _paths()
    result = build_ontology_db(SCHEMA_PATH, INSTANCES_DIR, db_path, audit_path)
    print(f"{'성공' if result.ok else '실패'}: errors {len(result.errors)}, warnings {len(result.warnings)}")
    for violation in result.errors + result.warnings:
        print(f"  [{violation.code}] {violation.ref}: {violation.message}")
    if result.ok:
        print(f"DB: {db_path}")
        for name, count in result.counts.items():
            print(f"  {name}: {count}")
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
