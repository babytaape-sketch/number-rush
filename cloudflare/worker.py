"""Cloudflare staging health endpoint for NUMBER RUSH.

This is deliberately isolated from the production Telegram bot and game data.
It verifies the Worker runtime and, when configured, the D1 binding.
"""
from workers import Response, WorkerEntrypoint


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        if request.method != "GET" or not request.url.endswith("/health"):
            return Response.json({
                "ok": False,
                "service": "NUMBER RUSH Cloudflare staging",
                "message": "Staging scaffold only; game API migration is in progress.",
            }, status=503)

        result = {
            "ok": True,
            "service": "NUMBER RUSH Cloudflare staging",
            "production": False,
            "database": "not_configured",
        }
        try:
            db = self.env.DB
            tables = await db.prepare(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).all()
            result["database"] = "connected"
            result["tables"] = [row["name"] for row in tables.results]
        except Exception as exc:
            result["database"] = "unavailable"
            result["database_error"] = str(exc)[:240]
            return Response.json(result, status=503)

        return Response.json(result)
