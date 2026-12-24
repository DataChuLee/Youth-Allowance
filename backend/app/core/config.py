from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent
DEFAULT_OCR_JSONL_PATH = PROJECT_ROOT / "Data" / "upstage_youth_allowance_parse.jsonl"
DEFAULT_FAISS_INDEX_DIR = BACKEND_DIR / "faiss_rag_final"
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"
DEFAULT_ONTOLOGY_DB_PATH = BACKEND_DIR / "ontology.db"
DEFAULT_ONTOLOGY_AUDIT_DB_PATH = BACKEND_DIR / "audit.db"
DEFAULT_OPENAI_CHAT_MODEL = "gpt-4o-mini"
DEFAULT_OPENAI_EMBEDDING_MODEL = "text-embedding-3-large"
DEFAULT_OPENAI_BLOCKER_CHECK_MODEL = "gpt-4.1-mini-2025-04-14"
DEFAULT_OPENAI_RULE_MAPPER_MODEL = "gpt-4.1-mini-2025-04-14"
DEFAULT_CORS_ORIGINS = (
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:3001",
    "http://127.0.0.1:3001",
)


class Settings(BaseSettings):
    app_env: str = Field(default="development", alias="APP_ENV")
    openai_api_key: str = Field(alias="OPENAI_API_KEY")
    openai_chat_model: str = Field(
        default=DEFAULT_OPENAI_CHAT_MODEL, alias="OPENAI_CHAT_MODEL"
    )
    openai_embedding_model: str = Field(
        default=DEFAULT_OPENAI_EMBEDDING_MODEL, alias="OPENAI_EMBEDDING_MODEL"
    )
    # 최종 답변 모델만 바꾸는 비교 실험용. 비우면 openai_chat_model을 쓴다.
    openai_answer_model: str | None = Field(default=None, alias="OPENAI_ANSWER_MODEL")
    # 키워드 차단 확인은 gpt-4o-mini가 개발셋 42문항 중 6개를 틀려 더 강한 모델을 따로 쓴다.
    openai_blocker_check_model: str = Field(
        default=DEFAULT_OPENAI_BLOCKER_CHECK_MODEL, alias="OPENAI_BLOCKER_CHECK_MODEL"
    )
    # 규칙 연결기는 gpt-4o-mini가 개발셋에서 예외·업종을 잘못 붙여 허용 쪽으로 틀려 더 강한 모델을 쓴다.
    openai_rule_mapper_model: str = Field(
        default=DEFAULT_OPENAI_RULE_MAPPER_MODEL, alias="OPENAI_RULE_MAPPER_MODEL"
    )
    # false면 확인 없이 키워드만으로 차단한다(기준선 재현·비교 실험용).
    blocker_check_enabled: bool = Field(default=True, alias="BLOCKER_CHECK_ENABLED")
    # 질문 처리 중 OpenAI 호출 하나의 제한 시간(초)과 재시도 횟수. 여러 호출이 이어지면 전체 시간은 더 길다.
    llm_timeout_seconds: float = Field(default=30, gt=0, allow_inf_nan=False, alias="LLM_TIMEOUT_SECONDS")
    llm_max_retries: int = Field(default=1, ge=0, alias="LLM_MAX_RETRIES")
    # true면 판정 질문을 규칙 계층(app/rules)이 먼저 처리한다. 측정 전까지 기본값은 기존 RAG 경로다.
    rules_enabled: bool = Field(default=False, alias="RULES_ENABLED")
    ocr_jsonl_path: Path = Field(default=DEFAULT_OCR_JSONL_PATH, alias="OCR_JSONL_PATH")
    faiss_index_dir: Path = Field(default=DEFAULT_FAISS_INDEX_DIR, alias="FAISS_INDEX_DIR")
    # 온톨로지 DB는 YAML에서 다시 만드는 파생물이고, 감사 DB는 재빌드해도 남도록 별도 파일이다.
    ontology_db_path: Path = Field(default=DEFAULT_ONTOLOGY_DB_PATH, alias="ONTOLOGY_DB_PATH")
    ontology_audit_db_path: Path = Field(default=DEFAULT_ONTOLOGY_AUDIT_DB_PATH, alias="ONTOLOGY_AUDIT_DB_PATH")
    langsmith_tracing: bool = Field(default=False, alias="LANGSMITH_TRACING")
    langsmith_api_key: str | None = Field(default=None, alias="LANGSMITH_API_KEY")
    langsmith_project: str | None = Field(default=None, alias="LANGSMITH_PROJECT")
    retrieval_top_k: int = Field(default=5, alias="RETRIEVAL_TOP_K")
    retrieval_candidate_k: int = Field(default=20, alias="RETRIEVAL_CANDIDATE_K")
    retrieval_rrf_k: int = Field(default=60, alias="RETRIEVAL_RRF_K")
    min_similarity_score: float = Field(default=0.2, alias="MIN_SIMILARITY_SCORE")
    redis_url: str = Field(default="redis://localhost:6379", alias="REDIS_URL")
    redis_cache_ttl: int = Field(default=3600, alias="REDIS_CACHE_TTL")
    # 배포 시 프론트엔드 주소를 쉼표로 구분해 넣는다(예: https://a.example,https://b.example).
    cors_origins: str = Field(default=",".join(DEFAULT_CORS_ORIGINS), alias="CORS_ORIGINS")

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    model_config = SettingsConfigDict(
        env_file=DEFAULT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
