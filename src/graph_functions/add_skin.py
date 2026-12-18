from os import path
from io import BytesIO

import aiohttp
from PIL import Image

from rankedutils import constants


async def write(graph, uuid):
    skin = await get_skin(uuid)
    graph.paste(skin, (0, 0), skin)
    return graph


async def get_skin(uuid):
    try:
        headers = {
            "User-Agent": constants.USER_AGENT
        }
        async with aiohttp.ClientSession(
            headers=headers, timeout=aiohttp.ClientTimeout(total=2)
        ) as session:
            async with session.get(
                f"https://visage.surgeplay.com/head/120/{uuid}?y=65&p=15"
            ) as response:
                data = await response.read()
        skin = Image.open(BytesIO(data))
    except Exception:
        skin = get_default_skin()
    return skin


def get_default_skin():
    file = path.join("src", "pics", "other", "default_head.webp")
    skin = Image.open(file)
    return skin
