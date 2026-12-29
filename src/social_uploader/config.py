"""Settings: paths and secrets from `.env`, accounts from `config/accounts.toml`.

Precedence for every setting: real environment variable > `.env` > built-in default.
Relative paths are resolved against the project root.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PLATFORMS = ("youtube", "instagram")
STATUSES = ("pending", "uploaded")
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class ConfigError(Exception):
    """The configuration is missing or invalid. The message says how to fix it."""


def parse_dotenv(path: Path) -> dict[str, str]:
    """Minimal .env parser: KEY=VALUE lines, optional `export`, quotes and # comments."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for lineno, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise ConfigError(f"{path.name} line {lineno}: expected KEY=VALUE")
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        values[key] = value
    return values


@dataclass(frozen=True)
class Account:
    platform: str
    name: str
    options: dict = field(default_factory=dict, compare=False, hash=False)

    @property
    def key(self) -> str:
        return f"{self.platform}:{self.name}"

    @property
    def label(self) -> str:
        return self.options.get("label") or self.name

    @property
    def handle(self) -> str:
        """Human-readable identity: @username on Instagram, channel label on YouTube."""
        if self.platform == "instagram":
            u = self.options.get("username", "")
            return f"@{u}" if u else "(username not set)"
        return self.options.get("channel", "") or self.label

    def __str__(self) -> str:
        return self.key


@dataclass
class Settings:
    root: Path
    env: dict[str, str]
    media_root: Path
    secrets_dir: Path
    log_dir: Path
    upload_log: Path
    accounts_file: Path
    youtube_client_secret: Path
    graph_version: str
    graph_facebook_url: str
    graph_instagram_url: str
    accounts: dict[str, dict[str, Account]]
    defaults: dict[str, str]

    # ------------------------------------------------------------------ accounts
    def all_accounts(self) -> list[Account]:
        return [a for p in PLATFORMS for a in self.accounts.get(p, {}).values()]

    def account(self, platform: str, name: str | None = None) -> Account:
        platform = platform.lower()
        if platform not in PLATFORMS:
            raise ConfigError(f"Unknown platform '{platform}'. Use one of: {', '.join(PLATFORMS)}")
        accounts = self.accounts.get(platform, {})
        if not accounts:
            raise ConfigError(f"No {platform} accounts in {self.accounts_file.name}.")
        if not name:
            name = self.defaults.get(platform) or (next(iter(accounts)) if len(accounts) == 1 else None)
            if not name:
                raise ConfigError(f"Several {platform} accounts ({', '.join(accounts)}): say which one, "
                                  f"e.g. {platform}:{next(iter(accounts))}, or set [defaults] {platform} = \"...\".")
        name = name.lower().lstrip("@")
        if name in accounts:
            return accounts[name]
        if platform == "instagram":  # also accept the Instagram username
            for a in accounts.values():
                if a.options.get("username", "").lower() == name:
                    return a
        raise ConfigError(f"Unknown {platform} account '{name}'. Configured: {', '.join(accounts)}")

    def resolve(self, target: str) -> Account:
        """'youtube', 'youtube:cooking', 'instagram:@some_username' -> Account."""
        platform, _, name = target.partition(":")
        return self.account(platform.strip(), name.strip() or None)

    # ------------------------------------------------------------------ paths & secrets
    def queue_dir(self, account: Account, status: str = "pending") -> Path:
        if status not in STATUSES:
            raise ConfigError(f"Unknown status '{status}'. Use one of: {', '.join(STATUSES)}")
        return self.media_root / account.platform / account.name / status

    def path(self, value: str | Path) -> Path:
        p = Path(value).expanduser()
        return p if p.is_absolute() else (self.root / p)

    def secret(self, var: str) -> str:
        value = os.environ.get(var) or self.env.get(var, "")
        if not value:
            raise ConfigError(f"{var} is not set. Add it to .env (see .env.example).")
        return value

    def youtube_token_file(self, account: Account) -> Path:
        return self.path(account.options.get("token_file") or f"{self.secrets_dir}/youtube/{account.name}.token.json")


def _get(env: dict, key: str, default: str) -> str:
    return os.environ.get(key) or env.get(key) or default


def load_settings(root: Path | None = None, env_file: Path | None = None) -> Settings:
    root = Path(root or os.environ.get("UPLOADER_ROOT") or PROJECT_ROOT).resolve()
    env = parse_dotenv(Path(env_file) if env_file else root / ".env")

    def p(key: str, default: str) -> Path:
        v = Path(_get(env, key, default)).expanduser()
        return v if v.is_absolute() else root / v

    secrets_dir = p("UPLOADER_SECRETS_DIR", "secrets")
    version = _get(env, "META_GRAPH_API_VERSION", "v27.0")
    accounts_file = p("UPLOADER_ACCOUNTS_FILE", "config/accounts.toml")
    accounts, defaults = _load_accounts(accounts_file)
    return Settings(
        root=root,
        env=env,
        media_root=p("UPLOADER_MEDIA_ROOT", "media"),
        secrets_dir=secrets_dir,
        log_dir=p("UPLOADER_LOG_DIR", "logs"),
        upload_log=p("UPLOADER_UPLOAD_LOG", "upload_log.txt"),
        accounts_file=accounts_file,
        youtube_client_secret=p("YOUTUBE_CLIENT_SECRET_FILE", str(secrets_dir / "youtube" / "client_secret.json")),
        graph_version=version,
        graph_facebook_url=_get(env, "META_GRAPH_FACEBOOK_URL", "https://graph.facebook.com").rstrip("/") + f"/{version}",
        graph_instagram_url=_get(env, "META_GRAPH_INSTAGRAM_URL", "https://graph.instagram.com").rstrip("/") + f"/{version}",
        accounts=accounts,
        defaults=defaults,
    )


def _load_accounts(path: Path) -> tuple[dict[str, dict[str, Account]], dict[str, str]]:
    if not path.exists():
        raise ConfigError(f"{path} not found. Copy config/accounts.example.toml to config/accounts.toml and edit it.")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path.name}: {e}") from None
    defaults = {k: str(v).lower() for k, v in (data.get("defaults") or {}).items()}
    accounts: dict[str, dict[str, Account]] = {}
    for platform in PLATFORMS:
        for name, opts in (data.get(platform) or {}).items():
            if not isinstance(opts, dict):
                raise ConfigError(f"{path.name}: [{platform}.{name}] must be a table")
            name = name.lower()
            if not _NAME.match(name):
                raise ConfigError(f"{path.name}: account name '{name}' may only use a-z, 0-9, '-' and '_'")
            if platform == "instagram" and not opts.get("token_env"):
                raise ConfigError(f"{path.name}: [instagram.{name}] needs token_env (the .env variable with its token)")
            if opts.get("enabled", True):
                accounts.setdefault(platform, {})[name] = Account(platform, name, dict(opts))
    for platform, name in defaults.items():
        if platform in PLATFORMS and name not in accounts.get(platform, {}):
            raise ConfigError(f"{path.name}: default {platform} account '{name}' is not configured")
    return accounts, defaults
