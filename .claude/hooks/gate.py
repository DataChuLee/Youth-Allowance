"""검증 게이트 훅. 재시도 횟수를 모델의 말이 아니라 파일(.claude/state/gate.json)로 센다.

모드 (settings.json에서 첫 인자로 지정):
  stop        Stop: 바뀐 frontend 코드가 있으면 vitest·tsc, 바뀐 .py가 있으면 (하네스 .py면 하네스 pytest 먼저) backend pytest·TODO 검사. 실패 시 2회까지 되돌려 보내고 3번째에 멈춤
  reset       UserPromptExpansion(/gate-reset): 사람이 직접 입력했을 때만 재시도 횟수 초기화
  review-done PostToolUse(SubagentHandback)·SubagentStop(reviewer): reviewer 보고서가 "승인"이면 그 시점의 변경 해시 기록 → guard가 커밋 전에 대조
"""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath

MAX_RETRIES = 2
# Youth Allowance: backend 의존성은 프로젝트 venv에만 있다 (전역 python은 버전이 달라 import 실패)
VENV_PYTHONS = ("venv/Scripts/python.exe", "venv/bin/python")
TEST_DIR = "backend/tests"
HARNESS_DIRS = (".claude/hooks/", ".github/scripts/")
# 개발 도구(qa_evidence). 자체 pyproject의 pytest 설정을 쓰므로 하네스 테스트와 따로 실행한다
TOOLS_DIR = "tools/"
FRONTEND_DIR = "frontend/"
# 리뷰 대상: backend(Python)와 frontend(Next.js) 코드, 의존성·무시 설정
CODE_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
CONFIG_NAMES = {
    "pyproject.toml",
    "requirements.txt",
    "package.json",
    "package-lock.json",
    ".gitignore",
}
# 모든 검사를 합친 제한. Stop 훅 timeout(600초)보다 짧아야 훅이 강제 종료되기 전에 실패로 셀 수 있다
# (backend 테스트는 langchain import 탓에 캐시가 식으면 4분 가까이 걸린다)
DEADLINE_SECONDS = 540


def _frontend_code(name: str) -> bool:
    return name.startswith(FRONTEND_DIR) and (
        name.endswith(CODE_SUFFIXES)
        or name in (FRONTEND_DIR + "package.json", FRONTEND_DIR + "package-lock.json")
    )


def _reviewable(name: str) -> bool:
    """리뷰 대상: 코드, 게이트 자체를 끌 수 있는 하네스 설정, 권한을 쥔 CI 워크플로 (상태 파일 제외)."""
    if name.startswith(".claude/state/"):
        return False
    # 데이터(benchmarks의 csv 등)가 끼지 않게 폴더가 아니라 확장자·파일명으로 고른다
    return (
        name.endswith(CODE_SUFFIXES)
        or PurePosixPath(name).name in CONFIG_NAMES
        or name.startswith((".claude/", ".github/workflows/"))
    )


def _state_dir(root: Path) -> Path:
    path = root / ".claude" / "state"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _git_lines(root: Path, *args: str) -> list[str] | None:
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    return result.stdout.splitlines() if result.returncode == 0 else None


def changed_files(root: Path) -> list[str]:
    """마지막 커밋 대비 바뀐 파일 + 새 파일 (스테이징 여부 무관, git 경로 표기)."""
    tracked = _git_lines(root, "diff", "HEAD", "--name-only")
    if tracked is None:  # 커밋이 아직 없는 저장소
        tracked = _git_lines(root, "ls-files") or []
    untracked = _git_lines(root, "ls-files", "--others", "--exclude-standard") or []
    return sorted(set(tracked + untracked))


def _file_bytes(root: Path, name: str) -> bytes:
    path = root / name
    return path.read_bytes() if path.exists() else b"<deleted>"


def change_hash(root: Path) -> str:
    """바뀐 리뷰 대상 파일의 경로와 내용으로 만든 해시. 같은 코드면 같은 값."""
    digest = hashlib.sha256()
    for name in (f for f in changed_files(root) if _reviewable(f)):
        content = _file_bytes(root, name)
        digest.update(f"{name}\0{len(content)}\0".encode() + content)
    return digest.hexdigest()


def file_hashes(root: Path) -> dict[str, str]:
    """리뷰 대상 파일별 내용 해시. 커밋을 파일 단위로 나눠도(AGENTS.md) 남은 파일을 대조할 수 있게."""
    return {
        name: hashlib.sha256(_file_bytes(root, name)).hexdigest()
        for name in changed_files(root)
        if _reviewable(name)
    }


def _tail(text: str, lines: int = 40) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


def _feature_dir(root: Path, name: str) -> str | None:
    """가장 가까운 상위 폴더 중 TODO.md가 있는 기능 폴더 (예: backend/app/rag). 루트는 제외."""
    for parent in PurePosixPath(name).parents:
        if parent == PurePosixPath("."):
            return None
        if (root / parent / "TODO.md").is_file():
            return parent.as_posix()
    return None


