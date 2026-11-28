"""Isolated Cloudflare staging health endpoint for NUMBER RUSH.

This worker is intentionally disconnected from production data and Telegram.
"""
from workers import Response, WorkerEntrypoint


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        path = request.url.split("?", 1)[0].rstrip("/")
        if request.method != "GET" or path != "/health":
            return Response.json({
                "ok": False,
                "service": "NUMBER RUSH Cloudflare staging",
                "message": "Staging scaffold only; game API migration is in progress.",
            }, status=404)

        result = {
            "ok": True,
            "ready": False,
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
            result["ready"] = True
        except Exception:
            # Missing D1 binding is expected until the user's Cloudflare account
            # is connected. Do not expose runtime or binding details publicly.
            result["database"] = "not_configured"

        return Response.json(result)
