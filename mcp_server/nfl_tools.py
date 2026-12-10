from mcp_server.server import mcp
import nflreadpy as nfl
import polars as pl

pl.Config.set_tbl_rows(-1)

@mcp.tool()
def get_current_nfl_standings():
    # 1. Load completed regular season games for the current season
    current_season = nfl.get_current_season()
    schedules = nfl.load_schedules(current_season).filter(
        (pl.col("game_type") == "REG") & (pl.col("result").is_not_null())
    )

    # 2. Reshape games into team-level rows (home and away)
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

    # 3. Aggregate into overall standings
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

    return standings