def _todo_failures(root: Path, files: list[str]) -> list[tuple[str, str]]:
    # TODO.md를 둔 기능 폴더(AGENTS.md: 새 기능 모듈마다 생성)만 검사한다. 없는 폴더에 새로 만들라고 막지 않는다
    features = {
        feat
        for f in files
        if f.endswith(".py") and (feat := _feature_dir(root, f)) is not None
    }
    return [
        ("todo", f"{feat}/ 코드가 바뀌었는데 {feat}/TODO.md 가 갱신되지 않았습니다")
        for feat in sorted(features)
        if f"{feat}/TODO.md" not in files
    ]


def python_for(root: Path) -> str:
    """프로젝트 venv python, 없으면 훅을 띄운 python."""
    venv = next((root / p for p in VENV_PYTHONS if (root / p).is_file()), None)
    return str(venv) if venv else sys.executable


def run_checks(root: Path, files: list[str]) -> list[tuple[str, str]]:
    """실패한 검사의 (이름, 출력 끝부분) 목록. 도구 실행 자체가 안 되면 실패로 본다."""
    # ruff·mypy는 아직 backend에 도입하지 않았다 (도입하면 여기에 추가)
    pytest_cmd = [python_for(root), "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"]
    checks = []
    # guard·gate가 깨지면 모든 도구가 막힌다 → 하네스 코드를 바꿨으면 하네스 테스트를 먼저
    if any(f.endswith(".py") and f.startswith(HARNESS_DIRS) for f in files):
        checks.append(("harness pytest", [*pytest_cmd, *HARNESS_DIRS]))
    # pytest 설정(tools/pyproject.toml)만 바뀌어도 테스트 수집이 달라지므로 함께 검사
    if any(
        (f.endswith(".py") and f.startswith(TOOLS_DIR)) or f == TOOLS_DIR + "pyproject.toml"
        for f in files
    ):
        checks.append(("tools pytest", [*pytest_cmd, TOOLS_DIR + "tests"]))
    frontend = any(_frontend_code(f) for f in files)
    # 프론트만 바뀌었으면 4분짜리 backend pytest는 건너뛴다
    if any(f.endswith(".py") for f in files) or not frontend:
        checks.append(("pytest", [*pytest_cmd, TEST_DIR]))
    if frontend:
        # Windows의 npm·npx는 .cmd라 which로 찾는다. 없으면 아래 OSError → 실행 실패로 셈
        # npx --no: node_modules가 없을 때 레지스트리의 다른 'tsc' 패키지를 받지 않고 바로 실패. -- 가 없으면 npm이 --noEmit을 자기 설정으로 가져간다
        npm, npx = shutil.which("npm") or "npm", shutil.which("npx") or "npx"
        checks.append(("frontend vitest", [npm, "run", "test"], root / "frontend"))
        checks.append(("frontend tsc", [npx, "--no", "--", "tsc", "--noEmit"], root / "frontend"))

    failures = []
    deadline = time.monotonic() + DEADLINE_SECONDS
    for name, cmd, *cwd in checks:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            failures.append(
                (name, "시간 초과: 앞선 검사가 제한 시간을 다 써서 실행하지 못함")
            )
            continue
        try:
            result = subprocess.run(
                cmd,
                cwd=cwd[0] if cwd else root,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=remaining,
            )
        except subprocess.TimeoutExpired:
            failures.append(
                (
                    name,
                    f"시간 초과: {DEADLINE_SECONDS}초 안에 끝나지 않음 (멈춘 테스트?)",
                )
            )
            continue
        except OSError as e:
            failures.append((name, f"실행 실패: {e}"))
            continue
        no_tests = name == "pytest" and result.returncode == 5
        if result.returncode != 0 and not no_tests:
            failures.append((name, _tail(result.stdout + result.stderr)))
    return failures + _todo_failures(root, files)


def load_state(root: Path) -> dict:
    path = _state_dir(root) / "gate.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _save_state(root: Path, state: dict) -> None:
    (_state_dir(root) / "gate.json").write_text(
        json.dumps(state, indent=2), encoding="utf-8"
    )


