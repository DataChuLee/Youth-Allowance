"""프롬프트의 이름·버전과 문구를 짝지어 고정한다."""

import hashlib

from app.core.llm import Prompt
from app.ontology.rag import prompts as ontology_prompts
from app.rag import prompts as rag_prompts

# 문구를 바꾸면 버전을 올리고 새 줄을 더한다. 기존 줄은 이전 버전의 기록이라 고치지 않는다.
# v1 값은 프롬프트를 옮기기 전(2026-12-24, 02f3ce8) 문구로 계산했다.
KNOWN = {
    ("answer", "v1"): "43290ef7f170c600513b70eb21fce8798f815cb798f60b768fa871740a830a57",
    ("query_planner", "v1"): "b9186703b7f41324417e1649556ace453d871fd9a7e5dbcb6795f8712cd447e3",
    ("evidence_grader", "v1"): "4597f94be5e58e0320740d8779015c657720584046b0e41d3710e8fe45762661",
    ("intent_classifier", "v1"): "bf4730e3de697e7afe8806adf559774ce6ff86fe701a30543151944b8fa89140",
    ("blocker_check", "v1"): "66844f20d0103da073f5883f51639b645c827b52095179cdae01b80168675f29",
    ("policy_context", "v1"): "36a517d22a03238df0732453b0425f0154241b1c7b5ecd086f7a4048788e82f6",
    ("ontology_link", "v1"): "e3725b469ab58c7f383ddf99d37e421f66769e096691aef5e1fb0b1a76ac8964",
    ("ontology_explain", "v1"): "5bcc1f15154462dffd7e9da214e6fb23db7fee250f809ca5baa95ceae06e9e0c",
}
PROMPTS = [
    value for module in (rag_prompts, ontology_prompts) for value in vars(module).values() if isinstance(value, Prompt)
]


def text_hash(prompt: Prompt) -> str:
    return hashlib.sha256("\0".join((prompt.system, prompt.user, *prompt.extras)).encode()).hexdigest()


def test_every_prompt_has_unique_name_and_version() -> None:
    assert len(PROMPTS) == 8
    assert all(prompt.name and prompt.version for prompt in PROMPTS)
    assert len({prompt.name for prompt in PROMPTS}) == len(PROMPTS)


def test_prompt_text_matches_its_version() -> None:
    changed = [p.name for p in PROMPTS if KNOWN.get((p.name, p.version)) != text_hash(p)]
    assert changed == [], "문구를 바꿨으면 version을 올리고 KNOWN에 새 줄을 더하세요"
