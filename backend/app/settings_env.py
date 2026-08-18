"""Environment-level settings: secrets and paths only.

Everything that gets *tuned* after real runs (scoring weights, thresholds,
complaint keywords, exclusion lists, demand calendar) lives in the editable
config store (`app.config`), not here. This module holds only what belongs in
the environment: API keys and filesystem locations.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_ROOT.parent


class EnvSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", BACKEND_ROOT / ".env"),
        env_prefix="PROPERTYAUDIT_",
        extra="ignore",
    )

    # --- secrets -----------------------------------------------------------
    google_maps_api_key: str = ""
    meta_access_token: str = ""  # optional; only used for Ad Library API calls
    # Required whenever the app is bound to anything but loopback. Any username
    # plus this token as the password gets you in (HTTP Basic).
    access_token: str = ""

    # --- storage -----------------------------------------------------------
    data_dir: Path = BACKEND_ROOT / "var"
    database_url: str = ""  # derived from data_dir when blank

    # --- behaviour ---------------------------------------------------------
    # When true, the Google module is served from local fixtures instead of the
    # live API. Lets the whole pipeline be exercised (and tested) with no key.
    use_fixtures: bool = False
    # Identifies this tool honestly on the (rare, human-initiated) OTA fetches.
    user_agent: str = (
        "PropertyAudit/1.0 (hospitality audit tool; single-operator; "
        "contact: set PROPERTYAUDIT_CONTACT_EMAIL)"
    )
    contact_email: str = ""
    # Allow the frontend dev server through CORS.
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    # Interface the server reports itself as bound to, used for the startup
    # safety check. Deployment scripts set this to match the uvicorn --host.
    bind_host: str = "127.0.0.1"

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{self.data_dir / 'propertyaudit.db'}"

    @property
    def reports_dir(self) -> Path:
        path = self.data_dir / "reports"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def evidence_dir(self) -> Path:
        path = self.data_dir / "evidence"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def resolved_user_agent(self) -> str:
        if self.contact_email:
            return (
                "PropertyAudit/1.0 (hospitality audit tool; single-operator; "
                f"contact: {self.contact_email})"
            )
        return self.user_agent

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_env_settings() -> EnvSettings:
    return EnvSettings()
