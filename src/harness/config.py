"""Settings from the environment (.env). Secrets are read here and nowhere else."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")
os.environ.setdefault("HARNESS_DOTENV", str(ROOT / ".env"))


def _keys(prefix: str) -> list[str]:
    """Collect PREFIX_1, PREFIX_2, ... (and bare PREFIX) that are non-empty, in order."""
    out: list[str] = []
    bare = os.environ.get(prefix, "").strip()
    if bare:
        out.append(bare)
    i = 1
    while True:
        name = f"{prefix}_{i}"
        if name not in os.environ:
            if i > 20:
                break
            i += 1
            continue
        v = os.environ[name].strip()
        if v and v not in out:
            out.append(v)
        i += 1
    return out


@dataclass
class Settings:
    root: Path = ROOT
    var_dir: Path = field(default_factory=lambda: Path(os.environ.get("HARNESS_VAR_DIR", str(ROOT / "var"))))
    simhours_base: str = field(default_factory=lambda: os.environ.get("SIMHOURS_BASE_URL", "https://simhours.10academy.org"))
    relay_key: str = field(default_factory=lambda: os.environ.get("SIMHOURS_RELAY_KEY", ""))
    harness_name: str = "tahir-delivery-harness"
    harness_version: str = "0.2.0"
    relay_pollers: int = field(default_factory=lambda: int(os.environ.get("HARNESS_RELAY_POLLERS", "4")))
    gemini_keys: list[str] = field(default_factory=lambda: _keys("GEMINI_API_KEY"))
    groq_keys: list[str] = field(default_factory=lambda: _keys("GROQ_API_KEY"))
    openrouter_keys: list[str] = field(default_factory=lambda: _keys("OPENROUTER_API_KEY"))
    github_org: str = field(default_factory=lambda: os.environ.get("GITHUB_ORG", ""))
    github_app_id: str = field(default_factory=lambda: os.environ.get("GITHUB_APP_ID", ""))
    github_installation_id: str = field(default_factory=lambda: os.environ.get("GITHUB_APP_INSTALLATION_ID", ""))
    github_key_path: str = field(default_factory=lambda: os.environ.get("GITHUB_APP_PRIVATE_KEY_PATH", ""))
    budget_usd: float = field(default_factory=lambda: float(os.environ.get("HARNESS_BUDGET_USD", "0") or 0))
    products_dir: Path = field(default_factory=lambda: Path(os.environ.get("HARNESS_PRODUCTS_DIR", str(ROOT.parent / "products"))))
    checks_dir: Path = field(default_factory=lambda: Path(os.environ.get("HARNESS_CHECKS_DIR", str(ROOT.parent / "trp2-week2-holdout-checks"))))

    @property
    def relay_url(self) -> str:
        return self.simhours_base.rstrip("/") + "/api/mcp/relay"

    def kill_switch(self) -> bool:
        if os.environ.get("HARNESS_KILL_SWITCH", "0") == "1":
            return True
        return (self.var_dir / "KILL").exists()


SECRET_FIELDS = {"factory_token", "app_token", "webhook_secret", "inbound_secret", "api_key", "token", "secret", "relay_key"}


def redact(obj):
    """Deep copy with secret-looking fields replaced. Use before writing any payload to disk."""
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if (k in SECRET_FIELDS or k.endswith("_token") or k.endswith("_secret")) and v else redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if isinstance(obj, str):
        for marker in ("swrelay.v1.", "whsec_", "swanpat_", "eyJ"):
            if marker in obj and len(obj) > 20 and " " not in obj:
                return "[REDACTED]"
    return obj


settings = Settings()
