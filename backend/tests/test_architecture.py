"""app/ 하위 폴더의 의존 방향 검사. 함수 안에서 늦게 하는 import도 포함한다."""

import ast

import pytest

from app.core.config import BACKEND_DIR

APP_DIR = BACKEND_DIR / "app"

# 폴더 → import하면 안 되는 app 하위 폴더
FORBIDDEN = {
    "core": {"api", "chat", "graph", "indexing", "ontology", "rag", "rules"},
    "rag": {"chat", "graph", "ontology"},
    "graph": {"chat", "ontology"},
    "ontology": {"chat", "graph", "rag"},
}


def imported_packages(package: str) -> set[str]:
    found: set[str] = set()
    for path in (APP_DIR / package).rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.level:
                # 상대 import는 대상 폴더를 이름으로 확인할 수 없어 쓰지 않는다.
                raise AssertionError(f"상대 import 금지: {path}:{node.lineno}")
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module == "app":
                names = [f"app.{alias.name}" for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            found |= {name.split(".")[1] for name in names if name.startswith("app.")}
    return found


@pytest.mark.parametrize("package", sorted(FORBIDDEN))
def test_package_does_not_import_upper_layers(package: str) -> None:
    assert (APP_DIR / package).is_dir()
    assert imported_packages(package) & FORBIDDEN[package] == set()
