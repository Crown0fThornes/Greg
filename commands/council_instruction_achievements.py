"""Permanent Council instruction achievements from owner-marked Discord steps.

The live check reactions are the source of truth for current points. The highest
reward is stored as one non-expiring event emoji in the existing inventory.
Nothing here modifies regular XP, roles, or instruction messages.
"""
from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass
import logging
import re

import discord

from custom_types import Item, Neighbor
from id_bundle import FF

CHANNEL_ID = 1278369017643663361
MARKER_ID = 355169964027805698
COUNCIL_ROLE_ID = FF.leaders_role
CHECK = "✅"
RANK_WEIGHTS = {1: 1, 2: 2, 3: 3}
EMOJIS = ("🥚", "🐣", "🐤", "🐥", "🐔", "🐓")
PERCENTAGES = (10, 25, 40, 70)
BADGE_NAME = "Council Instruction Achievement"
LEVEL_KEY = "council_instruction_level"
REFRESH_DELAY_SECONDS = 10
log = logging.getLogger(__name__)


class IncompleteCatalog(Exception):
    """Do not award based on a partial or ambiguous view of the instructions."""


def is_check(emoji):
    """Treat the optional Unicode presentation selector as the same check."""
    return str(emoji).replace("\ufe0f", "").replace("\ufe0e", "") == CHECK


def rank_of(thread):
    if getattr(thread, "parent_id", None) != CHANNEL_ID:
        return None
    match = re.search(r"\brank\s+([123])\b", thread.name, re.IGNORECASE)
    return int(match.group(1)) if match else None


@dataclass(frozen=True)
class Step:
    rank: int
    checked_by: frozenset[int]


