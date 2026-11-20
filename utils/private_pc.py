"""Private PC shop item: naming and channel creation.

A private PC is built from the rolechats of the two players involved, the same way
`.newpc private <name> #rc1 #rc2` builds a channel. Every player and sponsor in those
rolechats is added. The channel name is the two alive players' usernames, each reversed,
joined with a dash. For example, alive players `coconut` and `falcon` give `tunococ-noclaf`.
"""
from __future__ import annotations

import re
from datetime import datetime

import discord


def _reversible_username(username: str | None) -> str:
    """Lowercase, keep only characters Discord allows in channel names, then reverse."""
    cleaned = re.sub(r"[^a-z0-9_-]", "", (username or "").lower())
    return cleaned[::-1] or "player"


def private_pc_name(first_username: str, second_username: str) -> str:
    """Channel name for two players: reversed usernames joined with a dash, in the order given."""
    return f"{_reversible_username(first_username)}-{_reversible_username(second_username)}"


def unique_channel_name(existing_names, base: str) -> str:
    """Return *base*, or *base-2*, *base-3*, ... if that name is already taken."""
    taken = {name.lower() for name in existing_names}
    if base.lower() not in taken:
        return base
    number = 2
    while f"{base}-{number}".lower() in taken:
        number += 1
    return f"{base}-{number}"


def _has_any(member: discord.Member, roles) -> bool:
    return any(role is not None and role in member.roles for role in roles)


def alive_players_in(rolechats, alive_role) -> list:
    """Alive, non-bot members found across *rolechats*, in rolechat order, without repeats."""
    if alive_role is None:
        return []
    found, seen = [], set()
    for rolechat in rolechats:
        for member in rolechat.members:
            if member.bot or member.id in seen or alive_role not in member.roles:
                continue
            seen.add(member.id)
            found.append(member)
    return found


async def create_private_pc(
    guild: discord.Guild,
    category: discord.CategoryChannel,
    rolechats: list,
    roles: dict,
    log_channel: discord.TextChannel | None = None,
) -> discord.TextChannel | None:
    """Create the private PC in *category* from the members of *rolechats*.

    *roles* maps "alive", "dead", "alt" and "sponsor" to discord roles (or None).
    Returns None when fewer than two alive players are found in the rolechats.
    Behaves like `.newpc private`: players get a "Joins" message and a log entry,
    sponsors only get access.
    """
    alive_players = alive_players_in(rolechats, roles.get("alive"))
    if len(alive_players) < 2:
        return None
    first, second = alive_players[0], alive_players[1]

    name = unique_channel_name(
        [channel.name for channel in guild.text_channels],
        private_pc_name(first.name, second.name),
    )
    channel = await category.create_text_channel(name=name)
    await channel.set_permissions(guild.default_role, read_messages=False)
    await channel.send(
        f"🔒 {first.mention} and {second.mention} opened a private channel."
    )

    player_roles = [roles.get("alive"), roles.get("dead"), roles.get("alt")]
    sponsor_role = roles.get("sponsor")
    seen = set()
    for rolechat in rolechats:
        for member in rolechat.members:
            if member.bot or member.id in seen:
                continue
            if _has_any(member, player_roles):
                seen.add(member.id)
                await channel.set_permissions(member, read_messages=True, send_messages=True)
                await channel.send(f"{member.mention} Joins")
                if log_channel is not None:
                    embed = discord.Embed(
                        title="Member added",
                        description=f"{member.mention} `[{member.display_name}, {member.name}]`",
                        color=0xff3fb9,
                        timestamp=datetime.now(),
                    )
                    embed.add_field(name="Added To:", value=f"{channel.mention} `[{channel.name}]`", inline=False)
                    embed.set_footer(text="Village Game")
                    await log_channel.send(embed=embed)
            elif sponsor_role is not None and sponsor_role in member.roles:
                seen.add(member.id)
                await channel.set_permissions(member, read_messages=True, send_messages=True)
    return channel
