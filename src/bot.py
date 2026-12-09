import asyncio
import ctypes
from io import BytesIO
import math
from pathlib import Path
import nextcord
import json
from nextcord import File, Interaction, SlashOption, Embed, IntegrationType, InteractionContextType
from nextcord.ext import commands
from os import getenv, path
from dotenv import load_dotenv
from time import monotonic, time
import traceback

load_dotenv()

from commands import (
    card as carding,
    graph as graphing,
    match as matching,
    analysis as analysing,
    race as racing,
    leaderboard as leading,
    seed as seeding,
)
from rankedutils import games, api, rank, constants, word, numb, db
from scripts import analyse_db, construct_players, load_matches

TESTING_MODE = getenv("TESTING_MODE", "true").lower() == "true"
ALL_SEASONS = [str(season) for season in range(1, constants.SEASON + 1)]
ALL_COUNTRIES = [country for country in leading.COUNTRY_MAPPING]
API_COOLDOWN_MSG = "Too many commands have been issued! The Ranked API is cooling down... (~10 mins)"
GENERIC_ERROR_MSG = "An error has occurred. <@298936021557706754> fix it pls:"
ROOT_DIR = Path(__file__).parent
DATABASE_DIR = ROOT_DIR / "database"
MAX_CUSTOM_LB = 50
USABLE_ANYWHERE = dict(
    integration_types=[IntegrationType.guild_install, IntegrationType.user_install],
    contexts=[
        InteractionContextType.guild,
        InteractionContextType.bot_dm,
        InteractionContextType.private_channel,
    ],
)
token = "TEST_TOKEN" if TESTING_MODE else "DISCORD_TOKEN"
default_guild_ids = [735859906434957392] if TESTING_MODE else None
player_list = []
match_cache: dict[str, dict] = {}

intents = nextcord.Intents.default()
bot = commands.Bot(
    command_prefix="=",
    intents=intents,
    default_guild_ids=default_guild_ids,
)


class Topics(nextcord.ui.View):
    def __init__(
        self,
        interaction: Interaction,
        embeds: dict[str, Embed],
        images: dict[str, any]
    ):
        super().__init__(timeout=840)
        self.deadline = monotonic() + self.timeout
        self.tab = "split"
        self.mode = "performance"
        self.fortblind = "separate"
        self.tabs = ["split", "ow", "bastion"]
        self.modes = ["performance", "timesaves"]
        self.fortblinds = ["separate", "combined"]
        self.interaction = interaction
        self.general_embed = embeds["general"]
        self.embeds = embeds
        self.images = images
        self.button_labels = {
            "performance": "Performance",
            "timesaves": "Timesaves",
            "split": "Splits",
            "separate": "Fort / blind",
            "combined": "Fort + blind",
            "ow": "Overworlds",
            "bastion": "Bastions",
        }
        self.button_styles = {
            "performance": nextcord.ButtonStyle.red,
            "timesaves": nextcord.ButtonStyle.red,
            "split": nextcord.ButtonStyle.blurple,
            "separate": nextcord.ButtonStyle.blurple,
            "combined": nextcord.ButtonStyle.blurple,
            "ow": nextcord.ButtonStyle.green,
            "bastion": nextcord.ButtonStyle.gray,
        }
        self.buttons = {}

        for mode in self.modes:
            button = nextcord.ui.Button(
                label=self.button_labels[mode],
                style=self.button_styles[mode],
            )
            button.callback = self._make_callback(mode=mode)
            self.buttons[mode] = button

        for tab in self.tabs:
            if self.embeds[tab] is None:
                continue
            button = nextcord.ui.Button(
                label=self.button_labels[tab],
                style=self.button_styles[tab],
            )
            button.callback = self._make_callback(tab=tab)
            self.buttons[tab] = button

        for fortblind in self.fortblinds:
            button = nextcord.ui.Button(
                label=self.button_labels[fortblind],
                style=self.button_styles[fortblind],
            )
            button.callback = self._make_callback(fortblind=fortblind)
            self.buttons[fortblind] = button

        self.update_buttons()

    def _make_callback(
        self,
        tab: str | None = None,
        mode: str | None = None,
        fortblind: str | None = None,
    ):
        async def callback(interaction: Interaction):
            await self.switch_to(interaction, tab=tab, mode=mode, fortblind=fortblind)

        return callback

    def update_buttons(self):
        self.clear_items()
        for key in self.buttons:
            if key != self.tab and key != self.mode and key != self.fortblind:
                if key in self.fortblinds and self.tab != "split":
                    continue
                self.add_item(self.buttons[key])

    async def switch_to(
        self,
        interaction: Interaction,
        tab: str | None,
        mode: str | None,
        fortblind: str | None,
    ):
        # interaction.response.defer()
        self.tab = tab if tab else self.tab
        self.mode = mode if mode else self.mode
        self.fortblind = fortblind if fortblind else self.fortblind
        print(
            f"Flipping to {self.tab} / {self.mode} / {self.fortblind} for {interaction.user.name} "
            f"({self.deadline - monotonic():.0f}s)"
        )
        self.update_buttons()
        image = self.images[self.tab][self.mode] if self.tab != "split" else self.images[self.tab][self.mode][self.fortblind]
        file = self.set_embed_image(self.embeds[self.tab], image)
        await self.interaction.edit_original_message(
            embeds=[self.general_embed, self.embeds[self.tab]],
            file=file,
            view=self,
        )
        self._View__timeout_expiry = self.deadline

    async def on_timeout(self):
        self.clear_items()
        await self.interaction.edit_original_message(view=self)
        for tab in self.tabs:
            for mode in self.modes:
                if tab == "split":
                    for fortblind in self.fortblinds:
                        if self.images[tab][mode] is not None:
                            self.images[tab][mode][fortblind].close()
                else:
                    if self.images[tab][mode] is not None:
                        self.images[tab][mode].close()

    def set_embed_image(self, embed, image):
        filename = f"{self.tab}{('_' + self.fortblind[0]) if self.tab == 'split' else ''}_{self.mode[0]}.png"
        file = image_to_file(image, filename, close=False)
        embed.set_image(url=f"attachment://{filename}")
        return file


class Pages(nextcord.ui.View):
    STEPS = {"<<": -5, "<": -1, ">": 1, ">>": 5}

    def __init__(self, interaction: Interaction, perma_embeds: list = [], page_embeds: list = []):
        super().__init__(timeout=840)
        self.deadline = monotonic() + self.timeout
        self.interaction = interaction
        self.perma_embeds = perma_embeds
        self.page_embeds = page_embeds
        self.size = len(page_embeds)
        self.page = 0
        self.buttons = {}

        for label in self.STEPS:
            if self.size <= abs(self.STEPS[label]):
                continue
            button = nextcord.ui.Button(label=label, style=nextcord.ButtonStyle.blurple)
            button.callback = self._make_callback(self.STEPS[label])
            self.buttons[label] = button
            self.add_item(button)

        self.update_buttons()

    def _make_callback(self, step: int):
        async def callback(interaction: Interaction):
            new_page = min(max(self.page + step, 0), self.size - 1)
            await self.switch_to(interaction, new_page)

        return callback

    def update_buttons(self):
        for label, button in self.buttons.items():
            button.disabled = self.page == 0 if self.STEPS[label] < 0 else self.page == self.size - 1

    async def switch_to(self, interaction: Interaction, page: int):
        self.page = page
        print(
            f"Flipping to page {self.page} for {interaction.user.name} "
            f"({self.deadline - monotonic():.0f}s)"
        )
        self.update_buttons()
        await interaction.response.edit_message(
            embeds=[*self.perma_embeds, self.page_embeds[self.page]],
            view=self,
        )
        self._View__timeout_expiry = self.deadline

    async def on_timeout(self):
        for item in self.children:
            if isinstance(item, nextcord.ui.Button):
                item.style = nextcord.ButtonStyle.grey
                item.disabled = True
        await self.interaction.edit_original_message(view=self)


@bot.event
async def on_ready():
    print("Bot is running")


# SLASH COMMANDS
@bot.slash_command(name="ping", description="Pong!", **USABLE_ANYWHERE)
async def ping(interaction: Interaction):
    await interaction.response.send_message("Pong!")


