"""Flask website for exploring Penn State football games and play-by-play."""

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache

from flask import Flask, Response, abort, render_template, request
import pandas as pd

import db


app = Flask(__name__)

QUARTER_ORDER = ["Q1", "Q2", "Q3", "Q4", "OT1", "OT2", "OT3", "OT4"]
PLAY_COLORS = {"Rush": "#001e44", "Pass": "#6b8fb5", "Other": "#c7d7e8"}
PLAY_COLUMNS = [
	"quarter",
	"unit",
	"score_state",
	"penn_state_score_before_play",
	"opponent_score_before_play",
	"down",
	"yards_to_go",
	"play_kind",
	"yards_gained",
	"success",
	"explosive_pass_15_plus",
	"play_value_ppa",
	"scoring",
	"play_description",
]
ESPN_TEAMS_URL = (
	"https://site.api.espn.com/apis/site/v2/sports/football/"
	"college-football/teams?limit=500"
)


def _team_key(name: str) -> str:
	return re.sub(r"[^a-z0-9]", "", name.casefold())


@lru_cache(maxsize=1)
def _team_logo_index() -> dict[str, str]:
	"""Fetch the college-team logo index once per app process."""
	api_request = urllib.request.Request(
		ESPN_TEAMS_URL,
		headers={"Accept": "application/json", "User-Agent": "PennStateGameExplorer"},
	)
	try:
		with urllib.request.urlopen(api_request, timeout=8) as response:
			payload = json.loads(response.read().decode("utf-8"))
	except (OSError, ValueError, urllib.error.URLError) as error:
		app.logger.warning("Could not load team logos from ESPN: %s", error)
		return {}

	if not isinstance(payload, dict):
		app.logger.warning("ESPN returned an unexpected college-team response.")
		return {}

	sports = payload.get("sports", [])
	if not isinstance(sports, list):
		app.logger.warning("ESPN returned an unexpected college-team response.")
		return {}

	index = {}
	for sport in sports:
		if not isinstance(sport, dict):
			continue
		leagues = sport.get("leagues", [])
		if not isinstance(leagues, list):
			continue
		for league in leagues:
			if not isinstance(league, dict):
				continue
			teams = league.get("teams", [])
			if not isinstance(teams, list):
				continue
			for entry in teams:
				if not isinstance(entry, dict):
					continue
				team = entry.get("team", {})
				if not isinstance(team, dict):
					continue
				logos = team.get("logos", [])
				if not isinstance(logos, list):
					continue
				logo_url = next(
					(
						logo.get("href")
						for logo in logos
						if isinstance(logo, dict)
						and isinstance(logo.get("href"), str)
						and "/teamlogos/ncaa/500/" in logo["href"]
					),
					None,
				)
				if not logo_url:
					continue
				parsed_url = urllib.parse.urlsplit(logo_url)
				if (
					parsed_url.scheme != "https"
					or parsed_url.hostname != "a.espncdn.com"
				):
					continue
				aliases = [
					team.get(field)
					for field in (
						"displayName",
						"shortDisplayName",
						"location",
						"name",
						"abbreviation",
					)
				]
				alternate_names = team.get("alternateNames", [])
				if isinstance(alternate_names, list):
					aliases.extend(alternate_names)
				for alias in aliases:
					if isinstance(alias, str) and _team_key(alias):
						index.setdefault(_team_key(alias), logo_url)

	return index


def _mean_or_none(values: pd.Series) -> float | None:
	values = pd.to_numeric(values, errors="coerce").dropna()
	return float(values.mean()) if not values.empty else None


def _fmt_number(value: float | None, digits: int = 1) -> str:
	return f"{value:.{digits}f}" if value is not None and pd.notna(value) else "N/A"


def _fmt_percent(value: float | None) -> str:
	return f"{value:.1%}" if value is not None and pd.notna(value) else "N/A"


