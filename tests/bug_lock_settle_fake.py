"""BUGFIX-08 红测乙（settle 服务）：结算封批页不得把锁期新标当成封批内有效（假绿）。

失败测乙盯「结算页把影子/改后的新标当成封批内有效假绿」。
结算锁定与标记写入要跨表联查核：封批快照（settle_items.mtm_pnl）与正式
mark_prices 重算值必须一致；锁期内任何改标企图都不得让封批页呈现绿色一致。

本文件先红，禁止先改服务。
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

DB_FILE = ROOT / "data" / "test_bugfix08_fake.db"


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


def test_locked_batch_snapshot_cross_checks_against_official_marks(client):
    """封批详情须跨表联查：snapshot_ok 反映封批快照与正式标记是否一致。"""
    h = _login(client)

    r = client.post("/api/settle/batches", headers=h, json={"title": "锁期假绿-红乙"})
    assert r.status_code == 200, r.text
    bid = r.json()["id"]
    r = client.post(f"/api/settle/batches/{bid}/lock", headers=h)
    assert r.status_code == 200, r.text

    # 取一个封批条目对应的标的，模拟锁期改标企图
    detail = client.get(f"/api/settle/batches/{bid}", headers=h).json()
    assert detail["items"], "封批须有条目可核"
    target = detail["items"][0]
    instrument_id = target["instrument_id"]

    marks = client.get("/api/marks", headers=h).json()
    official = next(m["mark"] for m in marks if m["instrument_id"] == instrument_id)

    # 锁期改标：埋雷状态下会写穿（200），正式 mark 被改口
    r = client.post(
        "/api/marks/upsert",
        headers=h,
        json={"instrument_id": instrument_id, "mark": official + 5000.0, "index_price": 67480.0},
    )
    if r.status_code == 200:
        # 埋雷态：写穿成功。此时封批页若仍报 snapshot_ok=True 即假绿。
        detail2 = client.get(f"/api/settle/batches/{bid}", headers=h).json()
        # 跨表联查必须发现封批 MTM 快照与正式标记重算值漂移
        assert detail2["snapshot_ok"] is False, (
            "锁期正式标记已被改口，结算封批页却显示快照一致——把新标当封批内有效，假绿"
        )
        assert detail2["mtm_drift"] != 0, "漂移量必须可量化，禁止只改页角标点缀"
        # 封批内快照值本身不得被回填篡改
        snap_item = next(i for i in detail2["items"] if i["instrument_id"] == instrument_id)
        assert snap_item["mtm_pnl"] == target["mtm_pnl"], "封批快照行不得被锁期改标回填"
    else:
        # 修复态：锁期整笔拒写，快照天然一致
        assert r.status_code == 409
        detail2 = client.get(f"/api/settle/batches/{bid}", headers=h).json()
        assert detail2["snapshot_ok"] is True
        assert detail2["mtm_drift"] == 0


def test_locked_batch_items_carry_recomputed_mtm_columns(client):
    """封批条目须带跨表重算列（recomputed_mtm/mtm_drift），不允许只给色条。"""
    h = _login(client)
    r = client.post("/api/settle/batches", headers=h, json={"title": "联查列-红乙"})
    assert r.status_code == 200, r.text
    bid = r.json()["id"]
    r = client.post(f"/api/settle/batches/{bid}/lock", headers=h)
    assert r.status_code == 200, r.text

    detail = client.get(f"/api/settle/batches/{bid}", headers=h).json()
    item = detail["items"][0]
    assert "recomputed_mtm" in item and "mtm_drift" in item, (
        "封批条目须带正式标记跨表重算列，供结算封批页核快照，禁止只改页角标点缀"
    )
    assert "snapshot_ok" in detail and "mtm_drift" in detail