@bot.slash_command(
    name="card",
    description="Generates a card for the player you specify.",
    **USABLE_ANYWHERE,
)
async def card(
    interaction: Interaction,
    input_name: str = SlashOption(
        "name",
        required=False,
        description="The player to generate a card for.",
        default="",
    ),
):
    connected = False
    if not input_name:
        input_name = get_name(interaction)
        if not input_name:
            await interaction.response.send_message(
                "Please connect your minecraft account to your discord with </connect:1149442234513637448> or specify a minecraft username.",
            )
            update_records(interaction, "card", "Unknown", False)
            return
        connected = True

    async def fail_get(msg):
        await interaction.response.send_message(msg)
        update_records(interaction, "card", input_name, False)

    print(f"---\nGenerating card for {input_name}")
    try:
        response = api.User(name=input_name).get()

    except api.APINotFoundError as e:
        print(e)
        not_found = f"Player not found (`{input_name}`)."
        if connected:
            await fail_get(f"{not_found} Connect to your new Minecraft username with </connect:1149442234513637448>.")
            return
        await fail_get(not_found)
        return

    except api.APIRateLimitError as e:
        print(e)
        await fail_get(API_COOLDOWN_MSG)
        return

    await interaction.response.defer()

    input_name = response["nickname"]
    uid, background = get_user_info(response, input_name)
    user = await bot.fetch_user(uid)
    pfp = user.avatar
    if not pfp:
        pfp = "https://cdn.discordapp.com/avatars/343108228890099713/1b4bf25c894af2c68410b0574135d150"
    discord = str(user)
    if discord[-2:] == "#0":
        discord = discord[:-2]

    history = api.UserMatches(name=input_name, type=2).get()

    try:
        img = carding.main(input_name, response, discord, pfp, background, history)
    except Exception:
        print("Error caught!")
        traceback.print_exc()
        await interaction.followup.send(f"{GENERIC_ERROR_MSG}\n```{traceback.format_exc()}```")
        update_records(interaction, "card", input_name, False)
        return

    file = image_to_file(img, f"card_{input_name}.png")
    await interaction.followup.send(file=file)
    update_records(interaction, "card", input_name, True)


@bot.slash_command(
    name="plot",
    description="Illustrates a graph for the player + metric that you choose.",
    **USABLE_ANYWHERE,
)
async def plot(
    interaction: Interaction,
    input_name: str = SlashOption(
        "name",
        required=False,
        description="The player to draw a graph for.",
        default="",
    ),
    type: str = SlashOption(
        "type",
        required=False,
        description="The metric to plot.",
        default="Elo",
        choices=["Elo", "Completion time"],
    ),
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to gather data for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS + ["Lifetime"],
    ),
):
    connected = False
    if not input_name:
        input_name = get_name(interaction)
        if not input_name:
            await interaction.response.send_message(
                "Please connect your minecraft account to your discord with </connect:1149442234513637448> or specify a minecraft username.",
            )
            update_records(interaction, "plot", "Unknown", False)
            return
        connected = True

    async def fail_get(msg):
        await interaction.response.send_message(msg)
        update_records(interaction, "plot", input_name, False)

    print(f"---\nDrawing {type} graph for {input_name}")
    try:
        response = api.User(name=input_name).get()

    except api.APINotFoundError as e:
        print(e)
        not_found = f"Player not found (`{input_name}`)."
        if connected:
            await fail_get(f"{not_found} Connect to your new Minecraft username with </connect:1149442234513637448>.")
            return
        await fail_get(not_found)
        return

    except api.APIRateLimitError as e:
        print(e)
        await fail_get(API_COOLDOWN_MSG)
        return

    await interaction.response.defer()

    input_name = response["nickname"]
    matches = games.get_matches(response["nickname"], season, True)

    try:
        img = graphing.main(input_name, response, type, season, matches)
    except Exception:
        print("Error caught!")
        traceback.print_exc()
        await interaction.followup.send(f"{GENERIC_ERROR_MSG}\n```{traceback.format_exc()}```")
        update_records(interaction, "plot", input_name, False)
        return

    if img == -1:
        if type == "Elo":
            msg1 = "games played"
        elif type == "Completion time":
            msg1 = "completed matches"
        if season != "Lifetime":
            msg2 = f" from season {season}"
        else:
            msg2 = ""
        await interaction.followup.send(f"`{input_name}` has not enough {msg1}{msg2}.")
        update_records(interaction, "plot", input_name, False)
        return

    file = image_to_file(img, f"graph_{input_name}.png")
    await interaction.followup.send(file=file)
    update_records(interaction, "plot", input_name, True)


@bot.slash_command(
    name="match",
    description="Produces a chart on your most recent match, or the match specified.",
    **USABLE_ANYWHERE,
)
async def match(
    interaction: Interaction,
    match_id: str = SlashOption(
        "match_id",
        required=False,
        description="The specific match ID to draw a chart of.",
        default=None,
    ),
):
    if not match_id:
        input_name = get_name(interaction)
        if not input_name:
            await interaction.response.send_message(
                "Please connect your minecraft account to your discord with </connect:1149442234513637448> or specify a match ID.",
            )
            update_records(interaction, "match", "Unknown", False)
            return

        print(f"---\nFinding {input_name}'s last match")
        try:
            recent_matches = api.UserMatches(
                name=input_name, count=1, type=2, excludedecay=True
            ).get()
        except api.APIRateLimitError as e:
            print(e)
            await interaction.response.send_message(API_COOLDOWN_MSG)
            update_records(interaction, "match", "Unknown", False)
            return

        if recent_matches == []:
            await interaction.response.send_message(
                f"Player has no ranked matches from this season. (`{input_name}`)"
            )
            update_records(interaction, "match", "Unknown", False)
            return

        match_id = recent_matches[0]["id"]

        input_uuid = next(
            player["uuid"]
            for player in recent_matches[0]["players"]
            if player["nickname"].lower() == input_name.lower()
        )

    async def fail_get(msg):
        await interaction.response.send_message(msg)
        update_records(interaction, "match", match_id, False)

    print(f"---\nCharting match {match_id}")
    try:
        response = api.Match(id=match_id).get()
    except api.APINotFoundError as e:
        print(e)
        await fail_get(f"Match not found (`{match_id}`).")
        return
    except api.APIRateLimitError as e:
        print(e)
        await fail_get(API_COOLDOWN_MSG)
        return

    if response["type"] >= 3 or response["decayed"] == True:
        await interaction.response.send_message(
            f"Match must be a ranked or casual game. (`{match_id}`)"
        )
        update_records(interaction, "match", match_id, False)
        return

    await interaction.response.defer()

    try:
        img = matching.main(response)
    except Exception:
        print("Error caught!")
        traceback.print_exc()
        await interaction.followup.send(f"{GENERIC_ERROR_MSG}\n```{traceback.format_exc()}```")
        update_records(interaction, "match", match_id, False)
        return

    file = image_to_file(img, f"chart_{match_id}.png")
    await interaction.followup.send(file=file)
    update_records(interaction, "match", match_id, True)


