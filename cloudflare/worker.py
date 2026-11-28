"""Isolated Cloudflare staging endpoints for NUMBER RUSH.

This worker is intentionally disconnected from production data and Telegram.
"""
from workers import Response, WorkerEntrypoint


PROGRESS_HTML = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>NUMBER RUSH — ход переноса</title>
<style>
:root{color-scheme:dark;font-family:system-ui,-apple-system,sans-serif;background:#080b10;color:#eef2f8}
body{max-width:760px;margin:0 auto;padding:28px 18px 48px}
h1{font-size:26px;margin:0 0 8px}p{color:#aab5c5;line-height:1.55}
.card{background:#111823;border:1px solid #263244;border-radius:14px;padding:16px;margin:14px 0}
.item{display:flex;gap:12px;align-items:flex-start;padding:12px 0;border-bottom:1px solid #263244}
.item:last-child{border:0}.dot{width:10px;height:10px;border-radius:50%;background:#e0a33b;margin-top:7px;flex:none}
.done .dot{background:#35bd83}.todo .dot{background:#64748b}
small{display:block;color:#9eabbc;margin-top:4px}
.tag{display:inline-block;border-radius:20px;padding:4px 9px;background:#392d18;color:#f2c879;font-size:12px}
footer{color:#78869a;font-size:12px;margin-top:24px}
</style>
</head>
<body>
<h1>NUMBER RUSH</h1>
<p>Журнал переноса на Cloudflare. Рабочая версия на Render остаётся основной, пока перенос не пройдёт проверку.</p>
<div class="card"><span class="tag">В работе</span><p><b>Текущий этап:</b> подготовка Cloudflare Worker и перенос серверной логики.</p></div>
<div class="card">
<div class="item done"><span class="dot"></span><div><b>Cloudflare Worker создан</b><small>Сборка staging проходит; тестовый адрес доступен.</small></div></div>
<div class="item done"><span class="dot"></span><div><b>D1 база создана и привязана в конфигурации</b><small>Подключение и применение миграций ещё требуют проверки.</small></div></div>
<div class="item done"><span class="dot"></span><div><b>Начальная схема D1 подготовлена</b><small>SQL-файл добавлен в ветку cloudflare-migration; таблицы ещё не применены.</small></div></div>
<div class="item"><span class="dot"></span><div><b>Проверить D1 соединение и применить миграции</b><small>Следующий технический этап.</small></div></div>
<div class="item"><span class="dot"></span><div><b>Перенести API и игровую логику</b><small>26 маршрутов FastAPI, включая инвентарь, рынок, аукционы и платежи.</small></div></div>
<div class="item"><span class="dot"></span><div><b>Перенести Telegram webhook и фоновые задачи</b><small>Заменить polling и потоки на подходящие механизмы Cloudflare.</small></div></div>
<div class="item"><span class="dot"></span><div><b>Проверить игру и переключить Mini App</b><small>Только после полного тестирования; Render останется резервом.</small></div></div>
</div>
<footer>Обновлено: 28 ноября 2026 · Статусы отражают только подтверждённые изменения в проекте.</footer>
</body></html>"""


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        path = request.url.split("?", 1)[0].rstrip("/")
        if request.method != "GET":
            return Response.json({"ok": False, "error": "method_not_allowed"}, status=405)

        if path == "/progress":
            return Response(
                PROGRESS_HTML,
                headers={"content-type": "text/html; charset=utf-8"},
            )

        if path != "/health":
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
            result["database"] = "not_configured"

        return Response.json(result)
