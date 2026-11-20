"""Tests for the Private PC shop item: channel naming, creation, target list and the menu."""
import asyncio
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import discord
import pytest

from cogs import economy_cog
from utils import private_pc as ppc


def build_menu(*args):
    """discord.ui.View needs a running event loop, so build the menu inside one."""
    async def inner():
        return economy_cog.private_pc_menu(*args)
    return asyncio.run(inner())


def role(name):
    r = MagicMock()
    r.name = name
    return r


def member(name, roles=(), bot=False, member_id=1, display=None):
    m = MagicMock(spec=discord.Member)
    m.name = name
    m.display_name = display or name
    m.mention = f"@{name}"
    m.id = member_id
    m.bot = bot
    m.roles = list(roles)
    return m


# ── naming ─────────────────────────────────────────────────────────────────

class TestPrivatePcName:
    def test_example_from_request(self):
        # coconut opens a PC with falcon -> tunococ-noclaf
        assert ppc.private_pc_name("coconut", "falcon") == "tunococ-noclaf"

    def test_initiator_comes_first(self):
        assert ppc.private_pc_name("falcon", "coconut") == "noclaf-tunococ"

    def test_strips_characters_discord_rejects(self):
        # "Cool.Name!" -> "coolname" -> "emanloc"; "Ok Person" -> "okperson" -> "nosrepko"
        assert ppc.private_pc_name("Cool.Name!", "Ok Person") == "emanlooc-nosrepko"

    def test_keeps_underscores_and_dashes(self):
        assert ppc.private_pc_name("a_b-c", "x") == "c-b_a-x"

    def test_empty_username_falls_back_to_player(self):
        assert ppc.private_pc_name("", "falcon") == "player-noclaf"


class TestUniqueChannelName:
    def test_returns_base_when_free(self):
        assert ppc.unique_channel_name(["general"], "tunococ-noclaf") == "tunococ-noclaf"

    def test_adds_suffix_when_taken(self):
        assert ppc.unique_channel_name(["tunococ-noclaf"], "tunococ-noclaf") == "tunococ-noclaf-2"

    def test_skips_taken_suffixes_and_ignores_case(self):
        taken = ["Tunococ-Noclaf", "tunococ-noclaf-2"]
        assert ppc.unique_channel_name(taken, "tunococ-noclaf") == "tunococ-noclaf-3"


# ── creation ───────────────────────────────────────────────────────────────

