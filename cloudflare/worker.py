"""NUMBER RUSH Cloudflare staging: FastAPI on Workers + D1 + static frontend."""
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from workers import asgi

app = FastAPI(title="NUMBER RUSH API", docs_url=None, redoc_url=None)

PROGRESS_HTML = """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>NUMBER RUSH — перенос</title><style>body{font:16px system-ui;max-width:760px;margin:40px auto;padding:0 18px;background:#0b1018;color:#edf2f8}section{background:#151e2b;padding:18px;border-radius:14px;margin:14px 0}small{color:#aab7c8}</style><h1>NUMBER RUSH</h1><p>Тестовая версия Cloudflare. Render остаётся основной рабочей версией до завершения проверки.</p><section><b>Основа сервера</b><p>FastAPI на Cloudflare Workers</p><small>Проверка API и D1 выполняется через /health.</small></section><section><b>Следующие этапы</b><p>Применить D1-схему → перенести игровые API → подключить Telegram webhook → проверить Mini App.</p></section></html>"""


@app.get("/health")
async def health(request: Request):
    env = request.scope["env"]
    result = {
        "ok": True,
        "ready": False,
        "service": "NUMBER RUSH Cloudflare staging",
        "runtime": "fastapi",
        "production": False,
        "database": "not_configured",
        "tables": [],
    }
    try:
        db = env.DB
        rows = await db.prepare(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).all()
        result["database"] = "connected"
        result["tables"] = [row["name"] for row in rows.results]
        required = {"users", "plates", "listings", "market_transactions"}
        result["ready"] = required.issubset(set(result["tables"]))
        result["migration_required"] = not result["ready"]
    except Exception:
        result["ok"] = False
        result["database"] = "unavailable"
    return JSONResponse(result)


@app.get("/progress")
async def progress():
    return HTMLResponse(PROGRESS_HTML)


@app.get("/api/status")
async def api_status(request: Request):
    health_result = await health(request)
    data = health_result.body
    import json
    return JSONResponse(json.loads(data))


@app.api_route("/{path:path}", methods=["GET", "HEAD"])
async def frontend(path: str, request: Request):
    env = request.scope["env"]
    asset_path = path or "index.html"
    asset_url = f"https://assets.local/{asset_path}"
    upstream = await env.ASSETS.fetch(asset_url)
    body = await upstream.bytes()
    return Response(
        content=body,
        status_code=upstream.status,
        headers=dict(upstream.headers),
    )


Default = asgi.entrypoint(app)