@bot.slash_command(
    name="analysis",
    description="Analyses past games to visualise how a player performs throughout their runs.",
    **USABLE_ANYWHERE,
)
async def analysis(
    interaction: Interaction,
    input_name: str = SlashOption(
        "name",
        required=False,
        description="The player to analyse.",
        default="",
    ),
    player_season: str = SlashOption(
        "player_season",
        required=False,
        description="The season to gather player data from.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    compare_season: str = SlashOption(
        "compare_season",
        required=False,
        description="The season to gather playerbase comparison data from.",
        default="player_season",
        choices=ALL_SEASONS + ["player_season"],
    ),
    selection: str = SlashOption(
        "selection",
        required=False,
        description="How many matches to select for analysis. Lower sample size means lower confidence.",
        default="Last 300",
        choices=[
            "All matches",
            "Last 300",
            "Last 100",
            "Last 50",
        ],
    ),
    rank_filter: str = SlashOption(
        "rank_filter",
        required=False,
        description="What calibre of player to compare your stats to.",
        default="All",
        choices=["All"] + rank.RANKS[:-1]
    ),
    use_median: bool = SlashOption(
        "use_median",
        required=False,
        description="Whether to use medians instead of means for all averaged stats. Less punishing for inconsistency.",
        default=False,
        choices=[True, False]
    ),
):
    connected = False
    if not input_name:
        input_name = get_name(interaction)
        if not input_name:
            await interaction.response.send_message(
                "Connect your minecraft account to your discord with </connect:1149442234513637448> or specify a minecraft username.",
            )
            update_records(interaction, "analysis", "Unknown", False)
            return
        connected = True

    async def fail_get(msg):
        await interaction.response.send_message(msg)
        update_records(interaction, "analysis", input_name, False)

    print(f"---\nAnalysing {input_name}'s games")

    try:
        response = api.User(name=input_name, season=player_season).get()

    except api.APINotFoundError as e:
        print(e)
        not_found = f"Player not found (`{input_name}`)."
        if connected:
            await fail_get(f"{not_found} Connect to your new Minecraft username with </connect:1149442234513637448>.")
            return
        await fail_get(not_found)
        return

    except api.APIRateLimitError as e:
        print(e)
        await fail_get(API_COOLDOWN_MSG)
        return

    await interaction.response.defer()

    input_name = response["nickname"]

    if selection == "All matches":
        target_games = 10000
    else:
        target_games = int(selection[5:])
    num_comps, detailed_matches = await games.get_detailed_matches(
        response, player_season, 3, target_games
    )

    if detailed_matches == -1:
        print("Player does not have enough completions.")
        await interaction.followup.send(
            f"`{input_name}` needs a minimum of 3 completions from their last {target_games} games of season {player_season} to analyse. (Has {num_comps})",
        )
        update_records(interaction, "analysis", input_name, False)
        return

    if compare_season == "player_season":
        compare_season = player_season
    rank_filter = rank.str_to_rank(rank_filter)

    try:
        anal = analysing.main(response, num_comps, detailed_matches, player_season, compare_season, rank_filter, use_median)
    except FileExistsError:
        print("Not enough players in rank to compare to.")
        await interaction.followup.send(
            f"There are not enough players with matches played in {rank_filter} rank to compare to."
        )
        update_records(interaction, "analysis", input_name, False)
        return
    except Exception:
        print("Error caught!")
        traceback.print_exc()
        await interaction.followup.send(f"{GENERIC_ERROR_MSG}\n```{traceback.format_exc()}```")
        update_records(interaction, "analysis", input_name, False)
        return

    head, comments, images = anal

    embed_general = Embed(
        title=comments["general"]["title"],
        description=comments["general"]["description"],
        colour=nextcord.Colour.yellow(),
    )

    embed_types = ["splits", "bastion", "ow"]

    embed_split, embed_bastion, embed_ow = [
        Embed(
            title=comments[type]["title"],
            description=comments[type]["description"],
            colour=nextcord.Colour.yellow(),
        ) if comments[type] is not None else None
        for type in embed_types
    ]

    embed_general.set_thumbnail(url=head)
    embed_general.set_author(
        name=interaction.user.name, icon_url=interaction.user.display_avatar.url
    )

    split_file = image_to_file(images["split"]["performance"]["separate"], f"split_s_p_{input_name}.png", close=False)
    embed_split.set_image(url=f"attachment://split_s_p_{input_name}.png")

    field_no = 0
    gen_comms = comments["general"]
    for key in gen_comms:
        if key == "title" or key == "description" or key == ("avg" if use_median else "mdn"):
            continue
        else:
            value = "\n".join(f"➢ {v}" for v in gen_comms[key][1:])

        embed_general.add_field(
            name=gen_comms[key][0],
            value=value,
            inline=True,
        )
        field_no += 1

        if field_no % 2 == 0:
            embed_general.add_field(name="", value="", inline=False)

    split_comms = comments["splits"]
    for key in split_comms:
        if key == "title" or key == "description":
            continue
        elif (key != "player_deaths" and key != "opp_deaths") or int(player_season) != 1:
            embed_split.add_field(
                name=split_comms[key]["name"],
                value=split_comms[key]["value"],
                inline=split_comms[key]["inline"],
            )

    if int(player_season) >= 5 and int(compare_season) >= 5:
        bastion_comms = comments["bastion"]
        for key in bastion_comms:
            if key == "title" or key == "description":
                continue
            embed_bastion.add_field(
                name=bastion_comms[key]["name"],
                value=bastion_comms[key]["value"],
                inline=bastion_comms[key]["inline"],
            )

    ow_comms = comments["ow"]
    for key in ow_comms:
        if key == "title" or key == "description":
            continue
        embed_ow.add_field(
            name=ow_comms[key]["name"],
            value=ow_comms[key]["value"],
            inline=ow_comms[key]["inline"],
        )

    embeds = {
        "general": embed_general,
        "split": embed_split,
        "ow": embed_ow,
        "bastion": embed_bastion,
    }
    for embed in (embed_split, embed_ow, embed_bastion):
        if embed is not None:
            embed.set_footer(
                text=constants.FOOTER_TEXT,
                icon_url=constants.FOOTER_ICON,
            )

    view = Topics(interaction, embeds, images)

    await interaction.followup.send(
        file=split_file,
        embeds=[embed_general, embed_split],
        view=view,
    )
    update_records(interaction, "analysis", input_name, True)


@card.on_autocomplete("input_name")
@plot.on_autocomplete("input_name")
@analysis.on_autocomplete("input_name")
async def name_autocomplete(interaction: Interaction, current: str):
    if not current:
        await interaction.response.send_autocomplete(player_list[:25])
        return
    near = [player for player in player_list if current.lower() in player.lower()][:25]
    await interaction.response.send_autocomplete(near)


@bot.slash_command(
    name="race",
    description="Returns a leaderboard for the current weekly race, or the race specified.",
    **USABLE_ANYWHERE,
)
async def race(
    interaction: Interaction,
    race_no: str = SlashOption(
        "race_no",
        required=False,
        description="The xth weekly race to get. Should be an integer.",
        default="",
    ),
):
    input_name = get_name(interaction)
    if race_no and race_no[0] == "#":
        race_no = race_no[1:]

    print(f"---\nFinding details about weekly race #{race_no}")
    try:
        response = api.WeeklyRace(id=race_no).get()

    except api.APINotFoundError as e:
        print(e)
        latest_race_id = api.WeeklyRace().get()["id"]
        await interaction.response.send_message(
            f"Weekly race not found (`#{race_no}`)."
            f"The latest race was weekly race `#{latest_race_id}`."
        )
        update_records(interaction, "race", race_no, False)
        return

    except api.APIRateLimitError as e:
        print(e)
        await interaction.response.send_message(API_COOLDOWN_MSG)
        update_records(interaction, "race", race_no, False)
        return

    await interaction.response.defer()

    try:
        race_embed = racing.main(response, input_name)
    except Exception:
        print("Error caught!")
        traceback.print_exc()
        await interaction.followup.send(f"{GENERIC_ERROR_MSG}\n```{traceback.format_exc()}```")
        update_records(interaction, "race", race_no, False)
        return

    await interaction.followup.send(embed=race_embed)
    update_records(interaction, "race", race_no, True)


@bot.slash_command(
    name="leaderboard",
    description="Returns the leaderboard for the specified metric.",
    **USABLE_ANYWHERE,
)
async def leaderboard(interaction: Interaction):
    await leaderboard_elo(
        interaction=interaction,
        season=str(constants.SEASON),
        country="",
    )


