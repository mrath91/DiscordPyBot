"""
The tools the chat model calls for NFL data. No user is involved, so one
instance serves every reply (see __main__.py).
"""
from __future__ import annotations
import asyncio

import nflreadpy as nfl
import polars as pl

# The tools NFLTools offers, for startup to list
TOOL_NAMES = ("get_current_nfl_standings",)


def _standings_csv() -> str:
    """This season's regular-season standings as CSV. Blocks while it fetches."""
    # 1. Completed regular-season games for the current season
    season = nfl.get_current_season()
    schedules = nfl.load_schedules(season).filter(
        (pl.col("game_type") == "REG") & (pl.col("result").is_not_null())
    )

    # 2. One row per team per game (home and away)
    home = schedules.select(
        pl.col("home_team").alias("team"),
        pl.col("home_score").alias("pf"),
        pl.col("away_score").alias("pa"),
    )
    away = schedules.select(
        pl.col("away_team").alias("team"),
        pl.col("away_score").alias("pf"),
        pl.col("home_score").alias("pa"),
    )
    games = pl.concat([home, away]).with_columns(
        win=(pl.col("pf") > pl.col("pa")).cast(pl.Int32),
        loss=(pl.col("pf") < pl.col("pa")).cast(pl.Int32),
        tie=(pl.col("pf") == pl.col("pa")).cast(pl.Int32),
    )

    # 3. Overall standings, best first
    standings = (
        games.group_by("team")
        .agg(
            pl.len().alias("games"),
            pl.col("win").sum().alias("wins"),
            pl.col("loss").sum().alias("losses"),
            pl.col("tie").sum().alias("ties"),
            pl.col("pf").sum().alias("pf"),
            pl.col("pa").sum().alias("pa"),
        )
        .with_columns(
            win_pct=((pl.col("wins") + 0.5 * pl.col("ties")) / pl.col("games")).round(3),
            point_diff=(pl.col("pf") - pl.col("pa")),
        )
        .sort(["win_pct", "point_diff"], descending=True)
    )
    return f"{season} NFL regular season (pf/pa: points for/against)\n" + standings.write_csv()


class NFLTools:
    """
    NFL tools. Fits LLMService's Tools protocol (ollama_tools + call), like
    every toolset in tools/.
    """

    def ollama_tools(self) -> list[dict]:
        """This toolset's tools, in the format Ollama's chat(tools=...) expects."""
        return [{
            "type": "function",
            "function": {
                "name": "get_current_nfl_standings",
                "description": (
                    "Get this season's NFL regular-season standings: every team's wins, "
                    "losses, ties, win percentage and points for and against, best first."
                ),
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        }]

    async def call(self, name: str, arguments: dict) -> str:
        """Runs the tool and returns its result as text, errors included."""
        if name == "get_current_nfl_standings":
            try:
                # nflreadpy downloads the schedule, so it runs off the event loop
                return await asyncio.to_thread(_standings_csv)
            except Exception as e:
                return f"Error: couldn't get NFL standings: {e}"
        return f"Error: there's no NFL tool called '{name}'."
