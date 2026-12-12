"""Serialized PostgreSQL maintenance for the two shared active HNSW indexes."""

from __future__ import annotations

import json
import time

LOCK_ID = 427189911
STATE_KEY = "deltarag_hnsw_maintenance_v1"


def decision(active, expired, threshold, last, now, cooldown):
    ratio = expired / max(1, active + expired)
    if expired < 100 or ratio < threshold:
        return "below_threshold"
    if now - last < cooldown:
        return "cooldown"
    return "due"


async def maintain(conn, *, threshold=0.25, cooldown=3600, manual=False, inspect=False):
    async def one(sql, args=()):
        return await (await conn.execute(sql, args)).fetchone()

    if not (await one("SELECT pg_try_advisory_lock(%s) AS acquired", (LOCK_ID,)))["acquired"]:
        return {"backend": "postgres", "action": "busy"}
    try:
        row = await one("SELECT value_json FROM system_settings WHERE key=%s", (STATE_KEY,))
        state = row["value_json"] if row else {}
        if isinstance(state, str):
            state = json.loads(state)
        history = state.get("history", [])
        totals = await one("""SELECT coalesce(sum(churn_deletes),0) AS expired,
            (SELECT greatest(reltuples,0)::bigint FROM pg_class WHERE oid='chunks_active'::regclass) AS active,
            pg_relation_size('idx_active_hnsw_text') + pg_relation_size('idx_active_hnsw_visual') AS index_bytes
            FROM collections""")
        expired, active = int(totals["expired"]), int(totals["active"])
        if not active and expired >= 100:
            active = int((await one("SELECT count(*) AS n FROM chunks_active"))["n"])
        now = time.time()
        action = decision(active, expired, threshold, state.get("last", 0), now, cooldown)
        stats = {
            "backend": "postgres",
            "action": action,
            "expired": expired,
            "estimated_active": active,
            "churn_ratio": expired / max(1, expired + active),
            "index_bytes": totals["index_bytes"],
            "threshold": threshold,
            "cooldown_seconds": cooldown,
        }
        if inspect or (not manual and action != "due"):
            return {**stats, "history": history}
        counts = await (
            await conn.execute(
                "SELECT collection_id,churn_deletes FROM collections WHERE churn_deletes>0"
            )
        ).fetchall()

        async def record(status):
            item = {**stats, "time": now, "manual": manual, "action": status}
            await conn.execute(
                """INSERT INTO system_settings(key,value_json,updated_at) VALUES (%s,%s::jsonb,now())
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at""",
                (STATE_KEY, json.dumps({"last": now, "history": [item, *history[:19]]})),
            )

        await record("started")
        start = time.perf_counter()
        try:
            await conn.execute("REINDEX INDEX CONCURRENTLY idx_active_hnsw_text")
            await conn.execute("REINDEX INDEX CONCURRENTLY idx_active_hnsw_visual")
            async with conn.transaction():
                for entry in counts:
                    await conn.execute(
                        """UPDATE collections SET churn_deletes=greatest(0,churn_deletes-%s)
                        WHERE collection_id=%s""",
                        (entry["churn_deletes"], entry["collection_id"]),
                    )
                stats["elapsed_ms"] = round((time.perf_counter() - start) * 1000, 2)
                await record("completed")
        except Exception:
            await record("failed")
            raise
        return {
            "backend": "postgres",
            "action": "REINDEX INDEX CONCURRENTLY (text + visual HNSW)",
            "elapsed_ms": stats["elapsed_ms"],
        }
    finally:
        await conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_ID,))
