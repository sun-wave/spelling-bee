import os

from aiohttp import web


async def start_http_server(is_ready):
    """Serve the endpoints that hosting platforms and uptime monitors ping.

    `/` answers whenever the process is up. `/healthz` answers 503 while is_ready() is
    false, i.e. while the bot isn't connected to Discord.
    """
    async def index(request):
        return web.Response(text="Spelling Bee bot is running")

    async def healthz(request):
        ready = is_ready()
        return web.json_response({"ready": ready}, status=200 if ready else 503)

    app = web.Application()
    app.add_routes([web.get("/", index), web.get("/healthz", healthz)])

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8080"))).start()
    return runner
