from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), env_file_encoding="utf-8", extra="ignore")

    google_api_key: str = ""
    lyzr_api_key: str = ""
    lyzr_agent_id: str = ""
    lyzr_user_id: str = "papertrail-local"
    google_model: str = "gemini-3.1-flash-lite"
    embedding_model: str = "sentence-transformers/all-mpnet-base-v2"
    papertrail_data_dir: Path = Path("../data")
    qdrant_collection: str = "papertrail_papers"
    max_agent_tool_calls: int = 5

    @property
    def lyzr_configured(self) -> bool:
        return bool(self.lyzr_api_key and self.lyzr_agent_id)

    @property
    def data_dir(self) -> Path:
        path = self.papertrail_data_dir.expanduser().resolve()
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / "papertrail.sqlite3"

    @property
    def qdrant_path(self) -> Path:
        path = self.data_dir / "qdrant"
        path.mkdir(parents=True, exist_ok=True)
        return path


settings = Settings()
