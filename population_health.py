"""Population-only health review for Greg.

Integration contract: adapt the existing $space data collector to return a
sequence of Population objects, one for each participating neighborhood.
Invoke post_population_review from Greg's existing Sunday scheduler.
No Discord roles, channels, or membership data sources are invented here.
"""
from dataclasses import dataclass
from typing import Awaitable, Callable, Iterable, Mapping

CAPACITY = 30
TARGETS = {"pro": 29, "main": 29, "junior": 30, "garden": 30, "carnival": 25}
REVIEW_DAY = "Sunday"
REVIEW_TIME_ST = "18:00"
TIERS = (
    ("🔴", "Critical"),
    ("🟠", "Unhealthy"),
    ("🟡", "Normal"),
    ("🟢", "Healthy"),
    ("🟣", "Thriving"),
    ("🟣*", "High Demand"),
)

@dataclass(frozen=True)
class Population:
    name: str
    members: int
    waitlisted: int

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip() or "\n" in self.name or "\r" in self.name:
            raise ValueError("Expected a single-line neighborhood name")
        if type(self.members) is not int or not 0 <= self.members <= CAPACITY:
            raise ValueError(f"{self.name}: members must be an integer from 0 to 30")
        if type(self.waitlisted) is not int or self.waitlisted < 0:
            raise ValueError(f"{self.name}: waitlisted must be a nonnegative integer")

    @property
    def target(self):
        return TARGETS.get(self.name.strip().casefold(), CAPACITY)

    @property
    def tier(self):
        delta = self.members + self.waitlisted - self.target
        return _tier_for_delta(delta)


def _tier_for_delta(delta: int, *, scale: int = 1) -> tuple[str, str]:
    if delta <= -6 * scale:
        return TIERS[0]
    if delta <= -3 * scale:
        return TIERS[1]
    if delta <= 0:
        return TIERS[2]
    if delta <= 3 * scale:
        return TIERS[3]
    if delta <= 6 * scale:
        return TIERS[4]
    return TIERS[5]


def community_tier(rows: Iterable[Population]) -> tuple[str, str]:
    """Apply the shared tier cutoffs to the combined population and target."""
    rows = tuple(rows)
    if len(rows) != len(TARGETS) or {row.name.strip().casefold() for row in rows} != TARGETS.keys():
        raise ValueError("Community status requires all five neighborhoods")
    delta = sum(row.members + row.waitlisted - row.target for row in rows)
    return _tier_for_delta(delta, scale=len(rows))


def format_review(populations: Iterable[Population], *, logos: Mapping[str, str] | None = None) -> str:
    rows = tuple(populations)
    if not rows:
        raise ValueError("No neighborhood population data returned by $space")
    if len({row.name.strip().casefold() for row in rows}) != len(rows):
        raise ValueError("Duplicate neighborhoods in population snapshot")
    lines = ["# Population Health Status Report"]
    for row in rows:
        emoji, tier = row.tier
        logo = f"{logos[row.name]} " if logos and row.name in logos else ""
        waiting = f" + {row.waitlisted} waitlisted" if row.waitlisted else ""
        lines.append(f"{logo}**{row.name}:** {emoji} {tier} ({row.members}/{row.target} members{waiting})")
    if {row.name.strip().casefold() for row in rows} == TARGETS.keys():
        emoji, tier = community_tier(rows)
        lines.extend(["", f"**Overall FF Status:** {emoji} {tier}"])
    message = "\n".join(lines)
    if len(message) > 2000:
        raise ValueError("Population review exceeds Discord's message length limit")
    return message


async def post_population_review(
    get_population: Callable[[], Awaitable[Iterable[Population]]],
    send: Callable[[str], Awaitable[object]],
    *, logos: Mapping[str, str] | None = None,
) -> str:
    """Get a live snapshot via the $space collector, then post a single review.

    Let collection or send errors propagate to Greg's scheduler. Do not report
    missing values as zero. The adapter must raise on incomplete data and use
    the same neighborhood scope and waitlist definitions as $space.
    The scheduler is responsible for one invocation per Sunday and retries.
    """
    message = format_review(await get_population(), logos=logos)
    await send(message)
    return message