@leaderboard.subcommand(
    name="elo",
    description="Returns the Elo leaderboard for a given season and country.",
)
async def leaderboard_elo(
    interaction: Interaction,
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    country: str = SlashOption(
        "country",
        required=False,
        description="The country to filter the leaderboard by.",
        default="",
    ),
):
    lb_type = "elo"
    input_name = get_name(interaction)
    await interaction.response.defer()
    country_code = leading.COUNTRY_MAPPING.get(country)

    print(f"---\nFetching Elo Leaderboard for season {season} in {country} / {country_code}")
    try:
        response = api.EloLeaderboard(season=season, country=country_code).get()
    except api.APINotFoundError as e:
        print(e)
        await interaction.response.send_message(
            f"Error with finding leaderboard for season {season} in {country}"
        )
        update_records(interaction, "leaderboard", lb_type, False)
        return
    except api.APIRateLimitError as e:
        print(e)
        await interaction.response.send_message(API_COOLDOWN_MSG)
        update_records(interaction, "leaderboard", lb_type, False)
        return

    leaderboard_size = math.ceil(len(response["users"]) / 20)

    try:
        lb_embeds = leading.EloLBEmbeds(leaderboard_size, season, country)
        leaderboard_embeds = lb_embeds.extract_lb(response, input_name)
    except Exception:
        print("Error caught!")
        traceback.print_exc()
        await interaction.followup.send(f"{GENERIC_ERROR_MSG}\n```{traceback.format_exc()}```")
        update_records(interaction, "leaderboard", lb_type, False)
        return

    view = Pages(interaction, page_embeds=leaderboard_embeds)

    await interaction.followup.send(embed=leaderboard_embeds[0], view=view)
    update_records(interaction, "leaderboard", lb_type, True)


@leaderboard.subcommand(
    name="phase",
    description="Returns the Phase Points leaderboard for a given season and country.",
)
async def leaderboard_phasepoints(
    interaction: Interaction,
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    country: str = SlashOption(
        "country",
        required=False,
        description="The country to filter the leaderboard by.",
        default="",
    ),
):
    lb_type = "phase"
    input_name = get_name(interaction)
    await interaction.response.defer()
    country_code = leading.COUNTRY_MAPPING.get(country)

    print(f"---\nFetching Phase Points Leaderboard for season {season} in {country} / {country_code}")
    try:
        response = api.PhaseLeaderboard(season=season, country=country_code).get()
    except api.APINotFoundError as e:
        print(e)
        await interaction.response.send_message(
            f"Error with finding leaderboard for season {season} in {country}"
        )
        update_records(interaction, "leaderboard", lb_type, False)
        return
    except api.APIRateLimitError as e:
        print(e)
        await interaction.response.send_message(API_COOLDOWN_MSG)
        update_records(interaction, "leaderboard", lb_type, False)
        return

    leaderboard_size = math.ceil(len(response["users"]) / 20)

    try:
        lb_embeds = leading.PhasePointsLBEmbeds(leaderboard_size, season, country)
        leaderboard_embeds = lb_embeds.extract_lb(response, input_name)
    except Exception:
        print("Error caught!")
        traceback.print_exc()
        await interaction.followup.send(f"{GENERIC_ERROR_MSG}\n```{traceback.format_exc()}```")
        update_records(interaction, "leaderboard", lb_type, False)
        return

    view = Pages(interaction, page_embeds=leaderboard_embeds)

    await interaction.followup.send(embed=leaderboard_embeds[0], view=view)
    update_records(interaction, "leaderboard", lb_type, True)


@leaderboard_elo.on_autocomplete("country")
@leaderboard_phasepoints.on_autocomplete("country")
async def leaderboard_country_autocomplete(interaction: Interaction, current: str):
    if not current:
        await interaction.response.send_autocomplete(ALL_COUNTRIES[:25])
        return
    near = [country for country in ALL_COUNTRIES if current.lower() in country.lower()][:25]
    await interaction.response.send_autocomplete(near)


@leaderboard.subcommand(
    name="completion",
    description="Returns the Completion Time leaderboard for a given season.",
)
async def leaderboard_completion(
    interaction: Interaction,
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS + ["Lifetime"],
    ),
):
    lb_type = "completion"
    input_name = get_name(interaction)
    await interaction.response.defer()

    print(f"---\nFetching Completion Time Leaderboard for season {season}")
    if season == "Lifetime":
        season = None
    try:
        response = api.RecordLeaderboard(season=season).get()
    except api.APINotFoundError as e:
        print(e)
        await interaction.response.send_message(
            f"Error with finding leaderboard for season {season}"
        )
        update_records(interaction, "leaderboard", lb_type, False)
        return
    except api.APIRateLimitError as e:
        print(e)
        await interaction.response.send_message(API_COOLDOWN_MSG)
        update_records(interaction, "leaderboard", lb_type, False)
        return

    leaderboard_size = math.ceil(len(response) / 20)

    try:
        lb_embeds = leading.CompletionTimeLBEmbeds(leaderboard_size, season)
        leaderboard_embeds = lb_embeds.extract_lb(response, input_name)
    except Exception:
        print("Error caught!")
        traceback.print_exc()
        await interaction.followup.send(f"{GENERIC_ERROR_MSG}\n```{traceback.format_exc()}```")
        update_records(interaction, "leaderboard", lb_type, False)
        return

    view = Pages(interaction, page_embeds=leaderboard_embeds)

    await interaction.followup.send(embed=leaderboard_embeds[0], view=view)
    update_records(interaction, "leaderboard", lb_type, True)


@leaderboard.subcommand(
    name="split",
    description="Returns the leaderboard of the fastest mean times for a given split.",
)
async def leaderboard_split(
    interaction: Interaction,
    split: str = SlashOption(
        "split",
        required=True,
        description="The split to display the leaderboard for.",
        choices=constants.SPLITS + ["fortblind"],
    ),
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    rank_filter: str = SlashOption(
        "rank_filter",
        required=False,
        description="What calibre of player to filter for.",
        default="All",
        choices=["All"] + rank.RANKS[:-1]
    ),
    sample_size: int = SlashOption(
        "sample_size",
        required=False,
        description="The minimum sample size to require of players.",
        min_value=3,
        max_value=100,
        default=10,
    ),
    use_median: bool = SlashOption(
        "use_median",
        required=False,
        description="Whether to use the median instead of mean. Less punishing for inconsistency.",
        default=False,
        choices=[True, False]
    ),
):
    lb_type = "split"
    await interaction.response.defer()
    print(f"---\nFetching {split} Avg Leaderboard for rank {rank_filter}")
    lb_name = f"Average {split.capitalize()} Split S{season}"
    lb_desc = (
        f"These are the fastest players in the {split} split during S{season}"
        f"{' in ' + rank_filter if rank_filter != 'All' else ''}."
        f" ({sample_size}+ samples)"
    )
    await generic_lb_response(
        interaction,
        season,
        rank_filter,
        lb_type,
        lb_name,
        lb_desc,
        lb_subtype=split,
        sample_size=sample_size,
        use_median=use_median,
    )


@leaderboard.subcommand(
    name="bastion",
    description="Returns the leaderboard of the fastest mean times for a given bastion.",
)
async def leaderboard_bastion(
    interaction: Interaction,
    bastion: str = SlashOption(
        "bastion",
        required=True,
        description="The bastion type to display the leaderboard for.",
        choices=[b.lower() for b in constants.BASTIONS],
    ),
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS[4:],
    ),
    rank_filter: str = SlashOption(
        "rank_filter",
        required=False,
        description="What calibre of player to filter for.",
        default="All",
        choices=["All"] + rank.RANKS[:-1]
    ),
    sample_size: int = SlashOption(
        "sample_size",
        required=False,
        description="The minimum sample size to require of players.",
        min_value=3,
        max_value=100,
        default=10,
    ),
    use_median: bool = SlashOption(
        "use_median",
        required=False,
        description="Whether to use the median instead of mean. Less punishing for inconsistency.",
        default=False,
        choices=[True, False]
    ),
):
    lb_type = "bastion"
    await interaction.response.defer()
    print(f"---\nFetching {bastion} Avg Leaderboard for rank {rank_filter}")
    lb_name = f"Average {bastion.capitalize()} Bastion Split S{season}"
    lb_desc = (
        f"These are the fastest players at routing {bastion} bastions during S{season}"
        f"{' in ' + rank_filter if rank_filter != 'All' else ''}."
        f" ({sample_size}+ samples)"
    )
    await generic_lb_response(
        interaction,
        season,
        rank_filter,
        lb_type,
        lb_name,
        lb_desc,
        lb_subtype=bastion,
        sample_size=sample_size,
        use_median=use_median,
    )