class TestCreatePrivatePc:
    def _guild(self, members=(), name_taken=()):
        guild = MagicMock()
        guild.members = list(members)
        guild.default_role = MagicMock()
        guild.text_channels = []
        for taken in name_taken:
            existing = MagicMock()
            existing.name = taken
            guild.text_channels.append(existing)
        return guild

    def _category(self):
        channel = MagicMock()
        channel.set_permissions = AsyncMock()
        channel.send = AsyncMock()
        category = MagicMock()
        category.create_text_channel = AsyncMock(return_value=channel)
        return category, channel

    def _rolechat(self, *members):
        rc = MagicMock()
        rc.members = list(members)
        return rc

    def _roles(self, alive=None, dead=None, alt=None, sponsor=None):
        return {"alive": alive, "dead": dead, "alt": alt, "sponsor": sponsor}

    def test_names_channel_from_the_two_alive_players_in_both_rolechats(self):
        alive = role("Alive")
        falcon = member("falcon", roles=[alive], member_id=2)
        mono = member("mono", roles=[alive], member_id=3)
        guild = self._guild([falcon, mono])
        category, channel = self._category()
        rc_a, rc_b = self._rolechat(falcon), self._rolechat(mono)

        result = asyncio.run(ppc.create_private_pc(guild, category, [rc_a, rc_b], self._roles(alive=alive)))

        assert result is channel
        category.create_text_channel.assert_awaited_once_with(name="noclaf-onom")

    def test_name_ignores_who_opened_it_and_uses_alive_role_only(self):
        alive, sponsor_role = role("Alive"), role("Sponsor")
        sponsor = member("done", roles=[sponsor_role], member_id=1)
        falcon = member("falcon", roles=[alive], member_id=2)
        mono = member("mono", roles=[alive], member_id=3)
        guild = self._guild([sponsor, falcon, mono])
        category, channel = self._category()
        rc_a = self._rolechat(sponsor, falcon)
        rc_b = self._rolechat(mono)

        asyncio.run(ppc.create_private_pc(guild, category, [rc_a, rc_b], self._roles(alive=alive, sponsor=sponsor_role)))

        category.create_text_channel.assert_awaited_once_with(name="noclaf-onom")

    def test_adds_every_player_and_sponsor_in_both_rolechats(self):
        alive, dead, sponsor_role = role("Alive"), role("Dead"), role("Sponsor")
        falcon = member("falcon", roles=[alive], member_id=2)
        ghost = member("ghost", roles=[dead], member_id=3)
        mono = member("mono", roles=[alive], member_id=4)
        sponsor_a = member("sp1", roles=[sponsor_role], member_id=5)
        sponsor_b = member("sp2", roles=[sponsor_role], member_id=6)
        outsider_sponsor = member("sp3", roles=[sponsor_role], member_id=7)
        category, channel = self._category()
        rc_a = self._rolechat(falcon, ghost, sponsor_a)
        rc_b = self._rolechat(mono, sponsor_b)
        guild = self._guild([falcon, ghost, mono, sponsor_a, sponsor_b, outsider_sponsor])

        asyncio.run(ppc.create_private_pc(
            guild, category, [rc_a, rc_b], self._roles(alive=alive, dead=dead, sponsor=sponsor_role)))

        granted = {call.args[0] for call in channel.set_permissions.await_args_list if call.args}
        assert {falcon, ghost, mono, sponsor_a, sponsor_b} <= granted
        assert outsider_sponsor not in granted

    def test_players_get_joins_message_and_log_entry_sponsors_do_not(self):
        alive, sponsor_role = role("Alive"), role("Sponsor")
        falcon = member("falcon", roles=[alive], member_id=2)
        mono = member("mono", roles=[alive], member_id=4)
        sponsor = member("sp1", roles=[sponsor_role], member_id=3)
        category, channel = self._category()
        log_channel = MagicMock()
        log_channel.send = AsyncMock()
        guild = self._guild([falcon, mono, sponsor])
        rc = self._rolechat(falcon, mono, sponsor)

        asyncio.run(ppc.create_private_pc(
            guild, category, [rc], self._roles(alive=alive, sponsor=sponsor_role), log_channel))

        texts = [c.args[0] for c in channel.send.await_args_list if c.args]
        assert any(t == f"{falcon.mention} Joins" for t in texts)
        assert not any("sp1" in t and "Joins" in t for t in texts)
        assert any(t == f"{mono.mention} Joins" for t in texts)
        assert log_channel.send.await_count == 2  # one log entry per player, none for the sponsor

    def test_bots_are_skipped(self):
        alive = role("Alive")
        falcon = member("falcon", roles=[alive], member_id=2)
        mono = member("mono", roles=[alive], member_id=3)
        bot = member("bot", roles=[alive], bot=True, member_id=4)
        category, channel = self._category()
        guild = self._guild([falcon, mono, bot])
        rc = self._rolechat(bot, falcon, mono)

        asyncio.run(ppc.create_private_pc(guild, category, [rc], self._roles(alive=alive)))

        granted = {call.args[0] for call in channel.set_permissions.await_args_list if call.args}
        assert bot not in granted
        category.create_text_channel.assert_awaited_once_with(name="noclaf-onom")

    def test_fewer_than_two_alive_players_creates_nothing(self):
        alive = role("Alive")
        falcon = member("falcon", roles=[alive], member_id=2)
        category, channel = self._category()
        guild = self._guild([falcon])
        rc = self._rolechat(falcon)

        result = asyncio.run(ppc.create_private_pc(guild, category, [rc], self._roles(alive=alive)))

        assert result is None
        category.create_text_channel.assert_not_awaited()

    def test_default_role_cannot_read(self):
        alive = role("Alive")
        falcon = member("falcon", roles=[alive], member_id=2)
        mono = member("mono", roles=[alive], member_id=3)
        category, channel = self._category()
        guild = self._guild([falcon, mono])
        asyncio.run(ppc.create_private_pc(
            guild, category, [self._rolechat(falcon, mono)], self._roles(alive=alive)))
        first_call = channel.set_permissions.await_args_list[0]
        assert first_call.args[0] is guild.default_role
        assert first_call.kwargs == {"read_messages": False}

    def test_name_collision_gets_suffix(self):
        alive = role("Alive")
        falcon = member("falcon", roles=[alive], member_id=2)
        mono = member("mono", roles=[alive], member_id=3)
        guild = self._guild([falcon, mono], name_taken=["noclaf-onom"])
        category, channel = self._category()
        asyncio.run(ppc.create_private_pc(
            guild, category, [self._rolechat(falcon), self._rolechat(mono)], self._roles(alive=alive)))
        category.create_text_channel.assert_awaited_once_with(name="noclaf-onom-2")


