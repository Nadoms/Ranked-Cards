import numpy as np

from rankedutils import games, insight, rank, numb
from rankedutils.word import percentify


COMMENTS = {
    "ffl": {
        0: "", # "Absolutely unyielding 👑",
        20: "", # "Will persevere as long as there's a chance.",
        40: "", # "Good mental while not afraid to go next.",
        60: "", # "Willing to take some Ls for sanity.",
        80: "", # "Could try playing more seeds out.",
        100: "", # "Despair...",
    },
    "comprate": {
        10: "", # "Barely ever finishes a game.",
        20: "", # "Gets to see the end sometimes.",
        30: "", # "Worth knowing zero at this point.",
        40: "", # "Consistent throughout the run.",
        50: "", # "Highly confident in completing seeds.",
        100: "", # "Plays ranked like no-reset.",
    },
    "chokerate": {
        10: "", # "Can't get more consistent.",
        25: "", # "Goes deathless most games.",
        40: "", # "Throws easy wins pretty often.",
        55: "", # "Needs to work on playing safer.",
        100: "", # "Stop dying!!!!",
    },
}


def main(response, detailed_matches, elo, player_season, compare_season, rank_filter, stats):
    general_comments = {}
    rank_filter_str = "" if rank_filter is None else f" {rank_filter}"
    season_str = f"S{compare_season}"
    general_comments["title"] = (
        f"`{response['nickname']}`'s S{player_season} Performance against {season_str}{rank_filter_str} Players"
    )
    general_comments["description"] = (
        f"This is how `{response['nickname']}` stacks up against the {season_str}{rank_filter_str} playerbase. "
        f"Each comparison references at most {get_player_count(rank_filter, stats['elo'])} players."
        "\nClick [here](https://docs.google.com/document/d/e/2PACX-1vQvNO1Mmf7T2zfaij_rxDsOMUwaVavJcZG68Bfp8-9CkeGyJHoPrvBFxU69apix4E7gVsaV51BiCVwC/pub) for an explanation of what's below."
        "\n[Support the project <3](https://ko-fi.com/naddy_mc)"
    )
    sb = int(response["statistics"]["season"]["bestTime"]["ranked"])
    avg = games.get_avg_completion(response, "season")
    mdn = games.get_mdn_completion(response["uuid"], detailed_matches)
    ffl = games.get_ff_loss(response, "season")
    comprate = games.get_completion_rate(response, "season")
    chokerate, resilience, momentum = insight.fast_misc_stats(response["uuid"], detailed_matches)
    general_comments["sb"] = [
        f"Season Best: `{numb.digital_time(sb)}`",
        percentify(get_attr_ranked(sb, "sb", rank_filter, stats)),
        f"Equal to {rank.get_elo_equivalent(sb, 'sb', compare_season)} S{compare_season} Elo",
    ]
    general_comments["avg"] = [
        f"Avg Finish: `{numb.digital_time(avg)}`",
        percentify(get_attr_ranked(avg, "avg", rank_filter, stats)),
        f"Equal to {rank.get_elo_equivalent(avg, 'avg', compare_season)} S{compare_season} Elo",
    ]
    general_comments["mdn"] = [
        f"Mdn Finish: `{numb.digital_time(mdn)}`",
        percentify(get_attr_ranked(mdn, "mdn", rank_filter, stats)),
        f"Equal to {rank.get_elo_equivalent(mdn, 'mdn', compare_season)} S{compare_season} Elo",
    ]
    if not elo:
        general_comments["elo"] = [f"Elo: `-`"]
    else:
        general_comments["elo"] = [
            f"Elo: `{elo}`",
            percentify(get_attr_ranked(elo, "elo", rank_filter, stats))
        ]
    general_comments["ffl"] = [
        f"Forfeit/Loss: `{ffl:.1%}`",
        percentify(get_attr_ranked(ffl, "ffl", rank_filter, stats)),
    ]
    general_comments["comprate"] = [
        f"Completion Rate: `{comprate:.1%}`",
        percentify(get_attr_ranked(comprate, "comprate", rank_filter, stats)),
    ]
    general_comments["chokerate"] = [
        f"Choke Rate: `{chokerate:.1%}`",
        percentify(get_attr_ranked(chokerate, "chokerate", rank_filter, stats)),
    ]
    general_comments["resilience"] = [
        f"Resilience: `{resilience:.1%}`",
        percentify(get_attr_ranked(resilience, "resilience", rank_filter, stats)),
    ]
    general_comments["momentum"] = [
        f"Momentum: `{momentum:.3f}`",
        percentify(get_attr_ranked(momentum, "momentum", rank_filter, stats)),
    ]

    return general_comments


def get_player_count(rank_filter, elos):
    lower, upper = rank.get_boundaries(rank_filter)
    player_count = sum(1 for elo in elos if lower <= elo < upper)
    return player_count


def get_attr_ranked(value, attr_type, rank_filter, stats):
    attrs = stats[attr_type]
    higher_is_better = ("elo", "peak", "games", "playtime", "winrate", "comprate", "resilience", "momentum")
    if attr_type in higher_is_better:
        attrs = list(reversed(attrs))

    lower, upper = rank.get_boundaries(rank_filter)
    if attr_type == "elo":
        attrs = [attr for attr in attrs if lower <= attr < upper]
    else:
        attrs = [
            attr[0]
            for attr in attrs
            if rank_filter is None or (attr[1] and lower <= attr[1] < upper)
        ]
    if not attrs:
        raise FileExistsError("No players found in this rank to compare to.")

    ranked_attr = round(np.searchsorted(attrs, value) / len(attrs), 3)
    if attr_type not in higher_is_better:
        ranked_attr = 1 - ranked_attr
    return ranked_attr


def get_elo_info(elo):
    tier = [rank.RANKS[rank.get_rank(elo)], rank.get_division(elo)]
    return f"{tier[0]} {tier[1]}"


def get_comments(value, attr):
    for threshold in COMMENTS[attr]:
        if value <= threshold:
            return COMMENTS[attr][threshold]
    raise ValueError(f"Value {value} for {attr} is not within bounds.")