@leaderboard.subcommand(
    name="overworld",
    description="Returns the leaderboard of the fastest mean times for a given overworld.",
)
async def leaderboard_overworld(
    interaction: Interaction,
    overworld: str = SlashOption(
        "overworld",
        required=True,
        description="The seed type to display the leaderboard for.",
        choices=[b.lower() for b in constants.OVERWORLDS],
    ),
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    rank_filter: str = SlashOption(
        "rank_filter",
        required=False,
        description="What calibre of player to filter for.",
        default="All",
        choices=["All"] + rank.RANKS[:-1]
    ),
    sample_size: int = SlashOption(
        "sample_size",
        required=False,
        description="The minimum sample size to require of players.",
        min_value=3,
        max_value=100,
        default=10,
    ),
    use_median: bool = SlashOption(
        "use_median",
        required=False,
        description="Whether to use the median instead of mean. Less punishing for inconsistency.",
        default=False,
        choices=[True, False]
    ),
):
    lb_type = "ow"
    await interaction.response.defer()
    print(f"---\nFetching {overworld} Avg Leaderboard for rank {rank_filter}")
    ow_name = overworld.replace("_", " ")
    lb_name = f"Average {ow_name.capitalize()} Overworld S{season}"
    lb_desc = (
        f"These are the fastest players at running {ow_name} overworlds during S{season}"
        f"{' in ' + rank_filter if rank_filter != 'All' else ''}."
        f" ({sample_size}+ samples)"
    )
    await generic_lb_response(
        interaction,
        season,
        rank_filter,
        lb_type,
        lb_name,
        lb_desc,
        lb_subtype=constants.OW_MAPPING[overworld.upper()],
        sample_size=sample_size,
        use_median=use_median,
    )


@leaderboard.subcommand(
    name="average",
    description="Returns the leaderboard of the fastest average completion times.",
)
async def leaderboard_average(
    interaction: Interaction,
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    rank_filter: str = SlashOption(
        "rank_filter",
        required=False,
        description="What calibre of player to filter for.",
        default="All",
        choices=["All"] + rank.RANKS[:-1]
    ),
    sample_size: int = SlashOption(
        "sample_size",
        required=False,
        description="The minimum sample size to require of players.",
        min_value=3,
        max_value=100,
        default=5,
    ),
    use_median: bool = SlashOption(
        "use_median",
        required=False,
        description="Whether to use the median instead of mean. Less punishing for inconsistency.",
        default=False,
        choices=[True, False]
    ),
):
    lb_type = "avg"
    await interaction.response.defer()
    print(f"---\nFetching Completion Avg Leaderboard for rank {rank_filter}")
    lb_name = f"Average Completion S{season}"
    lb_desc = (
        f"These are the fastest players on average during S{season}"
        f"{' in ' + rank_filter if rank_filter != 'All' else ''}."
        f" ({sample_size}+ samples)"
    )
    await generic_lb_response(
        interaction,
        season,
        rank_filter,
        lb_type,
        lb_name,
        lb_desc,
        sample_size=sample_size,
        use_median=use_median,
    )


@leaderboard.subcommand(
    name="peak",
    description="Returns the leaderboard of the highest peak elos.",
)
async def leaderboard_peak(
    interaction: Interaction,
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    rank_filter: str = SlashOption(
        "rank_filter",
        required=False,
        description="What calibre of player to filter for.",
        default="All",
        choices=["All"] + rank.RANKS[:-1]
    )
):
    lb_type = "peak"
    await interaction.response.defer()
    print(f"---\nFetching Peak Elo Leaderboard for rank {rank_filter}")
    lb_name = f"Peak Elo S{season}"
    lb_desc = (
        f"These are the players with the greatest peak elo during S{season}"
        f"{' in ' + rank_filter if rank_filter != 'All' else ''}."
    )
    await generic_lb_response(
        interaction,
        season,
        rank_filter,
        lb_type,
        lb_name,
        lb_desc,
    )


@leaderboard.subcommand(
    name="matches",
    description="Returns the leaderboard of the most matches played.",
)
async def leaderboard_games(
    interaction: Interaction,
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    rank_filter: str = SlashOption(
        "rank_filter",
        required=False,
        description="What calibre of player to filter for.",
        default="All",
        choices=["All"] + rank.RANKS[:-1]
    ),
):
    lb_type = "games"
    await interaction.response.defer()
    print(f"---\nFetching Matches Played Leaderboard for rank {rank_filter}")
    lb_name = f"Matches Played S{season}"
    lb_desc = (
        f"These are the players who have the most games during S{season}"
        f"{' in ' + rank_filter if rank_filter != 'All' else ''}."
    )
    await generic_lb_response(
        interaction,
        season,
        rank_filter,
        lb_type,
        lb_name,
        lb_desc,
    )


@leaderboard.subcommand(
    name="playtime",
    description="Returns the leaderboard of the highest playtimes.",
)
async def leaderboard_playtime(
    interaction: Interaction,
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    rank_filter: str = SlashOption(
        "rank_filter",
        required=False,
        description="What calibre of player to filter for.",
        default="All",
        choices=["All"] + rank.RANKS[:-1]
    ),
):
    lb_type = "playtime"
    await interaction.response.defer()
    print(f"---\nFetching Playtime Leaderboard for rank {rank_filter}")
    lb_name = f"Playtime S{season}"
    lb_desc = (
        f"These are the players who touched the least grass during S{season}"
        f"{' in ' + rank_filter if rank_filter != 'All' else ''}."
    )
    await generic_lb_response(
        interaction,
        season,
        rank_filter,
        lb_type,
        lb_name,
        lb_desc,
    )


@leaderboard.subcommand(
    name="winrate",
    description="Returns the leaderboard of the highest winrates.",
)
async def leaderboard_winrate(
    interaction: Interaction,
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    rank_filter: str = SlashOption(
        "rank_filter",
        required=False,
        description="What calibre of player to filter for.",
        default="All",
        choices=["All"] + rank.RANKS[:-1]
    ),
    sample_size: int = SlashOption(
        "sample_size",
        required=False,
        description="The minimum sample size to require of players.",
        min_value=1,
        max_value=100,
        default=5,
    ),
):
    lb_type = "winrate"
    await interaction.response.defer()
    print(f"---\nFetching Winrate Leaderboard for rank {rank_filter}")
    lb_name = f"Winrate S{season}"
    lb_desc = (
        f"These are the players with the highest winrates during S{season}"
        f"{' in ' + rank_filter if rank_filter != 'All' else ''}."
        f" ({sample_size}+ samples)"
    )
    await generic_lb_response(
        interaction,
        season,
        rank_filter,
        lb_type,
        lb_name,
        lb_desc,
        sample_size=sample_size,
    )


@leaderboard.subcommand(
    name="forfeit_loss",
    description="Returns the leaderboard of the lowest forfeit-loss ratios.",
)
async def leaderboard_ffl(
    interaction: Interaction,
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    rank_filter: str = SlashOption(
        "rank_filter",
        required=False,
        description="What calibre of player to filter for.",
        default="All",
        choices=["All"] + rank.RANKS[:-1]
    ),
    sample_size: int = SlashOption(
        "sample_size",
        required=False,
        description="The minimum sample size to require of players.",
        min_value=1,
        max_value=100,
        default=5,
    ),
):
    lb_type = "ffl"
    await interaction.response.defer()
    print(f"---\nFetching Forfeit Loss Leaderboard for rank {rank_filter}")
    lb_name = f"Forfeit / Loss S{season}"
    lb_desc = (
        f"These are the players with the greatest mental fortitude during S{season}"
        f"{' in ' + rank_filter if rank_filter != 'All' else ''}."
        f" ({sample_size}+ samples)"
    )
    await generic_lb_response(
        interaction,
        season,
        rank_filter,
        lb_type,
        lb_name,
        lb_desc,
        sample_size=sample_size,
    )


