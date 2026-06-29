"""服务端配置与统一路径。

所有可持久化文件集中在 ``.config``（人可编辑的配置）与 ``.data``（运行期数据库）。
路径以 ``flagent.core.configs.paths`` 为基准，保证与 core（MCP 配置等）一致。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from flagent.core.configs.paths import CORE_MODULES_PATH

# FlAgent 项目根目录（含 .config / .data / dashboard 等）
BASE_DIR: Path = CORE_MODULES_PATH.parent.parent

CONFIG_DIR: Path = Path(os.getenv("FLAGENT_CONFIG_DIR", BASE_DIR / ".config"))
DATA_DIR: Path = Path(os.getenv("FLAGENT_DATA_DIR", BASE_DIR / ".data"))

# 各类配置文件
PROVIDERS_FILE: Path = CONFIG_DIR / "providers.json"
MCP_SERVERS_FILE: Path = CONFIG_DIR / "mcp_servers.json"
SKILLS_FILE: Path = CONFIG_DIR / "skills.json"
PLUGINS_FILE: Path = CONFIG_DIR / "plugins.json"
PLATFORMS_FILE: Path = CONFIG_DIR / "platforms.json"
TOOLS_FILE: Path = CONFIG_DIR / "tools.json"  # 工具启用/禁用状态（全局）

# 技能根目录（SKILL.md 文件系统）
SKILLS_DIR: Path = Path(os.getenv("FLAGENT_SKILLS_DIR", BASE_DIR / "skills"))

# 统一 SQLite 库（sessions / messages / usage / users / memory 同库不同表）
DB_FILE: Path = DATA_DIR / "flagent.db"

# 知识库根目录（kb_tool 用，env 兜底）
KB_ROOT: Path = Path(os.getenv("BASE_KB_ROOT", DATA_DIR / "kb"))

# 语料库（个人语录/外语用例）根目录：与知识库分开，固定在 .data/corpus
CORPUS_ROOT: Path = Path(os.getenv("FLAGENT_CORPUS_ROOT", DATA_DIR / "corpus"))


@dataclass
class ServerSettings:
    jwt_secret: str = field(
        default_factory=lambda: os.getenv("FLAGENT_JWT_SECRET", "flagent-dev-secret-change-me")
    )
    jwt_algorithm: str = "HS256"
    jwt_expire_hours: int = int(os.getenv("FLAGENT_JWT_EXPIRE_HOURS", "168"))  # 7 天
    cors_origins: list[str] = field(
        default_factory=lambda: os.getenv(
            "FLAGENT_CORS_ORIGINS",
            "http://localhost:3000,http://127.0.0.1:3000",
        ).split(",")
    )
    # 单用户本地模式：允许匿名（默认账户 default）。多用户登录可关闭。
    allow_anonymous: bool = os.getenv("FLAGENT_ALLOW_ANONYMOUS", "true").lower() == "true"

    db_file: str = str(DB_FILE)
    config_dir: str = str(CONFIG_DIR)
    data_dir: str = str(DATA_DIR)


def ensure_dirs() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    KB_ROOT.mkdir(parents=True, exist_ok=True)
    CORPUS_ROOT.mkdir(parents=True, exist_ok=True)
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> ServerSettings:
    ensure_dirs()
    return ServerSettings()
