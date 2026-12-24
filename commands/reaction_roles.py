"""Grant Friendly Farmers' configured reaction roles without scanning on each click."""

import asyncio
from collections import defaultdict
import logging
import re
import time

import discord

from id_bundle import FF

PANEL_CHANNEL_ID = 827632354365014036
CONFIG_CHANNEL_ID = 1531039785047687299
REPAIR_MINUTES = 15
CLEAR_EMOJI = "❌"
log = logging.getLogger(__name__)
_CUSTOM_EMOJI = re.compile(r"<a?:[^:>]+:([0-9]+)>")
# Do not turn a reaction into an entry point for guild administration or moderation.
_STAFF_PERMISSIONS = (
    "administrator", "manage_guild", "manage_roles", "manage_channels",
    "manage_webhooks", "kick_members", "ban_members", "moderate_members",
    "manage_messages", "manage_threads",
)


def emoji_key(emoji):
    if getattr(emoji, "id", None) is not None:
        return int(emoji.id)
    value = str(emoji)
    match = _CUSTOM_EMOJI.fullmatch(value)
    return int(match[1]) if match else value.replace("\N{VARIATION SELECTOR-16}", "")


def parse_mapping(content):
    parts = content.split()
    if len(parts) != 3:
        return None
    message, emoji, role = parts
    if not (message.isascii() and message.isdecimal()
            and role.isascii() and role.isdecimal()
            and 0 < len(message) <= 20 and 0 < len(role) <= 20):
        return None
    if not (0 < int(message) < 2**64 and 0 < int(role) < 2**64):
        return None
    key = emoji_key(emoji)
    return None if key == CLEAR_EMOJI else (int(message), key, int(role))


