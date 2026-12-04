# NUMBER RUSH

Основная и единственная рабочая версия проекта размещается на Amvera.

## Production

- Приложение: https://number-rush-ru-daniilpnmrv.msk1.amvera.tech/
- Backend: FastAPI (`app/main.py`)
- Frontend Telegram Mini App: `web/`
- База данных: SQLite на постоянном диске Amvera (`/data/number_rush.db`)
- Команда запуска: `uvicorn app.main:app --host 0.0.0.0 --port 80`

## Переменные окружения Amvera

- `BOT_TOKEN` — токен Telegram-бота (секрет).
- `DATABASE_PATH=/data/number_rush.db`
- `DEV_MODE=false`

## Telegram

И inline-кнопка команды `/start`, и постоянная кнопка меню должны вести на Amvera URL выше.

Workflow GitHub Actions **Set Telegram Mini App menu to Amvera** устанавливает глобальную кнопку меню на этот адрес. Не переключайте Telegram Mini App на сторонние backend-платформы.

## Локальный запуск

Требуется Python 3.11+.

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Для локальной разработки используйте отдельную тестовую базу и не меняйте production-переменные Amvera.