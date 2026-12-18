from io import BytesIO
from os import path

import aiohttp
from PIL import Image

from rankedutils import constants


async def write(card, uuid):
    skin = await get_skin(uuid)
    card.paste(skin, (round(960 - skin.size[0] / 2), 230), skin)
    return card


async def get_skin(uuid):
    try:
        headers = {
            "User-Agent": constants.USER_AGENT
        }
        async with aiohttp.ClientSession(
            headers=headers, timeout=aiohttp.ClientTimeout(total=10)
        ) as session:
            async with session.get(
                f"https://visage.surgeplay.com/full/832/{uuid}?y=20&p=0"
            ) as response:
                data = await response.read()
        skin = Image.open(BytesIO(data))
    except Exception:
        skin = get_default_skin()
    skin = skin.resize((round(skin.size[0] * 0.85), round(skin.size[1] * 0.85)))
    return skin


def get_default_skin():
    file = path.join("src", "pics", "other", "default_skin.webp")
    skin = Image.open(file)
    return skin
