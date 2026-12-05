# -*- coding: utf-8 -*-
"""迁移脚本和模型必须对得上。

线上踩过：`chart_records` 的模型和迁移都写了，但本地库停在上一版，
带盘追问直接 500（`no such table: chart_records`）。
其余测试都用 `Base.metadata.create_all` 建表，天然绕过迁移，
所以这里真的从空库跑到 head，再把跑出来的表与模型逐一对照。
"""
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from db.base import Base  # noqa: E402
import db.models  # noqa: E402,F401  # 让 Base.metadata 注册所有表


def _config() -> Config:
    """不读 alembic.ini：那里配了日志，会把 pytest 的日志截走。

    `migrations/env.py` 自己会从 `MINGLI_DB_URL` 取地址，这里只给脚本目录。
    """
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    return cfg


@pytest.fixture()
def empty_db(tmp_path, monkeypatch):
    db_file = tmp_path / "migrate.sqlite3"
    url = "sqlite:///" + db_file.as_posix()
    monkeypatch.setenv("MINGLI_DB_URL", url)
    return url


def test_migrations_build_exactly_the_model_tables(empty_db):
    command.upgrade(_config(), "head")

    engine = create_engine(empty_db)
    try:
        migrated = set(inspect(engine).get_table_names()) - {"alembic_version"}
    finally:
        engine.dispose()

    # 两边都多出来的要能被看见：迁移多建表是残留，模型多表是漏了迁移
    assert migrated == set(Base.metadata.tables)


def test_migration_chain_has_single_head():
    """分叉的 head 会让 `upgrade head` 随机挑一支，部署时静默缺表。"""
    heads = ScriptDirectory.from_config(_config()).get_heads()
    assert len(heads) == 1


def test_head_matches_applied_version(empty_db):
    command.upgrade(_config(), "head")

    engine = create_engine(empty_db)
    try:
        with engine.connect() as conn:
            applied = conn.exec_driver_sql("select version_num from alembic_version").scalar()
    finally:
        engine.dispose()

    assert applied == ScriptDirectory.from_config(_config()).get_current_head()