def _game_stats(plays: pd.DataFrame) -> dict[str, str]:
	run_pass = plays.loc[plays["play_kind"].isin(["Rush", "Pass"])]
	return {
		"total_plays": f"{len(plays):,}",
		"rush_share": _fmt_percent(
			float(run_pass["play_kind"].eq("Rush").mean())
			if not run_pass.empty
			else None
		),
		"average_yards": _fmt_number(_mean_or_none(plays["yards_gained"])),
		"success_rate": _fmt_percent(_mean_or_none(plays["success"])),
		"average_ppa": _fmt_number(_mean_or_none(plays["play_value_ppa"]), 2),
		"explosive_rate": _fmt_percent(
			_mean_or_none(plays["explosive_pass_15_plus"])
		),
		"scoring_rate": _fmt_percent(_mean_or_none(plays["scoring"])),
	}


def _quarter_sort_key(quarter: str) -> tuple[int, str]:
	try:
		return QUARTER_ORDER.index(quarter), quarter
	except ValueError:
		return len(QUARTER_ORDER), quarter


def _chart_data(plays: pd.DataFrame) -> dict:
	quarters = sorted(plays["quarter"].dropna().unique().tolist(), key=_quarter_sort_key)
	play_kinds = sorted(plays["play_kind"].dropna().unique().tolist())
	datasets = []
	yards_datasets = []

	for play_kind in play_kinds:
		kind_plays = plays.loc[plays["play_kind"].eq(play_kind)]
		counts = kind_plays.groupby("quarter", observed=True).size()
		average_yards = kind_plays.groupby("quarter", observed=True)[
			"yards_gained"
		].mean()
		color = PLAY_COLORS.get(play_kind, PLAY_COLORS["Other"])
		datasets.append(
			{
				"label": play_kind,
				"data": [int(counts.get(quarter, 0)) for quarter in quarters],
				"backgroundColor": color,
			}
		)
		yards_datasets.append(
			{
				"label": play_kind,
				"data": [
					float(average_yards[quarter])
					if quarter in average_yards and pd.notna(average_yards[quarter])
					else None
					for quarter in quarters
				],
				"borderColor": color,
				"backgroundColor": color,
				"tension": 0.25,
				"spanGaps": False,
			}
		)

	return {
		"labels": quarters,
		"play_mix": datasets,
		"average_yards": yards_datasets,
	}


def _matchup_analysis(
	plays: pd.DataFrame, unit: str, opponent: str
) -> tuple[list[dict], dict | None]:
	play_types = []
	for play_kind, kind_plays in plays.groupby("play_kind", observed=True):
		play_types.append(
			{
				"play_kind": play_kind,
				"plays": len(kind_plays),
				"average_yards": _mean_or_none(kind_plays["yards_gained"]),
				"success_rate": _mean_or_none(kind_plays["success"]),
				"average_ppa": _mean_or_none(kind_plays["play_value_ppa"]),
				"scoring_rate": _mean_or_none(kind_plays["scoring"]),
				"explosive_rate": _mean_or_none(
					kind_plays["explosive_pass_15_plus"]
				),
			}
		)
	play_types.sort(key=lambda row: row["play_kind"])
	if not play_types:
		return play_types, None

	rankable_play_types = [
		row
		for row in play_types
		if any(
			value is not None
			for value in (
				row["average_ppa"],
				row["success_rate"],
				row["average_yards"],
			)
		)
	]
	if not rankable_play_types:
		return play_types, None

	def performance_key(row: dict) -> tuple[float, float, float]:
		return tuple(
			value if value is not None else float("-inf")
			for value in (
				row["average_ppa"],
				row["success_rate"],
				row["average_yards"],
			)
		)

	if unit == "Penn State offense":
		best = max(rankable_play_types, key=performance_key)
		summary = (
			f"Lean {best['play_kind']} against {opponent}: it was Penn State's "
			f"most productive play type in this matchup, with "
			f"{_fmt_number(best['average_yards'])} yards per play and "
			f"{_fmt_percent(best['success_rate'])} success across "
			f"{best['plays']} plays."
		)
		if best["average_ppa"] is not None:
			summary += f" Average PPA was {_fmt_number(best['average_ppa'], 2)}."
	else:
		least_effective = min(rankable_play_types, key=performance_key)
		most_effective = max(rankable_play_types, key=performance_key)
		summary = (
			f"Defensively, the opponent was least productive on "
			f"{least_effective['play_kind']} plays against Penn State "
			f"({_fmt_number(least_effective['average_yards'])} yards per play; "
			f"{_fmt_percent(least_effective['success_rate'])} success across "
			f"{least_effective['plays']} plays). Prioritize taking away its "
			f"most productive type, {most_effective['play_kind']}."
		)
		if most_effective["average_ppa"] is not None:
			summary += (
				f" That type averaged {_fmt_number(most_effective['average_ppa'], 2)} "
				"PPA."
			)

	return play_types, {
		"summary": summary,
		"caveat": (
			"Matchup-based tendency, not a guaranteed prediction. "
			"Recommendations use only the selected game's recorded plays."
		),
	}


