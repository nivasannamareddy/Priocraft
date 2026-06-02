from __future__ import annotations

from backend.app.services.redis_queue import CLAIM_LUA


def test_claim_lua_enforces_pending_status_and_removes_queue_entry() -> None:
    assert "ZRANGE" in CLAIM_LUA
    assert "'REV'" in CLAIM_LUA
    assert "'PENDING'" in CLAIM_LUA
    assert "'CLAIMED'" in CLAIM_LUA
    assert "ZREM" in CLAIM_LUA