@leaderboard.subcommand(
    name="chokerate",
    description="Returns the leaderboard of the lowest choke rates.",
)
async def leaderboard_chokerate(
    interaction: Interaction,
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    rank_filter: str = SlashOption(
        "rank_filter",
        required=False,
        description="What calibre of player to filter for.",
        default="All",
        choices=["All"] + rank.RANKS[:-1]
    ),
    sample_size: int = SlashOption(
        "sample_size",
        required=False,
        description="The minimum sample size to require of players.",
        min_value=1,
        max_value=100,
        default=5,
    ),
):
    lb_type = "chokerate"
    await interaction.response.defer()
    print(f"---\nFetching Choke Rate Leaderboard for rank {rank_filter}")
    lb_name = f"Choke Rate S{season}"
    lb_desc = (
        f"These are the most consistent players during S{season}"
        f"{' in ' + rank_filter if rank_filter != 'All' else ''}."
        f" ({sample_size}+ samples)"
    )
    await generic_lb_response(
        interaction,
        season,
        rank_filter,
        lb_type,
        lb_name,
        lb_desc,
        sample_size=sample_size,
    )


@leaderboard.subcommand(
    name="comprate",
    description="Returns the leaderboard of the highest completion rates.",
)
async def leaderboard_comprate(
    interaction: Interaction,
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    rank_filter: str = SlashOption(
        "rank_filter",
        required=False,
        description="What calibre of player to filter for.",
        default="All",
        choices=["All"] + rank.RANKS[:-1]
    ),
    sample_size: int = SlashOption(
        "sample_size",
        required=False,
        description="The minimum sample size to require of players.",
        min_value=1,
        max_value=100,
        default=5,
    ),
):
    lb_type = "comprate"
    await interaction.response.defer()
    print(f"---\nFetching Completion Rate Leaderboard for rank {rank_filter}")
    lb_name = f"Completion Rate S{season}"
    lb_desc = (
        f"These are the most consistent players during S{season}"
        f"{' in ' + rank_filter if rank_filter != 'All' else ''}."
        f" ({sample_size}+ samples)"
    )
    await generic_lb_response(
        interaction,
        season,
        rank_filter,
        lb_type,
        lb_name,
        lb_desc,
        sample_size=sample_size,
    )


@leaderboard.subcommand(
    name="resilience",
    description="Returns the leaderboard of the highest resiliences (comeback rates).",
)
async def leaderboard_resilience(
    interaction: Interaction,
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    rank_filter: str = SlashOption(
        "rank_filter",
        required=False,
        description="What calibre of player to filter for.",
        default="All",
        choices=["All"] + rank.RANKS[:-1]
    ),
    sample_size: int = SlashOption(
        "sample_size",
        required=False,
        description="The minimum sample size to require of players.",
        min_value=1,
        max_value=100,
        default=5,
    ),
):
    lb_type = "resilience"
    await interaction.response.defer()
    print(f"---\nFetching Resilience Leaderboard for rank {rank_filter}")
    lb_name = f"Resilience (Comeback Rate) S{season}"
    lb_desc = (
        f"These are the most resilient players during S{season}"
        f"{' in ' + rank_filter if rank_filter != 'All' else ''}."
        f" ({sample_size}+ samples)"
    )
    await generic_lb_response(
        interaction,
        season,
        rank_filter,
        lb_type,
        lb_name,
        lb_desc,
        sample_size=sample_size,
    )


@leaderboard.subcommand(
    name="momentum",
    description="Returns the leaderboard of the biggest win/loss-streakers",
)
async def leaderboard_momentum(
    interaction: Interaction,
    season: str = SlashOption(
        "season",
        required=False,
        description="The season to display the leaderboard for.",
        default=str(constants.SEASON),
        choices=ALL_SEASONS,
    ),
    rank_filter: str = SlashOption(
        "rank_filter",
        required=False,
        description="What calibre of player to filter for.",
        default="All",
        choices=["All"] + rank.RANKS[:-1]
    ),
    sample_size: int = SlashOption(
        "sample_size",
        required=False,
        description="The minimum sample size to require of players.",
        min_value=1,
        max_value=100,
        default=5,
    ),
):
    lb_type = "momentum"
    await interaction.response.defer()
    print(f"---\nFetching Momentum Leaderboard for rank {rank_filter}")
    lb_name = f"Momentum ('Streakiness') S{season}"
    lb_desc = (
        f"These are the streakiest players during S{season}"
        f"{' in ' + rank_filter if rank_filter != 'All' else ''}."
        f" ({sample_size}+ samples)"
    )
    await generic_lb_response(
        interaction,
        season,
        rank_filter,
        lb_type,
        lb_name,
        lb_desc,
        sample_size=sample_size,
    )


async def generic_lb_response(
    interaction: Interaction,
    season: str,
    rank_filter: str,
    lb_type: str,
    lb_name: str,
    lb_desc: str,
    lb_subtype: str | None = None,
    sample_size: int | None = None,
    use_median: bool | None = None,
):
    input_name = get_name(interaction)
    if use_median:
        lb_name = "Median " + lb_name
        lb_type = lb_type + "_mdn" if lb_type != "avg" else "mdn"
    season_suffix = "" if int(season) == constants.SEASON else f"_s{season}"
    with open(DATABASE_DIR / f"playerbase{season_suffix}.json") as f:
        lb = json.load(f)
        if lb_subtype:
            lb = lb[lb_type][lb_subtype]
        else:
            lb = lb["stats"][lb_type]
    lower, upper = rank.get_boundaries(rank.str_to_rank(rank_filter))
    lb = [
        entry for entry in lb
        if (
            (rank.str_to_rank(rank_filter) is None or (entry[1] and lower <= entry[1] < upper))
            and (sample_size is None or entry[3] >= sample_size)
        )
    ]

    leaderboard_size = min(math.ceil(len(lb) / 20), MAX_CUSTOM_LB)

    try:
        lb_embeds = leading.CustomLBEmbeds(leaderboard_size, lb_name, lb_desc, lb_type)
        leaderboard_embeds = lb_embeds.extract_lb(lb, input_name)
    except Exception:
        print("Error caught!")
        traceback.print_exc()
        await interaction.followup.send(f"{GENERIC_ERROR_MSG}\n```{traceback.format_exc()}```")
        update_records(interaction, "leaderboard", lb_type, False)
        return

    view = Pages(interaction, page_embeds=leaderboard_embeds)

    await interaction.followup.send(embed=leaderboard_embeds[0], view=view)
    update_records(interaction, "leaderboard", lb_type, True)


@bot.slash_command(
    name="live",
    description="Checks which Ranked streamers are live.",
    **USABLE_ANYWHERE,
)
async def live(interaction: Interaction):
    print(f"---\nChecking who's live")
    await interaction.response.defer()

    try:
        response = api.Live().get()
    except api.APIRateLimitError as e:
        print(e)
        await interaction.response.send_message(API_COOLDOWN_MSG)
        update_records(interaction, "live", type, False)
        return

    embed = Embed(
        title="MCSR Ranked Live Players",
        description=f"There are {response['players']} players online.",
        colour=nextcord.Colour.brand_red()
    )
    for match in sorted(
        response["liveMatches"],
        key=lambda x: max(
            player["eloRate"] if player["eloRate"] is not None else 0
            for player in x["players"]
        ),
        reverse=True
    ):
        name = ""
        value = ""

        player_tags = []
        player_links = []
        for player in sorted(
            match["players"],
            key=lambda x: x["eloRate"] if x["eloRate"] is not None else 0,
            reverse=True
        ):
            player_rank = rank.get_rank(player["eloRate"])
            rank_emote = rank.get_emote(player_rank)
            player_tags.append(
                f"{rank_emote} "
                f"#{player['eloRank']} "
                f"{player['nickname']}"
            )
            player_links.append(
                f"[{player['nickname']}]"
                f"({match['data'][player['uuid']]['liveUrl']})"
            )
        name = " vs ".join(player_tags)
        value = ", ".join(player_links)

        timestamp = int(time() - match["currentTime"] / 1000)
        value += f"\nMatch began <t:{timestamp}:R>."

        embed.add_field(name=name, value=value, inline=False)

    embed.add_field(
        name="Want to show up when you're live?",
        value="Link your twitch to MCSR Ranked in-game.\nTurn the 'Public Stream: Twitch' option on in Ranked settings.",
        inline=False,
    )
    embed.set_footer(
        text=constants.FOOTER_TEXT,
        icon_url=constants.FOOTER_ICON,
    )

    await interaction.followup.send(embed=embed)
    update_records(interaction, "live", type, True)


