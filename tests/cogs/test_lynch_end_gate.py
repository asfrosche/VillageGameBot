"""Lynch End only runs on servers switched on with `.lynchend on` (guild_data flag)."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from cogs import setup_cog, voting_cog
from cogs.data_utils import lynch_end_enabled


def _guild(guild_id):
    guild = MagicMock()
    guild.id = guild_id
    guild.name = f"guild-{guild_id}"
    return guild


def test_flag_missing_or_false_means_off():
    assert lynch_end_enabled({}) is False
    assert lynch_end_enabled({"lynch_end_enabled": False}) is False
    assert lynch_end_enabled(None) is False


def test_flag_true_means_on():
    assert lynch_end_enabled({"lynch_end_enabled": True}) is True


def test_lynch_end_does_not_fire_when_switched_off():
    cog = voting_cog.Voting(MagicMock())
    cog._close_lynch_voting = AsyncMock()
    data = {"lynch_end_time": "23:30|Europe/Rome", "lynch_end_enabled": False}
    with patch.object(voting_cog, "load_guild_data", return_value=data), \
            patch.object(voting_cog, "save_guild_data") as save:
        asyncio.run(cog._fire_lynch_end(1, "2026-11-19", _guild(1)))
    save.assert_not_called()
    cog._close_lynch_voting.assert_not_awaited()


def test_lynch_end_fires_when_switched_on():
    cog = voting_cog.Voting(MagicMock())
    cog._close_lynch_voting = AsyncMock()
    data = {"lynch_end_time": "23:30|Europe/Rome", "lynch_end_enabled": True}
    with patch.object(voting_cog, "load_guild_data", return_value=data), \
            patch.object(voting_cog, "save_guild_data") as save:
        asyncio.run(cog._fire_lynch_end(1, "2026-11-19", _guild(1)))
    save.assert_called_once()
    cog._close_lynch_voting.assert_awaited_once()


def _ctx(admin: bool):
    ctx = MagicMock()
    ctx.guild.id = 1
    ctx.author.guild_permissions.administrator = admin
    ctx.send = AsyncMock()
    return ctx


def _run_lynchend(data, state, admin=True):
    cog = setup_cog.Setup(MagicMock())
    ctx = _ctx(admin)
    with patch.object(setup_cog, "load_guild_data", return_value=data),             patch.object(setup_cog, "save_guild_data") as save,             patch.object(setup_cog, "_refresh_voting_schedule") as refresh:
        asyncio.run(setup_cog.Setup.lynchend.callback(cog, ctx, state))
    return ctx, save, refresh


def test_lynchend_on_saves_flag_and_reschedules():
    data = {"lynch_end_enabled": False}
    ctx, save, refresh = _run_lynchend(data, "on")
    assert data["lynch_end_enabled"] is True
    save.assert_called_once_with(1, data)
    refresh.assert_called_once()


def test_lynchend_off_saves_flag_and_reschedules():
    data = {"lynch_end_enabled": True}
    ctx, save, refresh = _run_lynchend(data, "off")
    assert data["lynch_end_enabled"] is False
    save.assert_called_once()
    refresh.assert_called_once()


def test_lynchend_non_admin_changes_nothing():
    data = {"lynch_end_enabled": False}
    ctx, save, refresh = _run_lynchend(data, "on", admin=False)
    assert data["lynch_end_enabled"] is False
    save.assert_not_called()
    refresh.assert_not_called()


def test_lynchend_bad_argument_changes_nothing():
    data = {"lynch_end_enabled": False}
    ctx, save, refresh = _run_lynchend(data, "maybe")
    save.assert_not_called()
    refresh.assert_not_called()