# ── economy cog helpers ────────────────────────────────────────────────────

class TestTargetsAndOpening:
    def _guild(self, members, alive_role):
        guild = MagicMock()
        guild.members = members
        guild.roles = [alive_role]
        return guild

    def test_targets_are_other_alive_players_sorted(self):
        alive = role("Alive")
        author = member("coconut", roles=[alive], member_id=1)
        zed = member("zed", roles=[alive], member_id=2, display="Zed")
        adam = member("adam", roles=[alive], member_id=3, display="adam")
        dead = member("ghost", member_id=4)
        bot = member("bot", roles=[alive], bot=True, member_id=5)
        guild = self._guild([author, zed, adam, dead, bot], alive)
        targets = economy_cog.private_pc_targets(guild, {"alive_role_name": "Alive"}, author)
        assert [m.name for m in targets] == ["adam", "zed"]

    def test_missing_alive_role_reports_error(self):
        guild = MagicMock()
        guild.roles = []
        result = economy_cog.private_pc_targets(guild, {"alive_role_name": "Alive"}, member("x"))
        assert isinstance(result, str) and "Alive" in result

    def test_no_other_players_reports_error(self):
        alive = role("Alive")
        author = member("coconut", roles=[alive], member_id=1)
        guild = self._guild([author], alive)
        result = economy_cog.private_pc_targets(guild, {"alive_role_name": "Alive"}, author)
        assert isinstance(result, str)

    def test_open_refuses_target_who_is_not_alive(self, monkeypatch):
        alive = role("Alive")
        target = member("falcon", member_id=2)  # no alive role
        guild = self._guild([target], alive)
        ok, text = asyncio.run(economy_cog.open_private_pc_with(
            guild, {"alive_role_name": "Alive"}, member("coconut", member_id=1), target))
        assert ok is False and "no longer" in text

    def test_open_reports_missing_category(self, monkeypatch):

        async def no_category(guild, guild_data, kind):
            return None

        monkeypatch.setattr(economy_cog, "get_pc_category", no_category)
        alive = role("Alive")
        target = member("falcon", roles=[alive], member_id=2)
        guild = self._guild([target], alive)
        ok, text = asyncio.run(economy_cog.open_private_pc_with(
            guild, {"alive_role_name": "Alive"}, member("coconut", member_id=1), target))
        assert ok is False and "category" in text.lower()

    def test_open_success_reports_channel(self, monkeypatch):
        alive = role("Alive")
        channel = MagicMock()
        channel.mention = "#tunococ-noclaf"

        async def category_with_room(guild, guild_data, kind):
            return MagicMock()

        async def fake_create(guild, category, rolechats, roles, log_channel=None):
            return channel

        monkeypatch.setattr(economy_cog, "get_pc_category", category_with_room)
        monkeypatch.setattr(economy_cog, "_find_player_rolechat", lambda guild, m, data: MagicMock())
        monkeypatch.setattr(economy_cog, "create_private_pc", fake_create)
        target = member("falcon", roles=[alive], member_id=2)
        guild = self._guild([target], alive)
        ok, text = asyncio.run(economy_cog.open_private_pc_with(
            guild, {"alive_role_name": "Alive"}, member("coconut", member_id=1), target))
        assert ok is True and "#tunococ-noclaf" in text

    def test_creation_failure_is_reported_not_raised(self, monkeypatch):
        alive = role("Alive")

        async def category_with_room(guild, guild_data, kind):
            return MagicMock()

        async def failing_create(*args, **kwargs):
            raise discord.HTTPException(MagicMock(status=400, reason="x"), "full")

        monkeypatch.setattr(economy_cog, "get_pc_category", category_with_room)
        monkeypatch.setattr(economy_cog, "_find_player_rolechat", lambda guild, m, data: MagicMock())
        monkeypatch.setattr(economy_cog, "create_private_pc", failing_create)
        target = member("falcon", roles=[alive], member_id=2)
        guild = self._guild([target], alive)
        ok, text = asyncio.run(economy_cog.open_private_pc_with(
            guild, {"alive_role_name": "Alive"}, member("coconut", member_id=1), target))
        assert ok is False and "Could not" in text

    def test_missing_rolechat_for_either_player_refuses_and_names_them(self, monkeypatch):
        alive = role("Alive")

        async def category_with_room(guild, guild_data, kind):
            return MagicMock()

        def rolechat_only_for_target(guild, m, data):
            return MagicMock() if m.name == "falcon" else None

        monkeypatch.setattr(economy_cog, "get_pc_category", category_with_room)
        monkeypatch.setattr(economy_cog, "_find_player_rolechat", rolechat_only_for_target)
        target = member("falcon", roles=[alive], member_id=2)
        guild = self._guild([target], alive)
        ok, text = asyncio.run(economy_cog.open_private_pc_with(
            guild, {"alive_role_name": "Alive"}, member("coconut", member_id=1), target))
        assert ok is False and "coconut" in text

    def test_no_two_alive_players_refuses_so_item_is_refunded(self, monkeypatch):
        alive = role("Alive")

        async def category_with_room(guild, guild_data, kind):
            return MagicMock()

        async def nobody_to_name(*args, **kwargs):
            return None

        monkeypatch.setattr(economy_cog, "get_pc_category", category_with_room)
        monkeypatch.setattr(economy_cog, "_find_player_rolechat", lambda guild, m, data: MagicMock())
        monkeypatch.setattr(economy_cog, "create_private_pc", nobody_to_name)
        target = member("falcon", roles=[alive], member_id=2)
        guild = self._guild([target], alive)
        ok, text = asyncio.run(economy_cog.open_private_pc_with(
            guild, {"alive_role_name": "Alive"}, member("coconut", member_id=1), target))
        assert ok is False and "two alive players" in text


