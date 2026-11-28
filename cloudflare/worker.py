"""Minimal Cloudflare Python Worker health check.

This is a staging scaffold only. It does not expose the production FastAPI
application and does not receive Telegram updates or access game data.
"""
from workers import Response, WorkerEntrypoint


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        if request.method == "GET" and request.url.endswith("/health"):
            return Response.json({
                "ok": True,
                "service": "NUMBER RUSH Cloudflare staging scaffold",
                "production": False,
            })
        return Response.json({
            "ok": False,
            "message": "Cloudflare staging scaffold only; game API is not migrated yet.",
        }, status=503)
