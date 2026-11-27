"""`.channelunset` clears a key set by `.channelset`, including lynch channel IDs."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from cogs import setup_cog


def _ctx(admin=True):
    ctx = MagicMock()
    ctx.author.guild_permissions.administrator = admin
    ctx.guild.id = 1
    ctx.send = AsyncMock()
    return ctx


@pytest.mark.asyncio
async def test_unset_lynch_key_clears_name_and_id():
    data = {"lynch_channel_name1": "lynch-1", "lynch_channel_id1": 123}
    ctx = _ctx()
    with patch.object(setup_cog, "load_guild_data", return_value=data), \
         patch.object(setup_cog, "save_guild_data") as save:
        await setup_cog.Setup.channelunset.callback(setup_cog.Setup(MagicMock()), ctx, "lynchsession1")
    assert data["lynch_channel_name1"] is None and data["lynch_channel_id1"] is None
    save.assert_called_once()


@pytest.mark.asyncio
async def test_unknown_key_is_rejected_and_nothing_saved():
    ctx = _ctx()
    with patch.object(setup_cog, "load_guild_data", return_value={"x": 1}), \
         patch.object(setup_cog, "save_guild_data") as save:
        await setup_cog.Setup.channelunset.callback(setup_cog.Setup(MagicMock()), ctx, "nope")
    save.assert_not_called()
    assert "Usage" in ctx.send.await_args.args[0]


@pytest.mark.asyncio
async def test_non_admin_is_refused():
    ctx = _ctx(admin=False)
    with patch.object(setup_cog, "save_guild_data") as save:
        await setup_cog.Setup.channelunset.callback(setup_cog.Setup(MagicMock()), ctx, "map")
    save.assert_not_called()
