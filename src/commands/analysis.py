import asyncio
from datetime import datetime
import json
from pathlib import Path

import requests

from analysis_functions import (
    bastion_insights,
    get_skin,
    get_comments,
    split_insights,
    ow_insights,
)
from rankedutils import constants
from rankedutils.word import process_split


async def main(response, num_comps, detailed_matches, player_season, compare_season, rank_filter=None, use_median=False):
    uuid = response["uuid"]
    elo = response["seasonResult"]["last"]["eloRate"]
    if elo:
        elo = int(elo)

    then = datetime.now()
    skin = await get_skin.main(uuid)
    then = process_split(then, "Finding skin")

    season_suffix = "" if int(compare_season) == constants.SEASON else f"_s{compare_season}"
    mdn_suffix = "" if not use_median else "_mdn"
    playerbase_file = Path("src") / "database" / f"playerbase{season_suffix}.json"

    with open(playerbase_file, "r") as f:
        playerbase = json.load(f)
    general_comments = get_comments.main(
        response,
        detailed_matches,
        elo,
        player_season,
        compare_season,
        rank_filter,
        playerbase["stats"],
    )
    then = process_split(then, "Generating insights")
    split_comm, split_polygon, split_chart, fortblind_polygon, fortblind_chart = split_insights.main(
        uuid,
        detailed_matches,
        elo,
        player_season,
        num_comps,
        rank_filter,
        use_median,
        playerbase[f"split{mdn_suffix}"],
    )
    then = process_split(then, "Recognising split performance")
    ow_comm, ow_polygon, ow_chart = ow_insights.main(
        uuid,
        detailed_matches,
        rank_filter,
        use_median,
        playerbase[f"ow{mdn_suffix}"],
    )
    then = process_split(then, "Recognising OW performance")
    if int(player_season) >= 5 and int(compare_season) >= 5:
        bastion_comm, bastion_polygon, bastion_chart = bastion_insights.main(
            uuid,
            detailed_matches,
            elo,
            player_season,
            rank_filter,
            use_median,
            playerbase[f"bastion{mdn_suffix}"],
        )
        then = process_split(then, "Recognising bastion performance")
    else:
        bastion_comm = bastion_polygon = bastion_chart = None

    comments = {
        "general": general_comments,
        "splits": split_comm,
        "ow": ow_comm,
        "bastion": bastion_comm,
    }

    images = {
        "split": {
            "performance": {
                "separate": split_polygon,
                "combined": fortblind_polygon,
            },
            "timesaves": {
                "separate": split_chart,
                "combined": fortblind_chart,
            },
        },
        "ow": {
            "performance": ow_polygon,
            "timesaves": ow_chart,
        },
        "bastion": {
            "performance": bastion_polygon,
            "timesaves": bastion_chart,
        }
    }

    return skin, comments, images


if __name__ == "__main__":
    INPUT_NAME = "Nadoms"
    glob_response = requests.get(
        f"https://mcsrranked.com/api/users/{INPUT_NAME}", timeout=10
    ).json()
    asyncio.run(main(glob_response)).show()
