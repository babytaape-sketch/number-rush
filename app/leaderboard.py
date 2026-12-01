"""SQLite leaderboard helpers for the Amvera FastAPI application."""

LEADERBOARD_QUERY = """
WITH ranked AS (
    SELECT 'money' AS metric,
           ROW_NUMBER() OVER (ORDER BY coins DESC, username COLLATE NOCASE ASC, user_id ASC) AS rank,
           user_id, username, photo_url AS avatar_url, coins AS value,
           COALESCE(xp, 0) AS xp, COUNT(*) OVER () AS total_players
    FROM users
    UNION ALL
    SELECT 'spins' AS metric,
           ROW_NUMBER() OVER (ORDER BY total_spins DESC, username COLLATE NOCASE ASC, user_id ASC) AS rank,
           user_id, username, photo_url AS avatar_url, total_spins AS value,
           COALESCE(xp, 0) AS xp, COUNT(*) OVER () AS total_players
    FROM users
    UNION ALL
    SELECT 'xp' AS metric,
           ROW_NUMBER() OVER (ORDER BY COALESCE(xp, 0) DESC, username COLLATE NOCASE ASC, user_id ASC) AS rank,
           user_id, username, photo_url AS avatar_url, COALESCE(xp, 0) AS value,
           COALESCE(xp, 0) AS xp, COUNT(*) OVER () AS total_players
    FROM users
)
SELECT metric, rank, user_id, username, avatar_url, value, xp, total_players
FROM ranked
WHERE rank <= 10 OR user_id = ?
ORDER BY CASE metric WHEN 'money' THEN 1 WHEN 'spins' THEN 2 ELSE 3 END, rank
"""


def build_rankings(rows, user_id, level_info):
    """Build the public API shape from at most 11 rows per ranking."""
    result = {
        "money": {"top": [], "my_rank": None},
        "spins": {"top": [], "my_rank": None},
        "xp": {"top": [], "my_rank": None},
    }
    total_players = 0
    for raw in rows:
        item = dict(raw)
        metric = item["metric"]
        total_players = int(item.get("total_players") or total_players)
        player = {
            "rank": int(item["rank"]),
            "user_id": item["user_id"],
            "username": item["username"],
            "avatar_url": item.get("avatar_url"),
            "value": int(item.get("value") or 0),
            "is_me": str(item["user_id"]) == str(user_id),
        }
        if metric == "xp":
            player["title"] = level_info(item.get("xp"))["title"]
        if player["rank"] <= 10:
            result[metric]["top"].append(player)
        if player["is_me"]:
            result[metric]["my_rank"] = player
    return result, total_players


def build_best_plate_ranking(rows, user_id, value_fn, rarity_names):
    """Build the best-plate ranking while preserving the existing API shape."""
    best_by_player = {}
    for raw in rows:
        plate = dict(raw)
        owner_id = str(plate["owner_id"])
        value = value_fn(plate["number"], plate["rarity"])
        current = best_by_player.get(owner_id)
        if current is None or value > current["value"]:
            best_by_player[owner_id] = {
                "user_id": plate["owner_id"],
                "username": plate["username"],
                "avatar_url": plate.get("photo_url"),
                "number": plate["number"],
                "rarity": plate["rarity"],
                "rarity_ru": rarity_names.get(plate["rarity"], plate["rarity"]),
                "value": value,
            }
    ordered = sorted(
        best_by_player.values(),
        key=lambda item: (-int(item["value"]), str(item["username"]).lower()),
    )
    ranked = [
        {
            "rank": index + 1,
            **item,
            "is_me": str(item["user_id"]) == str(user_id),
        }
        for index, item in enumerate(ordered)
    ]
    return {
        "top": ranked[:10],
        "my_rank": next((item for item in ranked if item["is_me"]), None),
    }
