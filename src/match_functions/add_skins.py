import asyncio
from io import BytesIO
from os import path

import aiohttp
from PIL import Image

from rankedutils import constants


async def write(chart, uuids):
    middle = 600
    x_values = [middle - 220, middle + 220]
    y_values = [100, 275]

    skins = await asyncio.gather(get_skin(uuids[0], 0), get_skin(uuids[1], 1))
    for i, skin in enumerate(skins):
        x = int(x_values[i] + (i - 1) * skin.size[0])
        chart.paste(skin, (x, y_values[i]), skin)
    return chart


async def get_skin(uuid, i):
    mid = 35
    turn = 30
    yaws = [mid + turn, mid - turn]
    try:
        yaw = yaws[i]
        headers = {
            "User-Agent": constants.USER_AGENT
        }
        async with aiohttp.ClientSession(
            headers=headers, timeout=aiohttp.ClientTimeout(total=2)
        ) as session:
            async with session.get(
                f"https://visage.surgeplay.com/head/250/{uuid}?y={yaw}&p=15"
            ) as response:
                data = await response.read()
        skin = Image.open(BytesIO(data))
    except Exception:
        skin = get_default_skin(i)
    return skin


def get_default_skin(i):
    right_left = ["r", "l"]
    file = path.join("src", "pics", "other", f"{right_left[i]}small_default_head.webp")
    skin = Image.open(file)
    return skin
