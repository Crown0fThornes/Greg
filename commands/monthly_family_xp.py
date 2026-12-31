"""Family team scoring from the same regular XP snapshot as the reckoning board."""
import json
from pathlib import Path

import discord

from commands.counting_special import cross_country


def rank_xp_families(guild, neighbors, families=None):
    if families is None:
        families = json.loads((Path(__file__).resolve().parents[1] / "lookups" / "families.json")
                              .read_text(encoding="utf-8"))
    # Use the official XP leaderboard's sorting/eligibility. Zero balances have
    # no scoring entry; missing runners receive the usual last-place penalties.
    runners = []
    seen = set()
    for neighbor in sorted(neighbors, key=lambda record: record.XP)[::-1]:
        if int(neighbor.get_family()) != guild.id or neighbor.XP <= 0 or neighbor.ID in seen:
            continue
        member = guild.get_member(neighbor.ID)
        if member is None or member.bot:
            continue
        role_ids = {role.id for role in member.roles}
        # Match the established family lookup's order and main/honorary roles.
        family = next((entry for entry in families
                       if role_ids.intersection((entry["role_id"], entry["honorary_role_id"]))), None)
        if family is None:
            continue
        seen.add(neighbor.ID)
        runners.append(dict(id=member.id, name=member.display_name,
                            points=neighbor.XP, family=family["name"]))
    # The sixth and seventh placements decide ties. If even those sums tie,
    # keep co-winners rather than introducing an unstated raw-XP tie-break.
    teams = cross_country(runners, families, points_tiebreak=False)
    emojis = {entry["name"]: entry.get("emoji", "") for entry in families}
    for team in teams:
        team["emoji"] = emojis[team["name"]]
    return teams


def format_standings(teams):
    header = "# Family XP Standings\n-# Less points is better. 5 score, 7 place. Sixth and seventh break ties."
    if not any(team["runners"] for team in teams):
        return header + "\nNo family had a positive XP score this month."
    lines = [header]
    for team in teams:
        rank = team["rank"]
        prefix = ("🥇", "🥈", "🥉")[rank-1] if rank <= 3 else f"{rank}."
        tied_score = sum(other["score"] == team["score"] for other in teams) > 1
        tiebreak = f' (6th + 7th: {team["seven_score"] - team["score"]})' if tied_score else ""
        lines.append(f'{prefix} {team["emoji"]} **{team["name"]}** — {team["score"]}{tiebreak}')
    return "\n".join(lines)


async def announce_xp_family_standings(guild, channel, neighbors):
    teams = rank_xp_families(guild, neighbors)
    await channel.send(format_standings(teams), allowed_mentions=discord.AllowedMentions.none())
