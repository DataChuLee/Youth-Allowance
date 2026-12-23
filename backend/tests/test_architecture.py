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

# api를 제외한 폴더는 응답 스키마만 api에서 가져올 수 있다.
API_SCHEMAS = "app.api.schemas"
NON_API_PACKAGES = sorted(
    path.name for path in APP_DIR.iterdir() if path.is_dir() and path.name not in {"api", "__pycache__"}
)


def is_within(name: str, module: str) -> bool:
    return name == module or name.startswith(f"{module}.")


def imported_names(package: str) -> set[str]:
    """폴더가 import하는 app 하위 이름(예: app.api.schemas.Source)."""
    found: set[str] = set()
    for path in (APP_DIR / package).rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.level:
                # 상대 import는 대상 폴더를 이름으로 확인할 수 없어 쓰지 않는다.
                raise AssertionError(f"상대 import 금지: {path}:{node.lineno}")
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [f"{node.module}.{alias.name}" for alias in node.names]
            else:
                continue
            found |= {name for name in names if name.startswith("app.")}
    return found


@pytest.mark.parametrize("package", sorted(FORBIDDEN))
def test_package_does_not_import_upper_layers(package: str) -> None:
    assert (APP_DIR / package).is_dir()
    imported = {name.split(".")[1] for name in imported_names(package)}
    assert imported & FORBIDDEN[package] == set()


@pytest.mark.parametrize("package", NON_API_PACKAGES)
def test_package_imports_only_schemas_from_api(package: str) -> None:
    api_names = {name for name in imported_names(package) if is_within(name, "app.api")}
    assert {name for name in api_names if not is_within(name, API_SCHEMAS)} == set()
