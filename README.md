# NittanyStats

An interactive Flask website for exploring Penn State game performance.
Game results and play-by-play are stored in the project's TiDB Cloud database.

## Run locally

1. Install Python 3.10 or newer and the project dependencies:

   ```powershell
   python -m pip install -r requirements.txt
   ```

2. Set `TIDB_HOST`, `TIDB_PORT`, `TIDB_USER`, `TIDB_DATABASE`, and
   `TIDB_PASSWORD` in your environment or local `.env` file. Do not commit the
   `.env` file or put credentials in source code.

3. Start the website:

   ```powershell
   python app.py
   ```

4. Open `http://127.0.0.1:5000`.

## Deploy to Vercel

Import this repository into Vercel. Vercel detects the Flask application
exported as `app` from the root `app.py`. No `vercel.json` or custom build
command is required. Add `TIDB_HOST`, `TIDB_PORT`, `TIDB_USER`, `TIDB_DATABASE`,
and `TIDB_PASSWORD` under the project's Environment Variables for Production,
then deploy or redeploy. The app verifies TiDB's TLS certificate when it
connects.

The website reads game data from TiDB. To refresh the database, run the sync
locally instead of exposing a public sync action. Add `api-key=...` to the local
`.env` file or set `CFBD_API_KEY`, then run:

```powershell
python -c "from sync_data import sync_seasons; print(sync_seasons(list(range(2021, 2026))))"
```

Change the season range as needed. The first sync requests up to 16 endpoints
per selected season. Repeated syncs update matching game and play IDs.
Team logos are matched from ESPN's public college-football team feed and served
from ESPN's logo CDN; the app caches the team index for the lifetime of the
server process.

## Data notes

- Game analytics lets you choose a season, matchup, and Penn State offense or
  defense. It compares play types, success, yards, PPA, explosive passes, and
  scoring plays, then summarizes the strongest observed matchup tendency.
- Dashboard sections are organized into clickable tabs for the overview, play
  analysis, game situations, play-by-play, Penn State game-to-game comparison,
  and team comparison.
- The header theme switch toggles light/dark mode and remembers the selection
  in the browser; first visits follow the device color preference.
- Game-to-game comparison shows Penn State offensive or defensive play metrics
  for two games in the selected season, using the same quarter filter for both.
- Team comparison is restricted to Penn State and its opponents in the selected
  season. Its hypothetical score estimate averages teams' points scored and
  allowed in the stored Penn State matchups; opponents may have only one
  observation. It is not a full-season rating or a calibrated prediction.
- Offensive recommendations favor play types with higher average PPA, then
  success rate and yards when PPA is unavailable or tied. Defensive notes
  highlight the opponent's least and most productive play types against Penn
  State. These are descriptive recommendations from the selected game's
  CollegeFootballData plays, not forecasts or guarantees.
- `penn_state_games` stores completed Penn State games, opponents, dates,
  locations, final scores, and results.
- `penn_state_game_plays` stores play-by-play for Penn State offense and
  opposing offense, including quarter, score state, down, yards, play type,
  success, PPA, and scoring flag.
- The existing `penn_state_plays` table is left in place; the website uses the
  game and full play-by-play tables.

The CFBD play feed supplies yards gained, not air yards; the 15-yard pass-gain
measure is only a long-gain proxy. “Success” is at least 50% of yards-to-go on
first down, 70% on second, and the line to gain on third/fourth down. Score
state means the score before the snap. These are descriptive comparisons, not
proof that the score caused a coaching decision. API access and rate limits
depend on CollegeFootballData and your account.

## Security

Never commit `.env`, paste its contents into chat, or put keys in source code.
Use TiDB's TLS certificate validation.
