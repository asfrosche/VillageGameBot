"""`.askos` answers ping the player who asked."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import discord

from cogs.actions_logging_cog import AskosActionButtons


async def _ping(asker, answer):
    user_embed = MagicMock()
    user_embed.channel.send = AsyncMock()
    view = AskosActionButtons(
        user_embed=user_embed,
        log_embed=MagicMock(),
        user_embed_obj=MagicMock(),
        log_embed_obj=MagicMock(),
        asker=asker,
    )
    await view._ping_asker(answer)
    return user_embed.channel.send


def test_ping_asker_mentions_asker_in_question_channel():
    asker = MagicMock(spec=discord.Member)
    asker.mention = "<@42>"
    send = asyncio.run(_ping(asker, "Yes"))
    send.assert_awaited_once()
    text = send.await_args.args[0]
    assert "<@42>" in text and "Yes" in text
    assert send.await_args.kwargs["allowed_mentions"].users == [asker]


def test_ping_asker_does_nothing_without_asker():
    send = asyncio.run(_ping(None, "No"))
    send.assert_not_awaited()
