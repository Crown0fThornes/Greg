"""Manual and weekly publication of Greg's neighborhood population review."""

from datetime import datetime, timezone
from pathlib import Path

import discord

from command_handler import AccessType, Command, CommandArgsError, Scheduled
from commands.council_recess import in_recess
from commands.neighborhood_space import HEALTH_NEIGHBORHOODS, collect_space
from id_bundle import FF
from population_health import Population, post_population_review


LEGEND_PATH = Path(__file__).resolve().parents[1] / "population-health-legend.png"


async def live_population(guild):
    rows = await collect_space(guild, HEALTH_NEIGHBORHOODS)
    return [Population(neighborhood.name, members, waitlisted)
            for neighborhood, members, waitlisted in rows]


def report_logos():
    from commands.commands import get_code_replacement
    codes = get_code_replacement(all=True)
    keys = {"Pro": "&FFP_LOGO", "Main": "&FF_LOGO", "Junior": "&FFJ_LOGO",
            "Garden": "&FFG_LOGO", "Carnival": "&FFC_LOGO"}
    return {name: codes[key] for name, key in keys.items()}


async def publish(guild, channel):
    async def send(message):
        legend = discord.File(LEGEND_PATH)
        try:
            return await channel.send(message, file=legend, allowed_mentions=discord.AllowedMentions.none())
        finally:
            legend.close()
    await post_population_review(lambda: live_population(guild), send, logos=report_logos())


@Command(AccessType.PRIVILEGED, desc="Check live neighborhood population health, including during recess")
async def health(activator, context):
    if context.guild is None or context.guild.id != FF.guild or context.args:
        raise CommandArgsError("Use `$health` with no arguments in a Council channel.")
    if context.channel.permissions_for(context.guild.default_role).view_channel:
        raise CommandArgsError("Use `$health` in a private Council channel.")
    await publish(context.guild, context.channel)


async def post_weekly(client, *, now=None):
    now = now or datetime.now(timezone.utc)
    # This report should not post at all during recess, even without mentions.
    if in_recess(now):
        return
    guild = client.get_guild(FF.guild)
    if guild is None:
        return
    channel = await guild.fetch_channel(FF.leaders_bot_channel)
    if channel.permissions_for(guild.default_role).view_channel:
        raise ValueError("The population report needs a private Council channel.")
    await publish(guild, channel)


@Scheduled("18:00", day_of_week=6, timezone="Etc/GMT+4",
           desc="Sunday population health review before Derby ends (outside recess)")
async def weekly_population_health(client):
    await post_weekly(client)