class TestSponsorSameRolechat:
    def test_sponsor_picking_player_from_own_rolechat_is_refused_with_reason(self, monkeypatch):
        alive = role("Alive")
        sponsor_role = role("Sponsor")
        sponsor = member("done", roles=[sponsor_role], member_id=1)
        target = member("falcon", roles=[alive], member_id=2)

        async def category_with_room(guild, guild_data, kind):
            return MagicMock()

        shared = MagicMock()
        monkeypatch.setattr(economy_cog, "get_pc_category", category_with_room)
        monkeypatch.setattr(economy_cog, "_find_player_rolechat", lambda guild, m, data: shared)
        guild = TestTargetsAndOpening()._guild([target], alive)
        ok, text = asyncio.run(economy_cog.open_private_pc_with(
            guild, {"alive_role_name": "Alive"}, sponsor, target))
        assert ok is False and "same rolechat" in text


class TestUseAnnouncement:
    def test_success_posts_in_used_rolechat_and_logs(self, monkeypatch):
        alive = role("Alive")
        channel = MagicMock()
        channel.mention = "#noclaf-onom"

        async def category_with_room(guild, guild_data, kind):
            return MagicMock()

        async def fake_create(guild, category, rolechats, roles, log_channel=None):
            return channel

        used_in = MagicMock()
        used_in.mention = "#noclaf"
        used_in.send = AsyncMock()
        log = AsyncMock()

        monkeypatch.setattr(economy_cog, "get_pc_category", category_with_room)
        monkeypatch.setattr(economy_cog, "_find_player_rolechat", lambda guild, m, data: MagicMock())
        monkeypatch.setattr(economy_cog, "create_private_pc", fake_create)
        monkeypatch.setattr(economy_cog, "_log_economy", log)
        target = member("mono", roles=[alive], member_id=2)
        guild = TestTargetsAndOpening()._guild([target], alive)
        ok, _ = asyncio.run(economy_cog.open_private_pc_with(
            guild, {"alive_role_name": "Alive"}, member("falcon", member_id=1), target,
            used_in=used_in, item_name="Private PC"))

        assert ok is True
        used_in.send.assert_awaited_once()
        announced = used_in.send.await_args.args[0]
        assert "Private PC" in announced and "@mono" in announced and "#noclaf-onom" in announced
        log.assert_awaited_once()
        assert log.await_args.kwargs["action"] == "Private PC Opened"

    def test_no_announcement_without_used_in(self, monkeypatch):
        alive = role("Alive")
        channel = MagicMock()
        channel.mention = "#noclaf-onom"

        async def category_with_room(guild, guild_data, kind):
            return MagicMock()

        async def fake_create(*args, **kwargs):
            return channel

        log = AsyncMock()
        monkeypatch.setattr(economy_cog, "get_pc_category", category_with_room)
        monkeypatch.setattr(economy_cog, "_find_player_rolechat", lambda guild, m, data: MagicMock())
        monkeypatch.setattr(economy_cog, "create_private_pc", fake_create)
        monkeypatch.setattr(economy_cog, "_log_economy", log)
        target = member("mono", roles=[alive], member_id=2)
        guild = TestTargetsAndOpening()._guild([target], alive)
        asyncio.run(economy_cog.open_private_pc_with(
            guild, {"alive_role_name": "Alive"}, member("falcon", member_id=1), target))
        log.assert_not_awaited()


