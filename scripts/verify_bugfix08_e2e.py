"""BUGFIX-08 端到端人工核验脚本（非 pytest 夹具）：走完整 HTTP 链路打印终修态。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("BASISPAD_TEST", "1")

import db as dbmod

dbmod.DB_PATH = ROOT / "data" / "test_bugfix08_e2e.db"
if dbmod.DB_PATH.exists():
    dbmod.DB_PATH.unlink()
dbmod.init_db()

from fastapi.testclient import TestClient  # noqa: E402

from app import app  # noqa: E402

c = TestClient(app)
r = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
h = {"Authorization": f"Bearer {r.json()['token']}"}

marks = c.get("/api/marks", headers=h).json()
inst1_before = next(m["mark"] for m in marks if m["instrument_id"] == 1)
print(f"[1] 初始正式标记 inst=1 mark={inst1_before}")

bid = c.post("/api/settle/batches", headers=h, json={"title": "E2E锁期改标埋雷案"}).json()["id"]
print(f"[2] 建结算批次 bid={bid} 并锁定")
assert c.post(f"/api/settle/batches/{bid}/lock", headers=h).status_code == 200

r = c.post("/api/marks/upsert", headers=h,
           json={"instrument_id": 1, "mark": inst1_before + 9999, "index_price": 67480.0})
print(f"[3] 锁期改标 -> HTTP {r.status_code} {r.json().get('detail', '')}")
assert r.status_code == 409
inst1_locked = next(m["mark"] for m in c.get("/api/marks", headers=h).json() if m["instrument_id"] == 1)
assert inst1_locked == inst1_before
print(f"[4] 正式标记零增零改 mark={inst1_locked}（== 初始）")

detail = c.get(f"/api/settle/batches/{bid}", headers=h).json()
has_cols = {"recomputed_mtm", "mtm_drift"} <= set(detail["items"][0])
print(f"[5] 封批联查 snapshot_ok={detail['snapshot_ok']} mtm_drift={detail['mtm_drift']:.6f} 条目带列={has_cols}")
assert detail["snapshot_ok"] is True and has_cols

r = c.post(f"/api/margin/recompute/1", headers=h)
print(f"[6] 保证金重算 settle_locked={r.json()['settle_locked']} code={r.json()['settle_locked_code']}")
assert r.json()["settle_locked"] is True

traces = c.get("/api/audit?entity=mark&action=reject_lock_mark", headers=h).json()
print(f"[7] 锁期改标被拒留痕 {len(traces)} 条: {traces[0]['detail'] if traces else '无'}")
assert len(traces) == 1

assert c.post(f"/api/settle/batches/{bid}/promote", headers=h).status_code == 200
r = c.post("/api/marks/upsert", headers=h,
           json={"instrument_id": 1, "mark": inst1_before + 100, "index_price": 67480.0})
inst1_after = next(m["mark"] for m in c.get("/api/marks", headers=h).json() if m["instrument_id"] == 1)
print(f"[8] 升正解锁后改标 -> HTTP {r.status_code}，新正式 mark={inst1_after}")
assert r.status_code == 200 and inst1_after == inst1_before + 100

from scripts.duel_lock_mark_pack import duel_lock_mark_pack  # noqa: E402

bid2 = c.post("/api/settle/batches", headers=h, json={"title": "E2E压锁"}).json()["id"]
c.post(f"/api/settle/batches/{bid2}/lock", headers=h)
base = next(m["mark"] for m in c.get("/api/marks", headers=h).json() if m["instrument_id"] == 2)
rep = duel_lock_mark_pack(
    client_factory=lambda: TestClient(app),
    login=lambda cc: {"Authorization": "Bearer " + cc.post(
        "/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["token"]},
    instrument_id=2, marks=(base + 10, base + 20), rounds=5,
)
print(f"[9] 压锁包 rounds={rep['rounds']} 写穿={rep['success_writes']} "
      f"正式标记未动={rep['official_mark_untouched']} 拒写留痕累计={rep['reject_traces']}")
assert rep["success_writes"] == 0 and rep["official_mark_untouched"]

print("\n终修态核验通过：锁期改标正式零增；解锁后才可改；抢败只留痕。口令：锁期改标埋雷案")
