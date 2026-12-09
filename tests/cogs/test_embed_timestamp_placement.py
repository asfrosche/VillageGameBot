"""Discord timestamp tags must sit in embed descriptions or field values.

Discord shows raw text for <t:...> inside an embed footer, so these tests check
that the tags land in a field or description and never in the footer.
"""

import asyncio
import re
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import discord

from cogs import actions_logging_cog
from cogs import utility_cog

TS_PAIR = re.compile(r"^<t:\d+:R> • <t:\d+:T>$")


def _interaction():
    interaction = MagicMock()
    interaction.user.display_name = "Mod"
    interaction.response.is_done.return_value = False
    interaction.response.edit_message = AsyncMock()
    interaction.message.edit = AsyncMock()
    return interaction


def _updated_view(updates=(("Approved", 0x00FF00),)):
    """Build an ActionButtons view inside a running loop and apply each update."""

    async def go():
        user_msg, log_msg = MagicMock(), MagicMock()
        user_msg.edit = AsyncMock()
        log_msg.edit = AsyncMock()
        view = actions_logging_cog.ActionButtons(
            user_msg, log_msg, discord.Embed(title="User"), discord.Embed(title="Log")
        )
        for status, color in updates:
            await view.update_embed(_interaction(), status, color)
        return view

    return asyncio.run(go())


class TestUpdatedField:
    def test_timestamp_moves_from_footer_to_updated_field(self):
        view = _updated_view()
        for embed in (view.user_embed_obj, view.log_embed_obj):
            assert "<t:" not in (embed.footer.text or "")
            fields = {f.name: f.value for f in embed.fields}
            assert "Updated" in fields
            assert TS_PAIR.match(fields["Updated"]), fields["Updated"]

    def test_footer_keeps_status_and_user(self):
        view = _updated_view([("Approved", 0x00FF00)])
        assert view.log_embed_obj.footer.text == "Approved • by Mod"

    def test_repeated_update_replaces_field_instead_of_duplicating(self):
        view = _updated_view([("Approved", 0x00FF00), ("Denied", 0xFF0000)])
        names = [f.name for f in view.log_embed_obj.fields]
        assert names.count("Updated") == 1
        assert view.log_embed_obj.footer.text == "Denied • by Mod"

    def test_helper_keeps_other_fields(self):
        embed = discord.Embed()
        embed.add_field(name="Item", value="Sword", inline=True)
        actions_logging_cog._set_updated_field(embed, 1700000000)
        actions_logging_cog._set_updated_field(embed, 1700000100)
        assert [f.name for f in embed.fields] == ["Item", "Updated"]
        assert embed.fields[1].value == "<t:1700000100:R> • <t:1700000100:T>"


class TestKillsSingleEntry:
    def _cog_and_ctx(self, logged_at):
        os_cat = MagicMock(spec=discord.CategoryChannel)
        os_cat.name = "OVERSEER"
        ctx = MagicMock()
        ctx.guild.id = 1
        ctx.guild.categories = [os_cat]
        ctx.channel.category = os_cat
        ctx.author.guild_permissions.administrator = True
        ctx.send = AsyncMock()
        member = MagicMock(spec=discord.Member)
        member.id = 123
        member.display_name = "Bob"
        guild_data = {"kill_log": {"m:123:1": {"killed_by": "Alice", "logged_at": logged_at}}}
        return utility_cog.Utility(MagicMock()), ctx, member, guild_data

    def test_logged_timestamp_in_description_not_footer(self, monkeypatch):
        logged_at = "2026-11-01T12:00:00+00:00"
        cog, ctx, member, guild_data = self._cog_and_ctx(logged_at)
        monkeypatch.setattr(utility_cog, "load_guild_data", lambda _gid: guild_data)
        asyncio.run(utility_cog.Utility.kills.callback(cog, ctx, member=member))

        embed = ctx.send.call_args.kwargs["embed"]
        expected = int(datetime.fromisoformat(logged_at).astimezone(timezone.utc).timestamp())
        assert f"<t:{expected}:f>" in embed.description
        assert "<t:" not in (embed.footer.text or "")

    def test_bad_logged_at_sends_without_timestamp(self, monkeypatch):
        cog, ctx, member, guild_data = self._cog_and_ctx("not-a-date")
        monkeypatch.setattr(utility_cog, "load_guild_data", lambda _gid: guild_data)
        asyncio.run(utility_cog.Utility.kills.callback(cog, ctx, member=member))

        embed = ctx.send.call_args.kwargs["embed"]
        assert "<t:" not in embed.description
        assert "**Killed by/way:** Alice" in embed.description
