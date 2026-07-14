"""
Pipeline configuration.

Local defaults keep everything runnable with no cloud account. In Azure, the same
settings are populated from environment variables / Key Vault, so the pipeline code
never changes between local, CI, and cloud.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    # source
    blob_conn_str: str = field(default_factory=lambda: os.getenv("AZURE_BLOB_CONN", ""))
    source_container: str = field(default_factory=lambda: os.getenv("SOURCE_CONTAINER", "raw"))

    # sinks
    processed_dir: str = field(default_factory=lambda: os.getenv("PROCESSED_DIR", "data/processed"))
    warehouse_path: str = field(default_factory=lambda: os.getenv("WAREHOUSE_PATH", "data/processed/warehouse.db"))

    # Azure SQL (used in cloud; empty locally means "use SQLite")
    sql_server: str = field(default_factory=lambda: os.getenv("AZURE_SQL_SERVER", ""))
    sql_database: str = field(default_factory=lambda: os.getenv("AZURE_SQL_DB", ""))

    @property
    def use_cloud(self) -> bool:
        return bool(self.blob_conn_str and self.sql_server)