def _game_label(game: pd.Series) -> str:
	week = int(game["week"]) if pd.notna(game["week"]) else "?"
	return (
		f"Week {week} | {game['opponent']} | {game['result']} "
		f"({int(game['penn_state_points'])}-{int(game['opponent_points'])})"
	)


def _team_profiles(games: pd.DataFrame) -> dict[str, dict]:
	profiles: dict[str, dict] = {}
	for _, game in games.iterrows():
		penn_state_points = game["penn_state_points"]
		opponent_points = game["opponent_points"]
		opponent = str(game["opponent"])
		if pd.isna(penn_state_points) or pd.isna(opponent_points):
			continue
		penn_state_points = float(penn_state_points)
		opponent_points = float(opponent_points)
		penn_state = profiles.setdefault(
			"Penn State",
			{"games": 0, "points_for": 0.0, "points_against": 0.0, "record": [0, 0, 0]},
		)
		opponent_profile = profiles.setdefault(
			opponent,
			{"games": 0, "points_for": 0.0, "points_against": 0.0, "record": [0, 0, 0]},
		)
		for profile, points_for, points_against in (
			(penn_state, penn_state_points, opponent_points),
			(opponent_profile, opponent_points, penn_state_points),
		):
			profile["games"] += 1
			profile["points_for"] += points_for
			profile["points_against"] += points_against

		if penn_state_points > opponent_points:
			penn_state["record"][0] += 1
			opponent_profile["record"][1] += 1
		elif penn_state_points < opponent_points:
			penn_state["record"][1] += 1
			opponent_profile["record"][0] += 1
		else:
			penn_state["record"][2] += 1
			opponent_profile["record"][2] += 1

	for profile in profiles.values():
		profile["points_for_per_game"] = profile["points_for"] / profile["games"]
		profile["points_against_per_game"] = (
			profile["points_against"] / profile["games"]
		)
		profile["record_label"] = "-".join(map(str, profile["record"]))
	return profiles


def _predict_matchup(
	profiles: dict[str, dict], team_a: str, team_b: str
) -> dict | None:
	if team_a == team_b or team_a not in profiles or team_b not in profiles:
		return None
	profile_a = profiles[team_a]
	profile_b = profiles[team_b]
	team_a_score = (
		profile_a["points_for_per_game"]
		+ profile_b["points_against_per_game"]
	) / 2
	team_b_score = (
		profile_b["points_for_per_game"]
		+ profile_a["points_against_per_game"]
	) / 2
	winner = (
		team_a
		if team_a_score > team_b_score
		else team_b
		if team_b_score > team_a_score
		else None
	)
	return {
		"team_a_score": team_a_score,
		"team_b_score": team_b_score,
		"winner": winner,
		"team_a_games": profile_a["games"],
		"team_b_games": profile_b["games"],
	}


@app.get("/")
def home():
	logos = _team_logo_index()
	return render_template(
		"home.html",
		penn_state_logo=logos.get(_team_key("Penn State")),
	)


