"""Player visit requests show only Confirm Visit + Cancel (overseer copy) and Cancel (player copy).

.pcadd is admin-only and keeps the full button set on both messages.
"""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from cogs import actions_logging_cog

GUILD_DATA = dict(
    actions_log_channel_name="actions-log",
    overseer_role_name="Overseer",
    alive_role_name="Alive",
    sponsor_role_name="Sponsor",
    alt_role_name="Alt",
    dead_role_name="Dead",
    rc_category_name="RC",
    dead_rc_category_name="DeadRC",
    alt_category_name="AltRC",
    houses_category_name="Houses",
)

LOG_LABELS = {"Confirm Visit", "Cancel"}
RC_LABELS = {"Cancel"}
FULL_LOG_LABELS = {"Done", "Cancel", "Confirm Visit", "Deny"}
FULL_RC_LABELS = {"Confirm", "Cancel", "Yes", "No"}


def _labels(view):
    return {c.label for c in view.children}


def _house():
    h = MagicMock(spec=discord.TextChannel)
    h.mention = "#tower"
    h.name = "tower"
    return h


def _create_request(action_type):
    """Run the real create_visit_request and return (log_view, user_view)."""

    async def make():
        log_message = MagicMock(edit=AsyncMock())
        user_message = MagicMock(edit=AsyncMock())
        log_channel = MagicMock()
        log_channel.name = "actions-log"
        log_channel.send = AsyncMock(return_value=log_message)
        guild = MagicMock()
        guild.text_channels = [log_channel]
        guild.roles = []
        ctx = MagicMock()
        ctx.guild = guild
        ctx.author.display_name = "coconut"
        ctx.author.display_avatar.url = "https://cdn.test/a.png"
        ctx.message.created_at = datetime.now(timezone.utc)
        ctx.message.jump_url = "https://discord.test/jump"
        ctx.channel.mention = "#rc"
        ctx.channel.send = AsyncMock(return_value=user_message)
        cog = object.__new__(actions_logging_cog.ActionsLogging)
        with patch.object(actions_logging_cog, "load_guild_data", return_value=GUILD_DATA):
            await cog.create_visit_request(ctx, action_type, _house(), "tower")
        return log_message.edit.await_args.kwargs["view"], user_message.edit.await_args.kwargs["view"]

    return asyncio.run(make())


def _bare_views():
    """Views built with no keep_buttons, inside a running loop (discord.py needs one)."""

    async def make():
        log = actions_logging_cog.VisitActionView(
            user_embed=MagicMock(), log_embed=MagicMock(),
            user_embed_obj=MagicMock(), log_embed_obj=MagicMock(),
        )
        rc = actions_logging_cog.CancelOnlyView(
            user_embed=MagicMock(), log_embed=MagicMock(),
            user_embed_obj=MagicMock(), log_embed_obj=MagicMock(),
        )
        return log, rc

    return asyncio.run(make())


def _run_on_message(kind):
    """Drive the real on_message visit branch with a detected visit of the given type."""
    visit = {"house": _house(), "num": "1", "type": kind}
    alive = MagicMock()
    alive.name = "Alive"
    rc = MagicMock()
    rc.name = "RC"
    rc.mention = "#rc"
    guild = MagicMock()
    overseer = MagicMock()
    overseer.name = "Overseer"
    overseer.mention = "@Overseer"
    guild.roles = [alive, overseer]
    guild.categories = [rc]
    guild.me = MagicMock(roles=[])

    log_message = MagicMock(edit=AsyncMock(), delete=AsyncMock())
    user_message = MagicMock(edit=AsyncMock())
    log_channel = MagicMock()
    log_channel.name = "actions-log"
    log_channel.mention = "#actions-log"
    log_channel.send = AsyncMock(side_effect=[MagicMock(delete=AsyncMock()), log_message])
    guild.text_channels = [log_channel]

    message = MagicMock()
    message.author = MagicMock(bot=False, display_name="coconut")
    message.author.display_avatar.url = "https://cdn.test/a.png"
    message.author.roles = [alive]
    message.guild = guild
    message.channel = MagicMock(category=rc, mention="#rc", id=5)
    message.channel.send = AsyncMock(return_value=user_message)
    message.channel.pins = AsyncMock(return_value=[])
    message.reference = None
    message.mentions = [guild.me]
    message.role_mentions = []
    message.content = f".{kind} 1"
    message.created_at = datetime.now(timezone.utc)
    message.jump_url = "https://discord.test/jump"
    message.attachments = []

    cog = object.__new__(actions_logging_cog.ActionsLogging)
    with patch.object(actions_logging_cog, "load_guild_data", return_value=GUILD_DATA), \
            patch.object(actions_logging_cog.ActionsLogging, "_detect_visit_action", AsyncMock(return_value=visit)):
        asyncio.run(cog.on_message(message))
    return log_message.edit.await_args.kwargs["view"], user_message.edit.await_args.kwargs["view"]


class TestPlayerCommandRequests:
    def test_move_knock_renmove_renknock_home_get_the_short_layout(self):
        for action in ("move", "knock", "renmove", "renknock", "home"):
            log_view, user_view = _create_request(action)
            assert _labels(log_view) == LOG_LABELS, action
            assert _labels(user_view) == RC_LABELS, action

    def test_short_layout_keeps_working_handlers(self):
        log_view, user_view = _create_request("move")
        assert log_view.approver_only is True
        assert log_view.action_type == "move"
        assert isinstance(user_view, actions_logging_cog.CancelOnlyView)


class TestDefaultsUnchanged:
    """Views built without keep_buttons keep their full button set."""

    def test_full_log_layout_when_not_requested(self):
        log, _ = _bare_views()
        assert _labels(log) == FULL_LOG_LABELS

    def test_full_rc_layout_when_not_requested(self):
        _, rc = _bare_views()
        assert _labels(rc) == FULL_RC_LABELS


class TestDenyRemoved:
    def test_deny_is_removed_from_player_requests(self):
        log_view, _ = _create_request("knock")
        assert "Deny" not in _labels(log_view)
        assert "Done" not in _labels(log_view)


class TestChatMentionRequests:
    def test_player_chat_visit_types_get_the_short_layout(self):
        for kind in ("move", "knock", "renmove", "renknock"):
            log_view, user_view = _run_on_message(kind)
            assert _labels(log_view) == LOG_LABELS, kind
            assert _labels(user_view) == RC_LABELS, kind

    def test_pcadd_chat_request_keeps_full_layout(self):
        log_view, user_view = _run_on_message("pcadd")
        assert _labels(log_view) == FULL_LOG_LABELS
        assert _labels(user_view) == FULL_RC_LABELS