def _log(root: Path, **entry: object) -> None:
    entry["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    with open(_state_dir(root) / "gate-log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def stop(payload: dict, root: Path) -> dict | None:
    """Stop 훅 응답(JSON). None이면 그대로 멈춰도 됨."""
    session = str(payload.get("session_id", "unknown"))
    files = changed_files(root)
    if not any(f.endswith(".py") or _frontend_code(f) for f in files):
        return None
    state = load_state(root)
    entry = state.setdefault(session, {"attempts": 0, "passed_hash": None})
    current = change_hash(root)
    if entry["passed_hash"] == current:
        return None

    failures = run_checks(root, files)
    names = [name for name, _ in failures]
    if not failures:
        entry.update(attempts=0, passed_hash=current)
        _save_state(root, state)
        _log(root, session=session, result="pass")
        return None

    entry["attempts"] += 1
    _save_state(root, state)
    attempts = entry["attempts"]
    if attempts <= MAX_RETRIES:
        _log(root, session=session, result="block", attempts=attempts, failures=names)
        detail = "\n\n".join(f"## {name}\n{out}" for name, out in failures)
        reason = f"[gate] 검증 실패 — 재시도 {attempts}/{MAX_RETRIES}. 고친 뒤 다시 끝내세요.\n\n{detail}"
        return {"decision": "block", "reason": reason}

    _log(root, session=session, result="escalate", attempts=attempts, failures=names)
    return {
        "continue": False,
        "stopReason": (
            f"[gate] 재시도 {MAX_RETRIES}회를 넘겨 멈춥니다 — 사람 확인 필요 (실패: {', '.join(names)}). "
            "확인 후 /gate-reset 으로 재시도 횟수를 초기화하세요."
        ),
    }


def reset(payload: dict, root: Path) -> None:
    state = load_state(root)
    state.setdefault(str(payload.get("session_id", "unknown")), {"passed_hash": None})[
        "attempts"
    ] = 0
    _save_state(root, state)
    _log(root, session=payload.get("session_id"), result="reset")


def _verdicts(report: str) -> list[str]:
    """'승인 가능 여부:'로 시작하는 판정 줄의 콜론 뒤 부분들."""
    return [
        line.split(":", 1)[1]
        for line in report.splitlines()
        if line.strip().lstrip("#*- ").startswith("승인 가능 여부") and ":" in line
    ]


def _approved(report: str) -> bool:
    """reviewer 출력의 마지막 '승인 가능 여부:' 줄이 '✅ 승인'으로 시작하고 ❌가 없을 때만 승인."""
    verdicts = _verdicts(report)
    if not verdicts:
        return False
    # 정확한 승인 형식만 인정 ("승인 불가"·"미승인"도 '승인' 글자를 포함하므로 포함 여부로 보면 안 됨)
    last = verdicts[-1].strip(" *")
    return last.startswith("✅ 승인") and "❌" not in last


def review_done(payload: dict, root: Path) -> None:
    """reviewer의 보고서로 리뷰 기록. 보고서는 auto 모드면 SubagentHandback의 tool_input.message,
    그 외(CI의 -p)면 SubagentStop의 last_assistant_message로 온다. Handback 뒤의 SubagentStop은
    맺음말뿐일 수 있다(공식 문서) → 빈 보고서와 판정 줄 없는 SubagentStop은 무시."""
    if payload.get("agent_type") != "reviewer":
        return
    summary = str(
        (payload.get("tool_input") or {}).get("message")
        or payload.get("last_assistant_message")
        or ""
    )
    if not summary.strip():
        return
    # auto 모드에서는 Handback 뒤 SubagentStop이 맺음말만 들고 온다 → 판정 줄이 없으면 앞 기록 유지
    # (CI처럼 Handback이 없으면 SubagentStop의 마지막 텍스트가 보고서 자체다)
    if payload.get("hook_event_name") == "SubagentStop" and not _verdicts(summary):
        return
    rejected = not _approved(summary)
    record = {
        "files": None if rejected else file_hashes(root),
        "rejected": rejected,
        "agent_type": payload.get("agent_type"),
        "summary": summary[:4000],
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    (_state_dir(root) / "review.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    # review.json은 마지막 리뷰만 남으므로, 라운드별 지적은 로그에 쌓아 PR 본문(agent-ship)에 쓴다
    _log(
        root,
        result="review-rejected" if rejected else "review-approved",
        summary=record["summary"],
    )


def review_matches(root: Path) -> bool:
    """남은 리뷰 대상 파일이 모두 마지막 승인 리뷰 때와 같은 내용이면 True.

    리뷰한 파일 중 일부를 먼저 커밋해도 나머지는 그대로 커밋할 수 있다.
    리뷰 뒤 새로 생기거나 바뀐 파일이 하나라도 있으면 False.
    """
    current = file_hashes(root)
    if not current:
        return True
    try:
        record = json.loads(
            (root / ".claude" / "state" / "review.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return False
    reviewed = record.get("files")
    if not isinstance(reviewed, dict):
        return False
    return all(reviewed.get(name) == digest for name, digest in current.items())


def main() -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    payload = json.loads(sys.stdin.read() or "{}")
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or ".")

    if mode == "stop":
        output = stop(payload, root)
        if output:
            print(json.dumps(output, ensure_ascii=False))
    elif mode == "reset" and payload.get("command_name") == "gate-reset":
        reset(payload, root)
    elif mode == "review-done":
        review_done(payload, root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
