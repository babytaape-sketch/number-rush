"""Pure validation helpers for Telegram Stars invoice updates."""


def validate_star_payment(
    package_id,
    package,
    payload,
    *,
    sender_id,
    currency,
    total_amount,
    charge_id=None,
    require_charge_id=False,
):
    """Validate an invoice payload against the package and Telegram update.

    Used for both pre-checkout and successful-payment updates. This function
    deliberately performs no database or Telegram API operations.
    """
    if not isinstance(payload, dict) or not isinstance(package, dict):
        return False
    if not isinstance(package_id, str) or not package_id:
        return False
    if payload.get("package_id") != package_id:
        return False
    user_id = str(payload.get("user_id") or "")
    if not user_id or user_id != str(sender_id or ""):
        return False
    if currency != "XTR":
        return False
    try:
        expected_stars = int(package["stars"])
        expected_coins = int(package["coins"])
        received_stars = int(total_amount)
        received_coins = int(payload.get("coins", -1))
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    if expected_stars <= 0 or received_stars != expected_stars:
        return False
    if received_coins != expected_coins:
        return False
    if require_charge_id and not str(charge_id or "").strip():
        return False
    return True