class ReactionRoles:
    def __init__(self):
        self.mapping = {}
        self.generation = 0
        self.cache_until = 0
        self.config_lock = asyncio.Lock()
        self.repair_lock = asyncio.Lock()
        self.member_locks = tuple(asyncio.Lock() for _ in range(32))
        self.repair_clears = None

    def invalidate(self, guild_id, channel_id):
        if guild_id == FF.guild and channel_id == CONFIG_CHANNEL_ID:
            self.generation += 1
            self.mapping = {}
            self.cache_until = 0

    @staticmethod
    async def channel(guild, channel_id):
        return guild.get_channel(channel_id) or await guild.fetch_channel(channel_id)

    @staticmethod
    def assignable(guild, role_id, author_ids):
        role = guild.get_role(role_id)
        if role is None or guild.me is None or not guild.me.guild_permissions.manage_roles:
            return None
        if not role.is_assignable() or any(getattr(role.permissions, flag) for flag in _STAFF_PERMISSIONS):
            return None
        for uid in author_ids:
            author = guild.get_member(uid)
            if author is not None and author.guild_permissions.manage_roles:
                if author.id == guild.owner_id or author.top_role > role:
                    return role
        return None

    async def mappings(self, guild, *, refresh=False):
        if guild.id != FF.guild:
            return {}
        async with self.config_lock:
            if not refresh and self.cache_until > time.monotonic():
                return self.mapping
            generation = self.generation
            grouped = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
            try:
                channel = await self.channel(guild, CONFIG_CHANNEL_ID)
                async for row in channel.history(limit=None):
                    if row.webhook_id is not None:
                        continue
                    rule = parse_mapping(row.content)
                    if rule:
                        message, emoji, role = rule
                        grouped[message][emoji][role].add(row.author.id)
            except discord.HTTPException:
                log.warning("Reaction role configuration unavailable", exc_info=True)
                if generation == self.generation:
                    self.mapping = {}
                    self.cache_until = time.monotonic() + 30
                raise
            if generation != self.generation:
                return {}
            self.mapping = dict(grouped)
            self.cache_until = time.monotonic() + REPAIR_MINUTES * 60
            return self.mapping

    def lock_for(self, member):
        return self.member_locks[member.id % len(self.member_locks)]

    async def grant(self, guild, member, message_id, key, role_id, *, from_repair=False):
        async with self.lock_for(member):
            if from_repair and (message_id, member.id) in self.repair_clears:
                return False
            if member.bot or member.get_role(role_id) is not None:
                return False
            sources = self.mapping.get(message_id, {}).get(key, {}).get(role_id, ())
            role = self.assignable(guild, role_id, sources)
            if role is None:
                return False
            try:
                await member.add_roles(role, reason="Configured reaction role")
                return True
            except discord.HTTPException:
                log.warning("Could not grant reaction role %s", role_id, exc_info=True)
                return False

    def clearable_roles(self, guild, message_id):
        roles = {}
        for bindings in self.mapping.get(message_id, {}).values():
            for role_id, sources in bindings.items():
                role = self.assignable(guild, role_id, sources)
                if role is not None:
                    roles[role_id] = role
        return roles

    async def roles_claimed_elsewhere(self, guild, panel, message_id, user_id, candidates):
        if not candidates:
            return set()
        retained = set()
        for mid, bindings in self.mapping.items():
            if mid == message_id:
                continue
            matching = {}
            for key, role_sources in bindings.items():
                roles = {
                    role_id for role_id, sources in role_sources.items()
                    if role_id in candidates and role_id not in retained
                    and self.assignable(guild, role_id, sources) is not None
                }
                if roles:
                    matching[key] = roles
            if not matching:
                continue
            try:
                post = await panel.fetch_message(mid)
            except discord.NotFound:
                continue  # A deleted post cannot hold a reaction.
            for reaction in post.reactions:
                roles = matching.get(emoji_key(reaction.emoji), set()) - retained
                if not roles:
                    continue
                async for user in reaction.users(limit=None):
                    if user.id == user_id:
                        retained.update(roles)
                        break
            if retained == candidates:
                break
        return retained

    async def clear(self, guild, panel, member, message_id):
        async with self.lock_for(member):
            if member.bot:
                return
            roles = self.clearable_roles(guild, message_id)
            if not roles:
                return
            if self.repair_clears is not None:
                self.repair_clears.add((message_id, member.id))
            # Keep the member's ❌ in place until all steps succeed, so a failed
            # or offline clear can be retried by the normal repair pass.
            if not panel.permissions_for(guild.me).manage_messages:
                log.warning("Reaction-role clears require Manage Messages in channel %s", PANEL_CHANNEL_ID)
                return
            try:
                generation = self.generation
                post = await panel.fetch_message(message_id)
                control = next((r for r in post.reactions if emoji_key(r.emoji) == CLEAR_EMOJI), None)
                if control is None:
                    return
                async for user in control.users(limit=None):
                    if user.id == member.id:
                        break
                else:
                    return
                held = {rid for rid in roles if member.get_role(rid) is not None}
                retained = await self.roles_claimed_elsewhere(guild, panel, message_id, member.id, held)
                if generation != self.generation:
                    return
                for reaction in post.reactions:
                    if emoji_key(reaction.emoji) != CLEAR_EMOJI:
                        await post.remove_reaction(reaction.emoji, member)
                if generation != self.generation:
                    return
                still_eligible = self.clearable_roles(guild, message_id)
                for rid in sorted(held - retained):
                    if rid in still_eligible:
                        await member.remove_roles(still_eligible[rid], reason="Member chose ❌ on a reaction-role post")
                await post.remove_reaction(CLEAR_EMOJI, member)
            except discord.HTTPException:
                log.warning("Could not complete reaction-role clear on %s; will retry", message_id, exc_info=True)

    async def on_reaction(self, reaction):
        if reaction.guild_id != FF.guild or reaction.channel_id != PANEL_CHANNEL_ID:
            return
        member = reaction.member
        if member is None or member.bot:
            return
        try:
            mapping = await self.mappings(member.guild)
        except discord.HTTPException:
            return
        key = emoji_key(reaction.emoji)
        if key == CLEAR_EMOJI and self.clearable_roles(member.guild, reaction.message_id):
            try:
                panel = await self.channel(member.guild, PANEL_CHANNEL_ID)
            except discord.HTTPException:
                return True
            await self.clear(member.guild, panel, member, reaction.message_id)
            return True
        for role_id in mapping.get(reaction.message_id, {}).get(key, {}):
            await self.grant(member.guild, member, reaction.message_id, key, role_id)

    async def repair(self, guild):
        if guild.id != FF.guild:
            return 0
        async with self.repair_lock:
            self.repair_clears = set()
            try:
                return await self._repair(guild)
            finally:
                self.repair_clears = None

    async def _repair(self, guild):
        mapping = await self.mappings(guild, refresh=True)
        if not mapping:
            return 0
        panel = await self.channel(guild, PANEL_CHANNEL_ID)
        granted = 0
        looked_up = {}
        repaired = set()

        async def current_member(user):
            if user.bot:
                return None
            member = guild.get_member(user.id) or looked_up.get(user.id)
            if member is None and user.id not in looked_up:
                try:
                    member = await guild.fetch_member(user.id)
                except discord.NotFound:
                    pass
                except discord.HTTPException:
                    log.warning("Could not look up a reaction-role member", exc_info=True)
                looked_up[user.id] = member
            return member

        for mid, bindings in mapping.items():
            if not self.clearable_roles(guild, mid):
                continue
            try:
                message = await panel.fetch_message(mid)
            except discord.NotFound:
                continue
            except discord.HTTPException:
                log.warning("Could not read reaction role message %s", mid, exc_info=True)
                continue
            clear_control = next((r for r in message.reactions if emoji_key(r.emoji) == CLEAR_EMOJI), None)
            if panel.permissions_for(guild.me).manage_messages:
                try:
                    if clear_control is None or not clear_control.me:
                        await message.add_reaction(CLEAR_EMOJI)
                except discord.HTTPException:
                    log.warning("Could not seed ❌ on reaction role message %s", mid, exc_info=True)
            if clear_control is not None:
                try:
                    async for user in clear_control.users(limit=None):
                        if not user.bot:
                            self.repair_clears.add((mid, user.id))
                        member = await current_member(user)
                        if member is not None:
                            await self.clear(guild, panel, member, mid)
                except discord.HTTPException:
                    # Without the clear list, do not restore roles from this post.
                    log.warning("Could not read pending clears on %s", mid, exc_info=True)
                    continue
            for reaction in message.reactions:
                key = emoji_key(reaction.emoji)
                role_ids = [
                    role_id for role_id, sources in bindings.get(key, {}).items()
                    if self.assignable(guild, role_id, sources) is not None
                ]
                if not role_ids:
                    continue
                try:
                    async for user in reaction.users(limit=None):
                        member = await current_member(user)
                        if member is not None:
                            for role_id in role_ids:
                                pair = (member.id, role_id)
                                if pair not in repaired and await self.grant(guild, member, mid, key, role_id, from_repair=True):
                                    repaired.add(pair)
                                    granted += 1
                except discord.HTTPException:
                    log.warning("Could not read users for role reaction on %s", mid, exc_info=True)
        return granted


reaction_roles = ReactionRoles()


async def run_repair(client):
    guild = client.get_guild(FF.guild)
    if guild is None:
        return
    try:
        await reaction_roles.repair(guild)
    except discord.HTTPException:
        log.warning("Reaction role repair postponed until the next pass", exc_info=True)


async def manual_refresh(context):
    if context.guild is None or context.guild.id != FF.guild:
        return
    try:
        granted = await reaction_roles.repair(context.guild)
    except discord.HTTPException:
        await context.send("I couldn’t read the reaction-role channels. Check my channel permissions.", reply=True)
    else:
        await context.send(f"Reaction roles checked. {granted} missing role grants applied.", reply=True)
