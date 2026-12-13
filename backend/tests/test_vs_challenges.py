from unittest.mock import AsyncMock

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app import main
from app.config import Settings
from app.models import User


async def test_coming_soon_vs_challenges_do_not_read_or_modify_entries(monkeypatch):
    monkeypatch.delenv("VS_CHALLENGES_ENABLED", raising=False)
    settings = Settings(_env_file=None)
    assert settings.vs_challenges_enabled is False
    monkeypatch.setattr(main, "settings", settings)
    database = AsyncMock(spec=AsyncSession)
    monkeypatch.setitem(main.app.dependency_overrides, main.get_db, lambda: database)

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        catalog = await client.get("/api/vs/challenges")
        assert catalog.status_code == 200
        assert catalog.json() == {"status": "coming_soon", "challenges": []}

        monkeypatch.setitem(main.app.dependency_overrides, main.current_user, lambda: User(id="player"))
        create = await client.post("/api/vs/challenges", json={
            "title": "Creator challenge", "creator_platform_id": "creator", "reward_cents": 200,
        })
        join = await client.post("/api/vs/challenges/previous-challenge/join", json={"platform_id": "player"})

    for rejected in (create, join):
        assert rejected.status_code == 409
        assert rejected.json() == {"detail": "تحديات المشاهير قادمة قريبًا"}
    database.execute.assert_not_awaited()
    database.add.assert_not_called()
    database.commit.assert_not_awaited()