@bot.slash_command(
    name="seed",
    description="Provides stats and history for a particular seed",
    **USABLE_ANYWHERE,
)
async def seed(
    interaction: Interaction,
    seed_id: str = SlashOption(
        "seed_id",
        required=True,
        description="The seed ID to dive into (also can take a match ID)."
    )
):
    await interaction.response.defer()

    with db.connect() as c:
        if seed_id.isnumeric():
            match_info = db.query_db(
                c,
                items="seed_id",
                id=int(seed_id)
            ).fetchone()
            if match_info is None or match_info[0] is None:
                await interaction.followup.send(
                    f"This match ID doesn't have an associated seed. (`{seed_id}`)"
                )
                update_records(interaction, "seed", "Unknown", False)
                return
            seed_id = match_info[0]

        print(f"---\nObserving seed {seed_id}")

        seed_items = "id, overworld, bastion, structure_type, structure_contents, triples, singles, small_singles, good_gaps, past_score, past_count, current_score, current_count, word_id"
        seed_info = (
            db.query_db(
                c,
                table="seeds",
                items=seed_items,
                id=seed_id
            ).fetchone()
            or db.query_db(
                c,
                table="seeds",
                items=seed_items,
                word_id=seed_id
            ).fetchone()
        )
        if seed_info is None:
            await interaction.followup.send(
                f"This seed does not exist. (`{seed_id}`)"
            )
            update_records(interaction, "seed", "Unknown", False)
            return

        try:
            seed_embed, matches_embeds = seeding.main(seed_info, c)
        except Exception:
            print("Error caught!")
            traceback.print_exc()
            await interaction.followup.send(f"{GENERIC_ERROR_MSG}\n```{traceback.format_exc()}```")
            update_records(interaction, "seed", seed_id, False)
            return

    view = Pages(interaction, perma_embeds=[seed_embed], page_embeds=matches_embeds)
    await interaction.followup.send(embeds=[seed_embed, matches_embeds[0]], view=view)
    update_records(interaction, "seed", seed_id, True)


def update_match_cache(matches, player):
    choices = {}
    ranked_choices = {}

    for match in matches:
        opponent = next(
            (p["nickname"] for p in match["players"] if p["uuid"] != player["uuid"]),
            "Unknown",
        )
        result_uuid = match["result"]["uuid"]
        emoji = "🤝" if not result_uuid else "🏆" if result_uuid == player["uuid"] else "🥀"
        outcome = "🏳️" if match["forfeited"] else " " + numb.digital_time(match["result"]["time"])
        match_txt = f"{emoji}{outcome} vs {opponent} ({word.get_ago(match['date'])})"

        if len(choices) < 25:
            choices[match_txt] = str(match["id"])
        if match["type"] == 2:
            ranked_choices[match_txt] = str(match["id"])
        if len(ranked_choices) >= 25:
            break

    match_cache[player["nickname"].lower()] = {
        "choices": choices,
        "ranked_choices": ranked_choices,
    }


@match.on_autocomplete("match_id")
@seed.on_autocomplete("seed_id")
async def match_autocomplete(interaction: Interaction, current: str):
    input_name = get_name(interaction)
    if not input_name:
        await interaction.response.send_autocomplete([])
        return

    choices_type = "ranked_choices" if interaction.data["name"] == "match" else "choices"

    cached = match_cache.get(input_name.lower())
    if cached:
        await interaction.response.send_autocomplete(cached[choices_type])
        return

    try:
        matches = await api.UserMatches(
            name=input_name, count=100, excludedecay=True
        ).get_async()
    except api.APIRateLimitError as e:
        print(e)
        await interaction.response.send_autocomplete([])
        return
    if not matches:
        await interaction.response.send_autocomplete([])
        return

    player = next(
        (p for p in matches[0]["players"] if p["nickname"].lower() == input_name.lower()),
        None
    )
    if not player:
        await interaction.response.send_autocomplete([])
        return

    update_match_cache(matches, player)
    await interaction.response.send_autocomplete(match_cache[player["nickname"].lower()][choices_type])


@bot.slash_command(
    name="customise",
    description="Allows you to personalise your card. Only applies to connected users.",
    **USABLE_ANYWHERE,
)
async def customise(
    interaction: Interaction,
    background: str = SlashOption(
        "background",
        required=True,
        description="Your background of choice for your card.",
        default="Classic",
        choices=[
            "Classic",
            "Overworld",
            "Bastion",
            "Fortress",
            "Portal",
            "Stronghold",
            "The End",
        ],
    ),
):

    input_name = get_name(interaction)
    if not input_name:
        await interaction.response.send_message(
            "Please connect your minecraft account to your discord with </connect:1149442234513637448> to customise your card.",
        )
        update_records(interaction, "background", background, False)
        return

    uid = str(interaction.user.id)
    bg_mapping = {
        "Classic": "grass.jpg",
        "Overworld": "beach.jpg",
        "Bastion": "bastion.jpg",
        "Fortress": "fort.jpg",
        "Portal": "portal.jpg",
        "Stronghold": "stronghold.jpg",
        "The End": "end.jpg",
    }

    file = path.join("src", "database", "users.json")
    with open(file, "r") as f:
        users = json.load(f)

    for user in users["users"]:
        if uid == user["discord"]:
            user["background"] = bg_mapping[background]
            user_exists = True
            break

    if not user_exists:
        await interaction.response.send_message(
            "An error has occurred. <@298936021557706754> fix it pls"
        )
        update_records(interaction, "background", background, False)
        return

    with open(file, "w") as f:
        users_json = json.dumps(users, indent=4)
        f.write(users_json)

    await interaction.response.send_message(
        f"Updated your card background to {background}!"
    )
    update_records(interaction, "background", background, True)
    return


@bot.slash_command(
    name="connect",
    description="Connects your minecraft account with your discord account.",
    **USABLE_ANYWHERE,
)
async def connect(interaction: Interaction, input_name: str):

    uid = str(interaction.user.id)
    user_exists = False
    user_id = 0

    file = path.join("src", "database", "users.json")
    with open(file, "r") as f:
        users = json.load(f)

    for user in users["users"]:
        if uid == user["discord"]:
            user_exists = True
            user_id = users["users"].index(user)
        elif input_name.lower() == user["minecraft"].lower():
            other = await bot.fetch_user(int(user["discord"]))
            await interaction.response.send_message(
                f"`{input_name}` is already connected to {other}."
            )
            update_records(interaction, "connect", input_name, False)
            return

    if not user_exists:
        new_user = {
            "minecraft": input_name,
            "discord": uid,
            "background": "grass.jpg",
            "cooldown": 0,
            "last_link": "",
        }
        users["users"].append(new_user)
    else:
        users["users"][user_id]["minecraft"] = input_name

    with open(file, "w") as f:
        users_json = json.dumps(users, indent=4)
        f.write(users_json)

    await interaction.response.send_message(
        f"`{input_name}` has been connected to your discord!"
    )
    update_records(interaction, "connect", input_name, not user_exists)


@bot.slash_command(
    name="disconnect",
    description="Disconnects your minecraft account from your discord account.",
    **USABLE_ANYWHERE,
)
async def disconnect(interaction: Interaction):

    uid = str(interaction.user.id)

    file = path.join("src", "database", "users.json")
    with open(file, "r") as f:
        users = json.load(f)

    for user in users["users"]:
        if uid == user["discord"]:
            users["users"].remove(user)

            with open(file, "w") as f:
                users_json = json.dumps(users, indent=4)
                f.write(users_json)
            await interaction.response.send_message(
                f"`{user['minecraft']}` has been disconnected from your discord."
            )
            update_records(interaction, "disconnect", user["minecraft"], True)
            return

    await interaction.response.send_message(
        f"You are not connected. Please connect your minecraft account with </connect:1149442234513637448> to your discord."
    )
    update_records(interaction, "disconnect", "Unknown", False)


