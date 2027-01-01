from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    APP_NAME: str = "Learnova AI — Learn Smarter. Shine Brighter."
    DATABASE_URL: str = f"sqlite:///{(BACKEND_ROOT / 'data' / 'smart_learning.db').as_posix()}"
    UPLOAD_DIR: str = str(BACKEND_ROOT / "uploads")
    CORS_ORIGINS: str = (
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:5174,http://127.0.0.1:5174"
    )

    # AI Evaluation, RAG & Vision Handwriting Recognition
    AI_PROVIDER: str = "openai"  # "openai" or "gemini"
    AI_API_KEY: str = ""
    OPENAI_API_KEY: str = ""
    AI_MODEL: str = "gpt-4o-mini"
    AI_BASE_URL: str = "https://api.openai.com/v1"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-3-flash-preview"

    # Optional Secondary AI Provider Fallback (OpenAI-compatible: openai, groq, openrouter, ollama)
    # Only activated when valid credentials (or local Ollama base URL) are configured in .env
    SECONDARY_AI_PROVIDER: str = ""
    SECONDARY_AI_API_KEY: str = ""
    SECONDARY_AI_BASE_URL: str = ""
    SECONDARY_AI_MODEL: str = ""

    # Multi-Agent Orchestration & Optional Web Search (Clean-Room PrepFlow-inspired)
    TAVILY_API_KEY: str = ""
    WEB_SEARCH_PROVIDER: str = "none"  # "none" | "tavily"
    AI_MAX_ROUNDS: int = 4
    AI_MAX_DELEGATIONS: int = 5
    AI_OVERALL_TIMEOUT_S: float = 90.0

    # Security & File Limits
    ADMIN_API_KEY: str = ""
    SECRET_KEY: str = "smartlearn-local-dev-secret-change-in-prod"
    ADMIN_USERNAME: str = "admin"
    ADMIN_DEFAULT_PASSWORD: str = "Admin@123"
    AUTO_FETCH_INTERVAL_SECONDS: int = 21600  # 6 hours
    AUTO_FETCH_ON_STARTUP: bool = False
    RESOURCE_FRESHNESS_SECONDS: int = 86400  # 24 hours
    EXTERNAL_REQUEST_TIMEOUT: float = 30.0
    EXTERNAL_DOWNLOAD_TIMEOUT: float = 180.0
    EXTERNAL_MAX_CONCURRENCY: int = 3
    MAX_PDF_SIZE_BYTES: int = 25 * 1024 * 1024  # 25 MB (manual admin upload)
    MAX_EXTERNAL_PDF_SIZE_BYTES: int = 250 * 1024 * 1024  # 250 MB (large official textbooks)
    MAX_ZIP_EXTRACT_BYTES: int = 120 * 1024 * 1024  # 120 MB zip-bomb guard
    MAX_ZIP_ENTRIES: int = 60
    MAX_IMAGE_SIZE_BYTES: int = 10 * 1024 * 1024  # 10 MB

    # OCR
    TESSERACT_CMD: str = ""

    ALLOWED_STANDARDS: tuple[str, ...] = ("10th", "11th", "12th")
    ALLOWED_BOARDS: tuple[str, ...] = ("Tamil Nadu State Board",)
    ALLOWED_MEDIUMS: tuple[str, ...] = ("English", "Tamil")
    EXCLUDED_SUBJECTS: tuple[str, ...] = ("Home Science", "Political Science", "Statistics")

    model_config = SettingsConfigDict(
        env_file=str(BACKEND_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def effective_database_url(self) -> str:
        url = self.DATABASE_URL.strip()
        if not url:
            return f"sqlite:///{(BACKEND_ROOT / 'data' / 'smart_learning.db').as_posix()}"
        if url.startswith("postgres://"):
            return "postgresql://" + url[len("postgres://"):]
        return url

    @property
    def upload_path(self) -> Path:
        path = Path(self.UPLOAD_DIR)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def textbooks_root(self) -> Path:
        root = BACKEND_ROOT / "data" / "textbooks"
        for std_dir in ("10th", "11th", "12th"):
            (root / "tamil_nadu" / std_dir).mkdir(parents=True, exist_ok=True)
        return root

    def textbook_dir_for(self, board: str, standard: str) -> Path:
        std_slug = standard if standard in self.ALLOWED_STANDARDS else "10th"
        path = self.textbooks_root / "tamil_nadu" / std_slug
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def handwritten_upload_path(self) -> Path:
        path = self.upload_path / "handwritten_answers"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def cors_origins_list(self) -> list[str]:
        return [
            origin.strip().rstrip("/")
            for origin in self.CORS_ORIGINS.split(",")
            if origin.strip()
        ]


settings = Settings()

# Ensure SQLite data directory exists when using local sqlite
if settings.effective_database_url.startswith("sqlite:///"):
    db_file = settings.effective_database_url.replace("sqlite:///", "", 1)
    Path(db_file).parent.mkdir(parents=True, exist_ok=True)
