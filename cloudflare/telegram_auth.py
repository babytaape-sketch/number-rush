"""Pure-Python validation of Telegram Mini App initData."""
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl


def validate_telegram_init_data(raw: str, bot_token: str, now: float | None = None) -> dict:
    """Validate Telegram WebApp initData and return its user object."""
    if not raw or not bot_token:
        raise ValueError("missing initData or bot token")
    pairs = dict(parse_qsl(raw, keep_blank_values=True))
    received_hash = pairs.pop("hash")
    auth_date = int(pairs.get("auth_date", "0"))
    current_time = time.time() if now is None else float(now)
    if current_time - auth_date > 86400 or auth_date > current_time + 60:
        raise ValueError("expired initData")
    data_check = "\n".join(f"{key}={value}" for key, value in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret_key, data_check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received_hash):
        raise ValueError("invalid initData signature")
    user = json.loads(pairs["user"])
    if not isinstance(user, dict) or "id" not in user:
        raise ValueError("initData has no valid user")
    return user