@bot.slash_command(
    name="help",
    description="Don't know where to start?",
    **USABLE_ANYWHERE,
)
async def help(
    interaction: Interaction,
):

    embed = Embed(
        title="Ranked Stats - Help and Commands",
        description="This is the MCSR Ranked Stats bot, made by @Nadoms. Any questions, just dm me :)\nThese are the current available commands:",
        colour=nextcord.Colour.yellow(),
    )

    embed.set_thumbnail(
        url=r"https://mcsrranked.com/_next/image?url=%2Ftest1.png&w=640&q=75"
    )
    embed.add_field(
        name="/card",
        value="`Options: Minecraft username`\n`Defaults: Connected user`\nGenerates the ***statistics card*** for the player that you input.",
        inline=False,
    )
    embed.add_field(
        name="/plot",
        value="`Options: Minecraft username, type of data, season`\n`Defaults: Connected user, elo, current season`\n***Plots a graph*** for the type of data (Elo / Completion time) across the timeframe and for the player you specify.",
        inline=False,
    )
    embed.add_field(
        name="/match",
        value="`Options: Match ID`\n`Defaults: Last ranked match played`\n***Draws a chart*** visualising two player's splits in a game and how they performed on it.",
        inline=False,
    )
    embed.add_field(
        name="/analysis",
        value=(
            "`Options: Minecraft username, season data for player, season data for comparisons, number of games, rank filter`"
            "\n`Defaults: Connected user, current season, player season selection, up to last 300 games, any rank`"
            "\n***Analyses your games*** to give feedback about splits, bastions and overworlds. Use the buttons to flip between them."
            "\nClick [here](https://docs.google.com/document/d/e/2PACX-1vQvNO1Mmf7T2zfaij_rxDsOMUwaVavJcZG68Bfp8-9CkeGyJHoPrvBFxU69apix4E7gVsaV51BiCVwC/pub) for a more in-depth explanation."
        ),
        inline=False,
    )
    embed.add_field(
        name="/race",
        value="`Options: Weekly race number`\n`Defaults: Current race`\n***Returns the leaderboard*** for the weekly race specified.",
        inline=False,
    )
    embed.add_field(
        name="/leaderboard",
        value=(
            "`Subcommands: elo, phase, completion, average, peak, matches, playtime, winrate, "
            "split, bastion, overworld, forfeit_loss, chokerate, comprate, resilience, momentum`\n"
            "`Options: Season, country (elo / phase), rank filter and sample size (if applicable)`\n"
            "`Defaults: Current season, any country, any rank`\n"
            "***Returns the leaderboard*** for the chosen metric, e.g. Elo, fastest completions, or average split / bastion / overworld times."
        ),
        inline=False,
    )
    embed.add_field(
        name="/live",
        value="***Lists current live players*** in MCSR Ranked games.",
        inline=False,
    )
    embed.add_field(
        name="/seed (new!)",
        value=(
            "`Options: Seed ID or match ID`"
            "\n***Shows stats about a seed***: its overworld, bastion and structure, and how players have performed on it."
            "\nClick [here](https://docs.google.com/document/d/e/2PACX-1vQvNO1Mmf7T2zfaij_rxDsOMUwaVavJcZG68Bfp8-9CkeGyJHoPrvBFxU69apix4E7gVsaV51BiCVwC/pub) and scroll down for a more in-depth explanation."
        ),
        inline=False,
    )
    embed.add_field(
        name="/customise",
        value="`Options: Card background`\n`Defaults: Classic`\n***Customises your card*** how you specify, currently with the background.",
        inline=False,
    )
    embed.add_field(
        name="/connect",
        value="`Options: Minecraft username`\n***Connects your discord account*** to a Minecraft username so that you don't have to write it when doing the other commands.",
        inline=False,
    )
    embed.add_field(
        name="/disconnect",
        value="***Removes the connected Minecraft account*** from your discord, useful if you changed name or switched account.",
        inline=False,
    )

    await interaction.send(embed=embed)
    update_records(interaction, "help", "None", True)


def get_user_info(response, input_name):
    file = path.join("src", "database", "users.json")
    with open(file, "r") as f:
        users = json.load(f)

    for user in users["users"]:
        if input_name.lower() == user["minecraft"].lower():
            return user["discord"], user["background"]

    if "discord" in response["connections"]:
        uid = response["connections"]["discord"]["id"]
        return uid, "grass.jpg"

    return "343108228890099713", "grass.jpg"


def get_name(interaction_ctx):
    try:
        uid = str(interaction_ctx.user.id)
    except:
        uid = str(interaction_ctx.message.author.id)

    file = path.join("src", "database", "users.json")
    with open(file, "r") as f:
        users = json.load(f)

    for user in users["users"]:
        if uid == user["discord"]:
            return user["minecraft"]

    return ""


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

    if command == "card":
        stats["stats"]["totalGenerated"] += 1
        stats["stats"]["cards"]["success"] += completed
        stats["stats"]["cards"]["fail"] += 1 - completed

    elif command == "plot":
        stats["stats"]["totalGenerated"] += 1
        stats["stats"]["plots"]["success"] += completed
        stats["stats"]["plots"]["fail"] += 1 - completed

    elif command == "match":
        stats["stats"]["totalGenerated"] += 1
        stats["stats"]["matches"]["success"] += completed
        stats["stats"]["matches"]["fail"] += 1 - completed

    elif command == "analysis":
        stats["stats"]["totalGenerated"] += 1
        stats["stats"]["analyses"]["success"] += completed
        stats["stats"]["analyses"]["fail"] += 1 - completed

    elif command == "race":
        stats["stats"]["totalGenerated"] += 1
        stats["stats"]["races"]["success"] += completed
        stats["stats"]["races"]["fail"] += 1 - completed

    elif command == "leaderboard":
        stats["stats"]["totalGenerated"] += 1
        stats["stats"]["leaderboards"]["success"] += completed
        stats["stats"]["leaderboards"]["fail"] += 1 - completed

    elif command == "live":
        stats["stats"]["totalGenerated"] += 1
        stats["stats"]["lives"]["success"] += completed
        stats["stats"]["lives"]["fail"] += 1 - completed

    elif command == "connect":
        stats["stats"]["connectedUsers"] += 1
        stats["stats"]["connects"]["success"] += completed
        stats["stats"]["connects"]["fail"] += 1 - completed

    elif command == "disconnect":
        stats["stats"]["connectedUsers"] -= 1
        stats["stats"]["disconnects"]["success"] += completed
        stats["stats"]["disconnects"]["fail"] += 1 - completed

    elif command == "help":
        stats["stats"]["helps"] += 1

    elif command == "background":
        stats["stats"]["backgrounds"] += 1

    with open(stats_file, "w") as f:
        stats_json = json.dumps(stats, indent=4)
        f.write(stats_json)


def image_to_file(image, filename, close=True):
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    file = File(buffer, filename=filename)
    if close:
        image.close()
    return file


async def clear_loop():
    repeat = 45
    while True:
        await asyncio.sleep(repeat)
        match_cache.clear()


async def fetch_loop():
    with open(DATABASE_DIR / "last_id.txt") as f:
        latest_reload = int(f.readline())
        latest_load = int(f.readline())
    repeat = 900
    while True:
        # latest_reload = await load_matches.spam_redlime_more(latest_reload, 10000)
        latest_load = await load_matches.spam_redlime(latest_load, 1000)
        with open(DATABASE_DIR / "last_id.txt", "w") as f:
            f.write(f"{latest_reload}\n{latest_load}")
        await asyncio.sleep(repeat)

        ctypes.CDLL("libc.so.6").malloc_trim(0)


async def suggestions_loop():
    await asyncio.sleep(30)
    while True:
        global player_list
        player_list = construct_players.construct_player_list()
        await asyncio.sleep(86400)


async def analysis_loop():
    await asyncio.sleep(60)
    while True:
        await analyse_db.analyse(constants.SEASON)
        for season in ALL_SEASONS[:-1]:
            season = int(season)
            playerbase_file = f"playerbase_s{season}.json"
            manual_analysis = []
            if not (DATABASE_DIR / playerbase_file).exists() or season in manual_analysis:
                await analyse_db.analyse(season, filename=playerbase_file)
        await asyncio.sleep(86400)


if not TESTING_MODE:
    bot.loop.create_task(clear_loop())
    bot.loop.create_task(fetch_loop())
    bot.loop.create_task(suggestions_loop())
    bot.loop.create_task(analysis_loop())
bot.run(getenv(token))