class TestPrivatePcMenu:
    def test_pages_of_25_with_a_select_per_page(self):
        invoker = member("coconut", member_id=1)
        targets = [member(f"p{i}", member_id=100 + i) for i in range(30)]
        view = build_menu(invoker, targets, AsyncMock(), {"ok": False}, asyncio.Event())
        selects = [c for c in view.children if isinstance(c, discord.ui.Select)]
        assert [len(s.options) for s in selects] == [25, 5]
        assert selects[0].placeholder.endswith("(1/2)")

    def test_choosing_a_player_runs_on_pick_and_records_result(self):
        invoker = member("coconut", member_id=1)
        target = member("falcon", member_id=2)
        on_pick = AsyncMock(return_value=(True, "done"))
        result, done = {"ok": False}, asyncio.Event()
        view = build_menu(invoker, [target], on_pick, result, done)
        select = view.children[0]
        callback = select.callback

        interaction = MagicMock()
        interaction.user = invoker
        interaction.response.edit_message = AsyncMock()
        interaction.edit_original_response = AsyncMock()
        with patch.object(discord.ui.Select, "values", new_callable=PropertyMock, return_value=["2"]):
            asyncio.run(callback(interaction))

        on_pick.assert_awaited_once_with(target)
        assert result["ok"] is True
        assert done.is_set()
        interaction.response.edit_message.assert_awaited_once()

    def test_other_users_cannot_use_the_menu(self):
        invoker = member("coconut", member_id=1)
        intruder = member("other", member_id=9)
        on_pick = AsyncMock()
        result, done = {"ok": False}, asyncio.Event()
        view = build_menu(invoker, [member("falcon", member_id=2)], on_pick, result, done)
        select = view.children[0]
        interaction = MagicMock()
        interaction.user = intruder
        interaction.response.send_message = AsyncMock()
        with patch.object(discord.ui.Select, "values", new_callable=PropertyMock, return_value=["2"]):
            asyncio.run(select.callback(interaction))
        on_pick.assert_not_awaited()
        assert not done.is_set()

    def test_second_pick_while_first_is_pending_is_refused(self):
        invoker = member("coconut", member_id=1)
        first, second = member("falcon", member_id=2), member("owl", member_id=3)
        on_pick = AsyncMock(return_value=(True, "done"))
        result, done = {"ok": False}, asyncio.Event()
        view = build_menu(invoker, [first, second], on_pick, result, done)
        select = view.children[0]

        interaction = MagicMock()
        interaction.user = invoker
        interaction.response.edit_message = AsyncMock()
        interaction.response.send_message = AsyncMock()
        interaction.edit_original_response = AsyncMock()

        async def click_twice():
            # Second click arrives while the first pick's on_pick is still awaiting.
            with patch.object(discord.ui.Select, "values", new_callable=PropertyMock, return_value=["2"]):
                first_click = asyncio.ensure_future(select.callback(interaction))
                await asyncio.sleep(0)
            with patch.object(discord.ui.Select, "values", new_callable=PropertyMock, return_value=["3"]):
                await select.callback(interaction)
            await first_click

        asyncio.run(click_twice())

        on_pick.assert_awaited_once_with(first)
        interaction.response.send_message.assert_awaited_once()
        assert done.is_set()


class TestShopItem:
    def test_private_pc_is_in_the_default_shop_at_1500(self):
        items = [i for i in economy_cog.DEFAULT_SHOP_ITEMS if "private pc" in i["name"].lower()]
        assert len(items) == 1
        assert items[0]["price"] == 1500
