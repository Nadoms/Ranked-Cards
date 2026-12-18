"""Per-command error handling.

Wrap a slash command body in ``CommandSession`` and raise a ``CommandError``
subclass for any expected failure. The session sends one consistent reply,
logs the failure via ``update_records`` and swallows the exception. Unexpected
exceptions get a traceback reply. Set ``s.success = True`` when the command
finishes to record a success.
"""

import json
import traceback
from os import getenv, path
from time import time

import nextcord
from rankedutils import api

TESTING_MODE = getenv("TESTING_MODE", "true").lower() == "true"

API_COOLDOWN_MSG = "Too many commands have been issued! The Ranked API is cooling down... (~10 mins)"
API_DOWN_MSG = "The Ranked API is not responding right now. Please try again in a moment."
GENERIC_ERROR_MSG = "An error has occurred. <@298936021557706754> fix it pls:"
CONNECT_CMD = "</connect:1149442234513637448>"
MAX_TRACEBACK_CHARS = 1700

CONTENT_COMMANDS = ("card", "plot", "match", "analysis", "race", "leaderboard", "live", "seed")
COMMAND_KEYS = {
    "card": "cards",
    "plot": "plots",
    "match": "matches",
    "analysis": "analyses",
    "race": "races",
    "leaderboard": "leaderboards",
    "live": "lives",
    "seed": "seeds",
    "connect": "connects",
    "disconnect": "disconnects",
    "help": "helps",
    "background": "backgrounds",
}


class CommandError(Exception):
    """An expected failure. The message is sent to the user as is."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NotConnected(CommandError):
    pass


class PlayerNotFound(CommandError):
    def __init__(self, name: str, connected: bool = False):
        message = f"Player not found (`{name}`)."
        if connected:
            message += f" Connect to your new Minecraft username with {CONNECT_CMD}."
        super().__init__(message)


class MatchNotFound(CommandError):
    def __init__(self, match_id):
        super().__init__(f"Match not found (`{match_id}`).")


class NotEnoughData(CommandError):
    pass


def update_records(interaction, command, subject, completed):
    if TESTING_MODE:
        return
    calls_file = path.join("src", "database", "calls_24.csv")
    stats_file = path.join("src", "database", "stats.json")
    caller_id = interaction.user.id
    caller_name = interaction.user.name
    if isinstance(interaction.channel, nextcord.PartialMessageable) or not interaction.guild:
        channel_name = None
        guild_name = None
    else:
        channel_name = interaction.channel.name
        guild_name = interaction.guild.name

    with open(calls_file, "a") as f:
        row = f"\n{command},{subject},{caller_id},{caller_name},{channel_name},{guild_name},{int(time())},,{completed}"
        f.write(row)

    with open(stats_file, "r") as f:
        stats = json.load(f)

    stats["stats"]["totalCommands"] += 1

    key = COMMAND_KEYS[command]
    entry = stats["stats"].get(key, 0)
    if not isinstance(entry, dict):
        # Older stats.json files stored a plain count, e.g. "helps": 42.
        entry = {"success": entry, "fail": 0}
    if "success" not in entry:
        entry["success"] = 0
        entry["fail"] = 0
    entry["success"] += completed
    entry["fail"] += 1 - completed
    stats["stats"][key] = entry

    if command in CONTENT_COMMANDS:
        stats["stats"]["totalGenerated"] += 1
    if command == "connect":
        stats["stats"]["connectedUsers"] += 1
    elif command == "disconnect":
        stats["stats"]["connectedUsers"] -= 1

    with open(stats_file, "w") as f:
        stats_json = json.dumps(stats, indent=4)
        f.write(stats_json)


class CommandSession:
    def __init__(self, interaction, command: str):
        self.interaction = interaction
        self.command = command
        self.subject = "Unknown"
        self.connected = False
        self.success = False

    async def defer(self):
        if not self.interaction.response.is_done():
            await self.interaction.response.defer()

    def resolve_name(self, input_name: str, get_name) -> str:
        """Return input_name, or the caller's connected Minecraft name if none was given."""
        if input_name:
            return input_name
        input_name = get_name(self.interaction)
        if not input_name:
            raise NotConnected(
                f"Please connect your minecraft account to your discord with {CONNECT_CMD} or specify a minecraft username."
            )
        self.connected = True
        return input_name

    async def get_player(self, name: str, **kwargs) -> dict:
        """Fetch a player, raising PlayerNotFound if they don't exist."""
        try:
            response = api.User(name=name, **kwargs).get()
        except api.APINotFoundError:
            raise PlayerNotFound(name, self.connected)
        self.subject = response["nickname"]
        return response

    async def reply(self, message: str):
        try:
            if self.interaction.response.is_done():
                await self.interaction.followup.send(message)
            else:
                await self.interaction.response.send_message(message)
        except Exception:
            print("Could not send error reply:")
            traceback.print_exc()

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if exc is None:
            update_records(self.interaction, self.command, self.subject, self.success)
            return False

        if not isinstance(exc, Exception):
            return False

        if isinstance(exc, CommandError):
            print(exc.message)
            await self.reply(exc.message)
        elif isinstance(exc, api.APIRateLimitError):
            print(exc)
            await self.reply(API_COOLDOWN_MSG)
        elif isinstance(exc, (api.APITimeoutError, json.JSONDecodeError)):
            print(f"{type(exc).__name__}: {exc}")
            await self.reply(API_DOWN_MSG)
        else:
            print("Error caught!")
            trace = traceback.format_exception(exc_type, exc, tb)
            trace = "".join(trace)
            print(trace)
            await self.reply(f"{GENERIC_ERROR_MSG}\n```{trace[-MAX_TRACEBACK_CHARS:]}```")

        update_records(self.interaction, self.command, self.subject, False)
        return True
