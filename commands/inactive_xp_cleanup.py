"""Prune only FF Neighbor records with three observed level-0 Reckonings."""
import json
import logging
import os
from pathlib import Path
import stat
import tempfile

import discord

from custom_types import Neighbor

STATE_PATH = Path("data/inactive_xp_reckonings.json")
FF_GUILD = 647883751853916162
REQUIRED_RECKONINGS = 3
# The inaugural Ultra Reckoning has already happened without a pre-reset
# snapshot. Never count its all-zero aftermath as historical evidence.
FIRST_OBSERVATION_MONTH = 2027 * 12 + 1
UNKNOWN_MEMBER = 10007
log = logging.getLogger(__name__)


def _atomic_write(path, contents):
    """Keep the previous file intact if writing fails."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=path.parent,
            prefix=f".{path.name}.", delete=False
        ) as stream:
            temp = Path(stream.name)
            if path.exists():
                os.chmod(temp, stat.S_IMODE(path.stat().st_mode))
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _load_state():
    if not STATE_PATH.exists():
        return {
            "month": None, "streaks": {}, "observations": 0,
            "initial_cleanup_done": False, "last_cleanup_month": None,
        }
    state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    # Do not infer a qualifying streak from malformed or corrupt state.
    if (
        not isinstance(state, dict)
        or type(state.get("month")) is not int
        or not isinstance(state.get("streaks"), dict)
        or type(state.get("observations")) is not int
        or not 1 <= state["observations"] <= REQUIRED_RECKONINGS
        or type(state.get("initial_cleanup_done")) is not bool
        or (
            state.get("last_cleanup_month") is not None
            and (type(state["last_cleanup_month"]) is not int
                 or state["last_cleanup_month"] > state["month"])
        )
        or any(
            not key.isdecimal() or type(value) is not int
            or not 1 <= value <= REQUIRED_RECKONINGS
            for key, value in state["streaks"].items()
        )
    ):
        raise ValueError("Invalid inactive XP Reckoning history")
    return state


def _save_state(state):
    _atomic_write(STATE_PATH, json.dumps(state, sort_keys=True) + "\n")


def observe_reckoning(neighbors, reckoning_date):
    """Persist the pre-reset observation once per calendar month.

    An unobserved month breaks the streak; a retry in the same month cannot
    turn the post-reset balance into another observation.
    """
    month = reckoning_date.year * 12 + reckoning_date.month - 1
    if month < FIRST_OBSERVATION_MONTH:
        return None
    state = _load_state()
    previous_month = state["month"]
    if previous_month is not None and month <= previous_month:
        return state if month == previous_month else None

    low = {}
    for record in neighbors:
        if int(record.family) != FF_GUILD or record.ID <= 0:
            continue
        key = str(record.ID)
        # Use the same level calculation Greg displays, not XP == 0.
        low[key] = low.get(key, True) and record.get_level() < 1

    previous = state["streaks"] if previous_month == month - 1 else {}
    state = {
        "month": month,
        "observations": min(REQUIRED_RECKONINGS, state["observations"] + 1)
        if previous_month == month - 1 else 1,
        "initial_cleanup_done": state["initial_cleanup_done"],
        "last_cleanup_month": state["last_cleanup_month"],
        "streaks": {
            key: min(REQUIRED_RECKONINGS, previous.get(key, 0) + 1)
            for key, is_low in low.items() if is_low
        },
    }
    _save_state(state)
    return state


def _remove_low_record(user_id, before_delete):
    """Remove only the matching FF shard row, with a fresh level check.

    Preserve all other guild rows and bytes verbatim, including inventory.
    There are no awaits between reading and replacing this shard.
    """
    path = Path(Neighbor(user_id, FF_GUILD).appropriate_file())
    with path.open("r", encoding="utf-8", newline="") as stream:
        lines = stream.readlines()

    matches = []
    for i, line in enumerate(lines):
        fields = line.split(":", 4)
        if int(fields[0]) != user_id or int(fields[1]) not in (0, FF_GUILD):
            continue
        record = Neighbor(user_id, FF_GUILD, link=False)
        record.XP = int(fields[2])
        if record.get_level() >= 1:
            return False
        matches.append(i)

    if not matches:
        return False

    # Retire the streak *before* removing a row. If a write fails or someone
    # later rejoins and creates a fresh row, old history cannot delete it.
    before_delete()
    indices = set(matches)
    _atomic_write(path, "".join(line for i, line in enumerate(lines) if i not in indices))
    return True


async def prune_departed(guild, state):
    """Only Discord's explicit Unknown Member response authorizes deletion."""
    if state is None or guild is None or guild.id != FF_GUILD:
        return []
    removed = []
    candidates = [
        int(key) for key, count in state["streaks"].items()
        if count >= REQUIRED_RECKONINGS
    ]
    for user_id in candidates:
        if guild.get_member(user_id) is not None:
            continue
        try:
            await guild.fetch_member(user_id)
        except discord.NotFound as error:
            if error.code != UNKNOWN_MEMBER:
                continue
        except Exception:
            log.exception("Could not verify membership for XP cleanup; keeping %s", user_id)
            continue
        else:
            continue

        # A member-join event may have arrived during the HTTP request.
        if guild.get_member(user_id) is not None:
            continue
        try:
            def retire_streak():
                state["streaks"].pop(str(user_id), None)
                _save_state(state)

            if _remove_low_record(user_id, retire_streak):
                removed.append(user_id)
        except Exception:
            log.exception("Could not safely remove inactive XP record %s", user_id)

    if removed:
        log.info("Removed %d inactive FF Neighbor records", len(removed))
    return removed

async def prune_if_due(guild, state, reckoning_date):
    """The only off-cycle pass is the first three-observation catch-up."""
    month = reckoning_date.year * 12 + reckoning_date.month - 1
    if (
        state is None or state["month"] != month
        or guild is None or guild.id != FF_GUILD
        or state["last_cleanup_month"] == month
    ):
        return []
    annual = reckoning_date.month == 1
    initial = (not state["initial_cleanup_done"]
               and state["observations"] >= REQUIRED_RECKONINGS)
    if not (annual or initial):
        return []

    removed = await prune_departed(guild, state)
    # No Discord announcement. Persist completion so an ordinary Reckoning
    # never repeats the one-time catch-up (nor a same-month restart).
    state["initial_cleanup_done"] = True
    state["last_cleanup_month"] = month
    _save_state(state)
    return removed
