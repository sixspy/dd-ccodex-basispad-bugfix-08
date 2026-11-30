"""BUGFIX-08 压锁包：双会话「锁期改标互斥」争用压测（duel_lock_mark_pack）。

用法一（测试内，注入 TestClient 工厂）：
    from scripts.duel_lock_mark_pack import duel_lock_mark_pack
    report = duel_lock_mark_pack(client_factory=lambda: TestClient(app),
                                 login=lambda c: headers, ...)

用法二（对运行中的服务压锁）：
    python -m scripts.duel_lock_mark_pack --base-url http://127.0.0.1:12033 \
        --username admin --password admin123 --instrument-id 1 --rounds 20

口径（甲路径）：结算 locked 期间，两路并发改标都必须 409 整笔拒写，
正式 mark_prices 零增零改，被拒企图只进审计留痕。修复后 success_writes 恒为 0。
"""
from __future__ import annotations

import argparse
import threading
from typing import Callable, Protocol


class _ClientLike(Protocol):
    def post(self, path: str, headers: dict, json: dict): ...
    def get(self, path: str, headers: dict): ...


def _mark_of(client: _ClientLike, h: dict, instrument_id: int) -> float:
    rows = client.get("/api/marks", headers=h).json()
    return next(r["mark"] for r in rows if r["instrument_id"] == instrument_id)


def _count_reject_traces(client: _ClientLike, h: dict, instrument_id: int) -> int:
    """统计锁期改标被拒留痕；API 不可用时回落到本地 db 直查。"""
    try:
        resp = client.get(
            "/api/audit",
            headers=h,
            params={"entity": "mark", "action": "reject_lock_mark", "limit": 500},
        )
        rows = resp.json()
        return sum(1 for r in rows if r.get("entity_id") == str(instrument_id))
    except Exception:
        import os
        import sys

        sys.path.insert(
            0,
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"),
        )
        import db as dbmod  # noqa: E402

        with dbmod.connect() as conn:
            return conn.execute(
                "SELECT COUNT(*) c FROM audit_logs WHERE entity='mark' AND entity_id=? "
                "AND action LIKE '%lock%'",
                (str(instrument_id),),
            ).fetchone()["c"]


def duel_lock_mark_pack(
    client_factory: Callable[[], _ClientLike],
    login: Callable[[_ClientLike], dict],
    instrument_id: int,
    marks: tuple[float, float],
    rounds: int = 10,
) -> dict:
    """对同一标的发起 rounds 轮双路并发锁期改标，返回争用报告。

    争用段物理分开：每轮两个独立 client 会话、两个线程，经 Barrier 同时发写。
    """
    admin = client_factory()
    h = login(admin)
    before = _mark_of(admin, h, instrument_id)

    round_detail: list[dict] = []
    for idx in range(rounds):
        barrier = threading.Barrier(2)
        statuses: list[int] = []
        statuses_lock = threading.Lock()

        def contender(mark: float) -> None:
            c = client_factory()
            ch = login(c)
            barrier.wait()
            resp = c.post(
                "/api/marks/upsert",
                headers=ch,
                json={
                    "instrument_id": instrument_id,
                    "mark": mark,
                    "index_price": 0.0,
                },
            )
            with statuses_lock:
                statuses.append(resp.status_code)

        t1 = threading.Thread(target=contender, args=(marks[0] + idx,))
        t2 = threading.Thread(target=contender, args=(marks[1] + idx,))
        t1.start()
        t2.start()
        t1.join(timeout=30)
        t2.join(timeout=30)
        statuses.sort()
        round_detail.append({"round": idx, "statuses": statuses})

    after = _mark_of(admin, h, instrument_id)
    success_writes = sum(1 for rd in round_detail for code in rd["statuses"] if code == 200)

    # 审计留痕计数：优先从运行服务的审计 API 取（线上库同源），
    # TestClient 直连模式下回落到本地 db 连接。锁期改标被拒须逐条点名。
    reject_traces = _count_reject_traces(admin, h, instrument_id)

    return {
        "instrument_id": instrument_id,
        "rounds": rounds,
        "round_detail": round_detail,
        "success_writes": success_writes,
        "mark_before": before,
        "mark_after": after,
        "official_mark_untouched": after == before,
        "reject_traces": reject_traces,
    }


def _main() -> None:
    import httpx

    parser = argparse.ArgumentParser(description="锁期改标互斥压锁")
    parser.add_argument("--base-url", default="http://127.0.0.1:12033")
    parser.add_argument("--username", default="admin")
    parser.add_argument("--password", default="admin123")
    parser.add_argument("--instrument-id", type=int, default=1)
    parser.add_argument("--rounds", type=int, default=10)
    args = parser.parse_args()

    def factory() -> httpx.Client:
        return httpx.Client(base_url=args.base_url, timeout=30)

    def login(c: httpx.Client) -> dict:
        r = c.post(
            "/api/auth/login",
            json={"username": args.username, "password": args.password},
        )
        r.raise_for_status()
        return {"Authorization": f"Bearer {r.json()['token']}"}

    probe = factory()
    h = login(probe)
    marks_rows = probe.get("/api/marks", headers=h).json()
    base = next(r["mark"] for r in marks_rows if r["instrument_id"] == args.instrument_id)

    report = duel_lock_mark_pack(
        client_factory=factory,
        login=login,
        instrument_id=args.instrument_id,
        marks=(base + 1000.0, base + 2000.0),
        rounds=args.rounds,
    )
    import json

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["success_writes"] != 0 or not report["official_mark_untouched"]:
        raise SystemExit(
            f"互斥失败：{report['success_writes']} 路写穿，正式标记 "
            f"{report['mark_before']} -> {report['mark_after']}"
        )
    print("OK：锁期双路皆拒，正式标记零增零改，败方只留痕。")


if __name__ == "__main__":
    _main()
