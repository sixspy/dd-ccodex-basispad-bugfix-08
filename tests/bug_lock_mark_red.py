"""BUGFIX-08 红测甲（marks 服务）：结算 locked 时改标记价必须整笔拒写。

口径：甲路径——锁期改标整笔拒写（HTTP 409），正式 mark_prices 零增零改；
抢败/被拒只在 audit_logs 留痕。本文件先红，禁止先改服务。

复现打底夹具：起笔「结算 locked 时仍改标记价」。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("BASISPAD_TEST", "1")

import db as dbmod  # noqa: E402
from app import app  # noqa: E402

# 独立临时库，与其它红测物理分开
DB_FILE = ROOT / "data" / "test_bugfix08_lock_mark.db"


@pytest.fixture(autouse=True)
def _isolated_db():
    """每用例切到本模块专属库并重置，避免多模块合跑时 DB_PATH 被互相覆盖。"""
    saved_path = dbmod.DB_PATH
    if DB_FILE.exists():
        DB_FILE.unlink()
    dbmod.DB_PATH = DB_FILE
    dbmod.init_db()
    yield
    # teardown 还原全局 DB_PATH，避免污染后续模块（如 test_smoke 的共享库）
    dbmod.DB_PATH = saved_path


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _login(client, username="admin", password="admin123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _official_mark(client, h, instrument_id: int) -> float:
    rows = client.get("/api/marks", headers=h).json()
    return next(r["mark"] for r in rows if r["instrument_id"] == instrument_id)


def _create_and_lock_batch(client, h):
    r = client.post("/api/settle/batches", headers=h, json={"title": "锁期改标埋雷案-红甲"})
    assert r.status_code == 200, r.text
    bid = r.json()["id"]
    r = client.post(f"/api/settle/batches/{bid}/lock", headers=h)
    assert r.status_code == 200, r.text
    return bid


def test_locked_batch_rejects_mark_upsert_entirely(client):
    """结算批次 locked 时 upsert_mark 必须 409 整笔拒写。"""
    h = _login(client)
    bid = _create_and_lock_batch(client, h)
    instrument_id = 1
    before = _official_mark(client, h, instrument_id)

    r = client.post(
        "/api/marks/upsert",
        headers=h,
        json={"instrument_id": instrument_id, "mark": before + 9999.0, "index_price": 67480.0},
    )
    # 埋雷点：当前 upsert_mark 跳过结算锁定检查，返回 200 —— 本断言先红
    assert r.status_code == 409, f"锁期改标应整笔拒写，实际 {r.status_code}: {r.text}"

    # 正式标记零增零改
    after = _official_mark(client, h, instrument_id)
    assert after == before, "锁期正式 mark_prices 被改写，封批盯市快照被改口"

    # 被拒企图必须只留痕（审计可见），不允许静默写穿
    audit_rows = client.get("/api/audit?entity=mark", headers=h).json()
    assert any(
        row["entity_id"] == str(instrument_id) and "lock" in row["action"].lower()
        for row in audit_rows
    ), "锁期改标被拒须在审计留痕（交班点名锁期批次与改价企图）"

    # 交班点名：锁期批次可查、状态确为 locked
    batch = client.get(f"/api/settle/batches/{bid}", headers=h).json()
    assert batch["status"] == "locked"


def test_mark_writable_again_after_unlock(client):
    """解锁（升正）后改标恢复；锁期被拒的企图未污染正式标记。"""
    h = _login(client)
    _create_and_lock_batch(client, h)
    instrument_id = 2
    before = _official_mark(client, h, instrument_id)

    # 当前仍有 locked 批次，先拒写
    r = client.post(
        "/api/marks/upsert",
        headers=h,
        json={"instrument_id": instrument_id, "mark": before + 100.0, "index_price": 3519.8},
    )
    assert r.status_code == 409, f"锁期改标应拒写，实际 {r.status_code}: {r.text}"
    assert _official_mark(client, h, instrument_id) == before

    # 升正即解锁
    locked = client.get("/api/settle/batches?status=locked", headers=h).json()
    assert locked, "前置：存在 locked 批次"
    bid = locked[0]["id"]
    r = client.post(f"/api/settle/batches/{bid}/promote", headers=h)
    assert r.status_code == 200, r.text

    # 解锁后可改，正式标记仅此一次增长
    new_mark = before + 100.0
    r = client.post(
        "/api/marks/upsert",
        headers=h,
        json={"instrument_id": instrument_id, "mark": new_mark, "index_price": 3519.8},
    )
    assert r.status_code == 200, r.text
    assert _official_mark(client, h, instrument_id) == new_mark