@app.get("/explorer")
def index():
	try:
		games = db.load_games()
	except RuntimeError as error:
		app.logger.exception("Could not load game data from TiDB")
		return render_template("index.html", page_error=str(error)), 503

	if games.empty:
		return render_template("index.html", games_available=False)

	seasons = sorted(games["season"].dropna().astype(int).unique().tolist())
	requested_season = request.args.get("season", type=int)
	selected_season = requested_season if requested_season in seasons else seasons[-1]
	season_games = games.loc[games["season"].eq(selected_season)].copy()

	requested_game_id = request.args.get("game_id", type=int)
	selected_rows = season_games.loc[season_games["game_id"].eq(requested_game_id)]
	selected_game = (
		selected_rows.iloc[0] if not selected_rows.empty else season_games.iloc[0]
	)
	selected_game_id = int(selected_game["game_id"])
	logos = _team_logo_index()
	penn_state_logo = logos.get(_team_key("Penn State"))
	opponent_logo = logos.get(_team_key(str(selected_game["opponent"])))
	team_profiles = _team_profiles(season_games)
	team_options = sorted(team_profiles)
	requested_team_a = request.args.get("compare_team_a", "Penn State")
	compare_team_a = (
		requested_team_a if requested_team_a in team_profiles else "Penn State"
	)
	requested_team_b = request.args.get(
		"compare_team_b", str(selected_game["opponent"])
	)
	compare_team_b = (
		requested_team_b
		if requested_team_b in team_profiles and requested_team_b != compare_team_a
		else next(
			(team for team in team_options if team != compare_team_a),
			compare_team_a,
		)
	)
	comparison = _predict_matchup(team_profiles, compare_team_a, compare_team_b)
	comparison_profiles = [
		{
			"name": team,
			"logo": logos.get(_team_key(team)),
			"profile": team_profiles[team],
		}
		for team in (compare_team_a, compare_team_b)
		if team in team_profiles
	]
	selected_view = request.args.get("view", "overview")
	valid_views = {
		"overview",
		"analysis",
		"situations",
		"plays",
		"compare",
		"game-comparison",
	}
	if selected_view not in valid_views:
		selected_view = "overview"
	game_options = [
		{"id": int(row["game_id"]), "label": _game_label(row)}
		for _, row in season_games.iterrows()
	]
	date_label = (
		pd.to_datetime(selected_game["start_date"]).strftime("%B %d, %Y").replace(" 0", " ")
		if pd.notna(selected_game["start_date"])
		else f"Week {int(selected_game['week'])}"
		if pd.notna(selected_game["week"])
		else "Date unavailable"
	)

	unit = request.args.get("unit", "Penn State offense")
	if unit not in ("Penn State offense", "Penn State defense"):
		unit = "Penn State offense"
	quarter = request.args.get("quarter", "All quarters")

	try:
		plays = db.load_game_plays(selected_game_id).reindex(
			columns=[*PLAY_COLUMNS, "play_id"]
		)
	except RuntimeError as error:
		app.logger.exception("Could not load play-by-play from TiDB")
		return render_template(
			"index.html",
			page_error=str(error),
			games_available=True,
		), 503

	unit_plays = plays.loc[plays["unit"].eq(unit)].copy()
	quarter_options = [
		value for value in QUARTER_ORDER if value in unit_plays["quarter"].unique()
	]
	quarter_options.extend(
		sorted(
			value
			for value in unit_plays["quarter"].dropna().unique()
			if value not in quarter_options and value != "Unknown"
		)
	)
	if quarter not in quarter_options and quarter != "All quarters":
		quarter = "All quarters"
	filtered_plays = (
		unit_plays
		if quarter == "All quarters"
		else unit_plays.loc[unit_plays["quarter"].eq(quarter)].copy()
	)

	stats = _game_stats(filtered_plays)
	comparison_game_options = [
		{"id": int(row["game_id"]), "label": _game_label(row)}
		for _, row in season_games.loc[
			~season_games["game_id"].eq(selected_game_id)
		].iterrows()
	]
	requested_comparison_game_id = request.args.get("compare_game_id", type=int)
	valid_comparison_ids = {
		option["id"] for option in comparison_game_options
	}
	comparison_game_id = (
		requested_comparison_game_id
		if requested_comparison_game_id in valid_comparison_ids
		else comparison_game_options[0]["id"]
		if comparison_game_options
		else None
	)
	comparison_game = None
	comparison_game_stats = None
	if comparison_game_id is not None:
		comparison_game = season_games.loc[
			season_games["game_id"].eq(comparison_game_id)
		].iloc[0].to_dict()
	if selected_view == "game-comparison" and comparison_game is not None:
		try:
			other_game_plays = db.load_game_plays(comparison_game_id).reindex(
				columns=[*PLAY_COLUMNS, "play_id"]
			)
		except RuntimeError as error:
			app.logger.exception("Could not load comparison game plays from TiDB")
			return render_template(
				"index.html",
				page_error=str(error),
				games_available=True,
			), 503
		other_unit_plays = other_game_plays.loc[
			other_game_plays["unit"].eq(unit)
		]
		if quarter != "All quarters":
			other_unit_plays = other_unit_plays.loc[
				other_unit_plays["quarter"].eq(quarter)
			]
		if not other_unit_plays.empty:
			comparison_game_stats = _game_stats(other_unit_plays)
	play_type_rows, recommendation = _matchup_analysis(
		filtered_plays, unit, str(selected_game["opponent"])
	)

	state_summary = (
		filtered_plays.loc[filtered_plays["score_state"].ne("Unknown")]
		.groupby(["quarter", "score_state"], observed=True)
		.agg(
			plays=("play_id", "count"),
			average_yards=("yards_gained", "mean"),
			success_rate=("success", "mean"),
			average_ppa=("play_value_ppa", "mean"),
		)
		.reset_index()
		.rename(
			columns={
				"quarter": "Quarter",
				"score_state": "Penn State score before play",
				"plays": "Plays",
				"average_yards": "Average yards",
				"success_rate": "Success rate",
				"average_ppa": "Average play value (PPA)",
			}
		)
	)
	state_rows = (
		state_summary.astype(object)
		.where(pd.notna(state_summary), None)
		.to_dict("records")
	)
	play_rows = (
		filtered_plays[PLAY_COLUMNS]
		.sort_values(["quarter", "down"], na_position="last")
		.astype(object)
		.where(pd.notna(filtered_plays[PLAY_COLUMNS]), None)
		.to_dict("records")
	)

	return render_template(
		"index.html",
		games_available=True,
		games_count=len(games),
		seasons_count=len(seasons),
		seasons=seasons,
		selected_season=selected_season,
		game_options=game_options,
		selected_game_id=selected_game_id,
		selected_game=selected_game,
		comparison_game_options=comparison_game_options,
		comparison_game_id=comparison_game_id,
		comparison_game=comparison_game,
		comparison_game_stats=comparison_game_stats,
		penn_state_logo=penn_state_logo,
		opponent_logo=opponent_logo,
		team_options=team_options,
		compare_team_a=compare_team_a,
		compare_team_b=compare_team_b,
		comparison=comparison,
		comparison_profiles=comparison_profiles,
		selected_view=selected_view,
		date_label=date_label,
		unit=unit,
		quarter=quarter,
		quarter_options=quarter_options,
		stats=stats,
		play_type_rows=play_type_rows,
		recommendation=recommendation,
		chart_data=_chart_data(filtered_plays) if not filtered_plays.empty else None,
		state_rows=state_rows,
		play_rows=play_rows,
	)


@app.get("/download.csv")
def download_csv():
	game_id = request.args.get("game_id", type=int)
	if game_id is None:
		abort(400, description="Choose a game before downloading plays.")

	unit = request.args.get("unit", "Penn State offense")
	if unit not in ("Penn State offense", "Penn State defense"):
		abort(400, description="Choose a valid side of the ball.")

	try:
		plays = db.load_game_plays(game_id).reindex(
			columns=[*PLAY_COLUMNS, "play_id"]
		)
	except RuntimeError as error:
		app.logger.exception("Could not load plays for CSV download")
		return str(error), 503

	plays = plays.loc[plays["unit"].eq(unit)].copy()
	quarter = request.args.get("quarter", "All quarters")
	if quarter != "All quarters":
		plays = plays.loc[plays["quarter"].eq(quarter)]
	csv_data = plays[PLAY_COLUMNS].to_csv(index=False)
	return Response(
		csv_data,
		mimetype="text/csv",
		headers={
			"Content-Disposition": f"attachment; filename=penn-state-{game_id}-plays.csv"
		},
	)


if __name__ == "__main__":
	app.run()
