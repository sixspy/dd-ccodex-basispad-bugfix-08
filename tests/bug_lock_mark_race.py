"""BUGFIX-08 红测丙（locks 服务）：双会话「锁期改标互斥」，败方不得双成。

争用段物理分开：两个会话各持独立连接/线程，同时对同一标的发起锁期改标。
正确口径（甲路径）：锁期内两路都不得写穿正式 mark_prices——
正式标记零增零改；被拒方只在审计留痕。禁止无锁双成。

压锁入口：scripts.duel_lock_mark_pack.duel_lock_mark_pack。
本文件先红，禁止先改服务/锁服务。
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("BASISPAD_TEST", "1")

import db as dbmod  # noqa: E402
from app import app  # noqa: E402

DB_FILE = ROOT / "data" / "test_bugfix08_race.db"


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


def _official_mark(h, instrument_id: int) -> float:
    with dbmod.connect() as conn:
        row = conn.execute(
            "SELECT mark FROM mark_prices WHERE instrument_id=?", (instrument_id,)
        ).fetchone()
        return row["mark"]


def test_concurrent_lock_period_mark_writes_are_mutually_exclusive(client):
    """两路并发锁期改标：禁止双成；正式标记零增零改，败方只留痕。"""
    h = _login(client)

    r = client.post("/api/settle/batches", headers=h, json={"title": "锁期改标互斥-红丙"})
    assert r.status_code == 200, r.text
    bid = r.json()["id"]
    r = client.post(f"/api/settle/batches/{bid}/lock", headers=h)
    assert r.status_code == 200, r.text

    instrument_id = 3
    before = _official_mark(h, instrument_id)

    # 争用段物理分开：两个独立会话（独立 token + 独立线程连接）
    barrier = threading.Barrier(2)
    results: dict[str, int] = {}
    results_lock = threading.Lock()

    def contender(name: str, mark: float) -> None:
        local = TestClient(app)
        lh = _login(local)
        barrier.wait()  # 同时发写，制造真实争用
        resp = local.post(
            "/api/marks/upsert",
            headers=lh,
            json={"instrument_id": instrument_id, "mark": mark, "index_price": 148.1},
        )
        with results_lock:
            results[name] = resp.status_code

    t1 = threading.Thread(target=contender, args=("A", before + 111.0))
    t2 = threading.Thread(target=contender, args=("B", before + 222.0))
    t1.start()
    t2.start()
    t1.join(timeout=30)
    t2.join(timeout=30)

    assert set(results) == {"A", "B"}, "两路争用都必须返回"
    # 甲路径：锁期两路皆拒，禁止任一路写穿（无锁双成即埋雷）
    assert all(code == 409 for code in results.values()), (
        f"锁期改标互斥失败，出现非拒写响应: {results}（败方不得双成）"
    )

    # 正式标记零增零改
    after = _official_mark(h, instrument_id)
    assert after == before, f"锁期并发改标写穿正式标记: {before} -> {after}"

    # 败方只留痕：两次被拒企图均可在审计中点名
    with dbmod.connect() as conn:
        traces = conn.execute(
            "SELECT COUNT(*) c FROM audit_logs WHERE entity='mark' AND entity_id=? "
            "AND action LIKE '%lock%'",
            (str(instrument_id),),
        ).fetchone()["c"]
    assert traces >= 2, f"两路锁期改标被拒均须留痕，实际 {traces} 条"


def test_duel_pack_enforces_mutex(client):
    """压锁脚本 duel_lock_mark_pack：报告须显示锁期双路皆败、正式标记零改。"""
    from scripts.duel_lock_mark_pack import duel_lock_mark_pack

    h = _login(client)
    r = client.post("/api/settle/batches", headers=h, json={"title": "压锁包-红丙"})
    assert r.status_code == 200, r.text
    bid = r.json()["id"]
    r = client.post(f"/api/settle/batches/{bid}/lock", headers=h)
    assert r.status_code == 200, r.text

    instrument_id = 4
    before = _official_mark(h, instrument_id)

    report = duel_lock_mark_pack(
        client_factory=lambda: TestClient(app),
        login=lambda c: _login(c),
        instrument_id=instrument_id,
        marks=(before + 10.0, before + 20.0),
        rounds=3,
    )
    assert report["rounds"] == 3
    assert report["success_writes"] == 0, "锁期压锁中不得有任何一路写穿"
    assert all(rd["statuses"] == [409, 409] for rd in report["round_detail"]), report
    assert _official_mark(h, instrument_id) == before
    assert report["reject_traces"] >= 6, "每路每轮被拒均须留痕"
