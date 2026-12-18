import aiohttp


async def main(uuid):
    try:
        skin = f"https://visage.surgeplay.com/head/250/{uuid}?y=5&p=15"
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2)) as session:
            async with session.get(skin) as response:
                await response.read()
    except Exception:
        skin = "https://cdn.discordapp.com/attachments/818965226291593268/1258028009718550618/lsmall_default_head.webp"
    return skin