@dataclass(frozen=True)
class Catalog:
    steps: dict[int, Step]
    thread_ids: frozenset[int]

    @property
    def counts(self):
        counts = Counter(step.rank for step in self.steps.values())
        return {rank: counts[rank] for rank in RANK_WEIGHTS}

    @property
    def possible(self):
        return sum(RANK_WEIGHTS[step.rank] for step in self.steps.values())

    @property
    def thresholds(self):
        return (1, *(max(1, (self.possible * p + 99) // 100)
                     for p in PERCENTAGES), self.possible)

    def completed(self, user_id):
        counts = Counter(step.rank for step in self.steps.values()
                         if user_id in step.checked_by)
        return {rank: counts[rank] for rank in RANK_WEIGHTS}

    def points(self, user_id):
        return sum(RANK_WEIGHTS[step.rank] for step in self.steps.values()
                   if user_id in step.checked_by)

    def level(self, user_id):
        points = self.points(user_id)
        if not self.steps or not points:
            return 0
        if all(user_id in step.checked_by for step in self.steps.values()):
            return len(EMOJIS)
        return max((i for i, threshold in enumerate(self.thresholds[:-1], 1)
                    if points >= threshold), default=0)

    @property
    def participants(self):
        return set().union(*(step.checked_by for step in self.steps.values()))


async def collect_catalog(guild):
    """Read all three threads in full, including archived ones, before awarding."""
    if guild.id != FF.guild:
        raise IncompleteCatalog("Unexpected guild")
    parent = guild.get_channel(CHANNEL_ID)
    if parent is None:
        parent = await guild.fetch_channel(CHANNEL_ID)
    # Use current server state, not only the thread cache (archived threads are
    # normally absent from it). The instructions are public threads within the
    # private Council channel. If any cannot be read, skip the entire scan.
    threads = {thread.id: thread for thread in await guild.active_threads()
               if rank_of(thread) is not None}
    async for thread in parent.archived_threads(limit=None):
        if rank_of(thread) is not None:
            threads[thread.id] = thread
    if {rank_of(thread) for thread in threads.values()} != set(RANK_WEIGHTS):
        # The configured channel can also contain private instruction threads.
        # If not a manager, only joined archived private threads are visible.
        can_manage = parent.permissions_for(guild.me).manage_threads
        async for thread in parent.archived_threads(limit=None, private=True,
                                                    joined=not can_manage):
            if rank_of(thread) is not None:
                threads[thread.id] = thread
    by_rank = {}
    for thread in threads.values():
        rank = rank_of(thread)
        if rank in by_rank:
            raise IncompleteCatalog(f"Multiple Rank {rank} instruction threads")
        by_rank[rank] = thread
    if set(by_rank) != set(RANK_WEIGHTS):
        raise IncompleteCatalog("Cannot verify all three Council instruction threads")

    steps = {}
    for rank, thread in sorted(by_rank.items()):
        permissions = thread.permissions_for(guild.me)
        if not permissions.view_channel or not permissions.read_message_history:
            raise IncompleteCatalog(f"Cannot read Rank {rank} instruction history")
        async for message in thread.history(limit=None):
            checked = set()
            for reaction in message.reactions:
                if not is_check(reaction.emoji):
                    continue
                # Merge all matching Unicode variants and both reaction types.
                # The same person's normal and super checks count just once.
                normal = getattr(reaction, "normal_count", 0)
                burst = getattr(reaction, "burst_count", 0)
                # discord.py uses 0 for missing count_details. If Discord
                # supplies no or inconsistent breakdown, do not skip users
                # based on those hints; ask for both types.
                total = getattr(reaction, "count", 0)
                breakdown_known = normal + burst > 0 and normal + burst == total
                for kind, count in ((discord.ReactionType.normal, normal),
                                    (discord.ReactionType.burst, burst)):
                    if count or not breakdown_known:
                        checked.update([int(user.id) async for user in reaction.users(
                            limit=None, type=kind) if not user.bot])
            if MARKER_ID in checked:
                # The owner's check both identifies the step and earns credit.
                steps[message.id] = Step(rank, frozenset(checked))
    if not steps:
        raise IncompleteCatalog("No owner-marked instruction steps found")
    return Catalog(steps, frozenset(threads))


def earned_level(item):
    if item is None or item.type != "event_emoji":
        return 0
    try:
        level = int(item.values.get(LEVEL_KEY))
        if 1 <= level <= len(EMOJIS):
            return level
    except (TypeError, ValueError):
        pass
    return 0


def award(neighbor, level):
    """Replace only this achievement with a higher one, never a lower one."""
    existing = neighbor.get_item_of_name(BADGE_NAME)
    if level <= earned_level(existing):
        return existing, False
    # A new badge is displayed by default. Keep a deliberate hide preference
    # on subsequent upgrades; don't change the user's other emoji choices.
    display = "False" if existing and str(existing.values.get("display")) == "False" else "True"
    badge = Item(BADGE_NAME, "event_emoji", -1, emoji=EMOJIS[level - 1],
                 display=display, **{LEVEL_KEY: level})
    if existing is not None:
        neighbor.update_item(badge)
    else:
        neighbor.bestow_item(badge)
    return badge, True


def is_council(member):
    return member is not None and not member.bot and any(
        role.id == COUNCIL_ROLE_ID for role in member.roles)


async def apply_catalog(guild, catalog, set_nick, *, valid=lambda: True):
    """Backfill/reactivate only currently eligible Council Members' rewards."""
    for uid in sorted(catalog.participants):
        if not valid():
            return
        member = guild.get_member(uid)
        if member is None:
            try:
                member = await guild.fetch_member(uid)
            except discord.NotFound:
                continue
            except discord.HTTPException:
                log.warning("Could not verify Council member %s; will retry", uid, exc_info=True)
                continue
        if not valid():
            return
        if not is_council(member):
            continue
        neighbor = Neighbor(uid, guild.id)
        badge, upgraded = award(neighbor, catalog.level(uid))
        if badge is None:
            continue
        # Discord never permits a bot to edit the server owner's nickname.
        # Still persist the owner's earned reward, without repeated futile edits.
        if uid == getattr(guild, "owner_id", None):
            continue
        # Retry a failed nickname change on the next scan, without giving the
        # user a duplicate item. Respect hide and Invisibility Cloak.
        visible = (badge.should_display_event_emoji()
                   and not neighbor.get_item_of_name("Invisibility Cloak"))
        if upgraded or (visible and badge.get_value("emoji") not in member.display_name):
            try:
                await set_nick(member, guild)
            except Exception:
                # A nickname update is separate from the earned achievement.
                # A bad nickname, role hierarchy or API failure must not
                # prevent subsequent members from receiving their badges.
                log.warning("Could not refresh Council badge nickname for %s; will retry",
                            uid, exc_info=True)


class Coordinator:
    def __init__(self):
        self.catalog = None
        self._lock = asyncio.Lock()
        self._refresh_task = None
        self._revision = 0

    def relevant_channel(self, guild, channel_id):
        if guild is None or guild.id != FF.guild:
            return False
        if self.catalog is not None and channel_id in self.catalog.thread_ids:
            return True
        thread = guild.get_thread(channel_id)
        return thread is not None and rank_of(thread) is not None

    def request(self, guild, set_nick):
        """Coalesce rapid check reactions rather than querying 27+ messages for each."""
        self._revision += 1
        if self._refresh_task is None or self._refresh_task.done():
            self._refresh_task = asyncio.create_task(self._debounced(guild, set_nick))

    async def _debounced(self, guild, set_nick):
        try:
            while True:
                await asyncio.sleep(REFRESH_DELAY_SECONDS)
                revision = self._revision
                await self.refresh(guild, set_nick)
                if revision == self._revision:
                    return
        except Exception:
            log.exception("Council instruction reaction refresh failed")

    async def refresh(self, guild, set_nick):
        async with self._lock:
            revision = self._revision
            try:
                catalog = await collect_catalog(guild)
            except (IncompleteCatalog, discord.HTTPException):
                log.warning("Council instruction catalog not verified; no badges awarded", exc_info=True)
                return None
            if revision != self._revision:
                # A check changed midway through the scan. Never award a
                # permanent milestone using a partially stale snapshot.
                return None
            self.catalog = catalog
            await apply_catalog(guild, catalog, set_nick, valid=lambda: revision == self._revision)
            return catalog if revision == self._revision else None


coordinator = Coordinator()


def format_progress(catalog, user_id, saved_level):
    points = catalog.points(user_id)
    counts = catalog.counts
    completed = catalog.completed(user_id)
    current_level = catalog.level(user_id)
    level = max(current_level, saved_level)
    badge = EMOJIS[level - 1] if level else "None yet"
    lines = [f"# Council Instruction Progress", f"**{points}/{catalog.possible} points** | {badge}"]
    for rank in RANK_WEIGHTS:
        lines.append(f"Rank {rank}: {completed[rank]}/{counts[rank]} steps")
    if level < len(EMOJIS):
        if level == len(EMOJIS) - 1:
            lines.append(f"Next: {EMOJIS[level]} • complete all remaining steps")
        else:
            lines.append(f"Next: {EMOJIS[level]} • {catalog.thresholds[level]} points")
    if saved_level == len(EMOJIS) and current_level < saved_level:
        lines.append("Your earned rooster is permanent; new steps remain available.")
    return "\n".join(lines)
