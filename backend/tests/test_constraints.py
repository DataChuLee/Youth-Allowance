import re
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _pinned_versions() -> dict[str, str]:
    lines = (BACKEND_DIR / "constraints.txt").read_text(encoding="utf-8").splitlines()
    pins = (re.match(r"([A-Za-z0-9._-]+)==([^\s;]+)", line) for line in lines)
    return {canonicalize_name(pin[1]): pin[2] for pin in pins if pin}


def test_constraints_pin_every_declared_dependency_within_its_range() -> None:
    # pyproject에 의존성을 추가하거나 최소 버전을 올리고 constraints.txt를 다시 만들지 않으면 여기서 드러난다
    pyproject = tomllib.loads((BACKEND_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    pins = _pinned_versions()
    problems = [
        dependency
        for dependency in pyproject["project"]["dependencies"]
        if (requirement := Requirement(dependency))
        and not (
            (pinned := pins.get(canonicalize_name(requirement.name)))
            and requirement.specifier.contains(pinned)
        )
    ]
    assert problems == []


def test_constraints_file_is_ascii() -> None:
    # 구버전 pip(24.x)은 이 파일을 시스템 인코딩으로 읽어, 한글이 있으면 한국어 Windows(cp949)에서 설치가 실패한다
    assert (BACKEND_DIR / "constraints.txt").read_bytes().isascii()
