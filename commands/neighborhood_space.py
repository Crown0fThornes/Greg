"""Shared population inputs for `$space` and the weekly health review."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Neighborhood:
    name: str
    aliases: tuple[str, ...]
    role_id: int
    waitlist_id: int
    membership_offset: int = 0


NEIGHBORHOODS = (
    Neighborhood("Pro", ("ffp", "pro"), 1024052938752151552, 1101572888437477427),
    Neighborhood("Main", ("ff", "main"), 656112994392080384, 932008962809794620),
    Neighborhood("Junior", ("ffj", "junior"), 689928709683150909, 1072605841267626025, 1),
    Neighborhood("Garden", ("ffg", "garden"), 1173325157767589988, 1172210561644232794),
    Neighborhood("Carnival", ("ffc", "carnival"), 1342329111359656008, 1342334582963568661),
    Neighborhood("Junior 2", ("ffj2", "junior2"), 1334660124639236267, 1334666607246708776),
    Neighborhood("Resort", ("ffr", "resort"), 1034248720058945577, 1072605891431514203),
)
BY_ALIAS = {alias: neighborhood for neighborhood in NEIGHBORHOODS for alias in neighborhood.aliases}
HEALTH_NEIGHBORHOODS = NEIGHBORHOODS[:5]


async def collect_space(guild, neighborhoods):
    """One live member scan; waitlist estimates still use history minus its header."""
    neighborhoods = tuple(neighborhoods)
    counts = {}
    for neighborhood in neighborhoods:
        if guild.get_role(neighborhood.role_id) is None:
            raise ValueError(f"Can't find the {neighborhood.name} membership role.")
        counts[neighborhood.role_id] = neighborhood.membership_offset
    async for member in guild.fetch_members(limit=None):
        for role in member.roles:
            if role.id in counts:
                counts[role.id] += 1
    values = []
    for neighborhood in neighborhoods:
        channel = await guild.fetch_channel(neighborhood.waitlist_id)
        rows = 0
        async for _ in channel.history(limit=None):
            rows += 1
        values.append((neighborhood, counts[neighborhood.role_id], max(0, rows - 1)))
    return values
