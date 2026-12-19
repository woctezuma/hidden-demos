# Hidden Demos

[![Build status][Build image]][Build]
[![Code coverage][Codecov image]][Codecov]

  [Build]: <https://github.com/woctezuma/hidden-demos/actions>
  [Build image]: <https://github.com/woctezuma/hidden-demos/workflows/Python package/badge.svg?branch=master>

  [Codecov]: https://codecov.io/gh/woctezuma/hidden-demos
  [Codecov image]: https://codecov.io/gh/woctezuma/hidden-demos/branch/master/graph/badge.svg

This repository contains code to compute a ranking of Steam games which offer a demo.

## Game scoring ##

The ranking is based on the lower bound of the Wilson score interval (with z = 1.96), computed from the number of positive and negative reviews of each game.

## Data source ##

The data is fetched from public Steam endpoints, without any API key or login, by `fetch_steam_data.py`:
- the list of demos comes from the Steam store search (`category1=10`),
- each demo is linked to its full game via the `fullgame` field of `appdetails`,
- the review counts come from `appreviewhistogram/<appid>`.

The data files are refreshed automatically every week by the [Update data](https://github.com/woctezuma/hidden-demos/actions/workflows/update-data.yml) GitHub Action, which opens a pull request with the regenerated files (or manually with `python fetch_steam_data.py`). As a safety net, the refresh aborts instead of overwriting the data files when their line counts drop sharply (override with `--no-validate`).

As a fallback, the input files can still be copied manually from [SteamDB](https://steamdb.info/stats/gameratings/).

## Requirements ##

This code is written in Python 3 (3.11 and 3.15 are tested in CI).

The runtime code relies on the Python standard library only. Development dependencies (pytest, pytest-cov, ruff) are pinned in `requirements-dev.txt`.

## Usage ##

```sh
python fetch_steam_data.py        # download fresh data and regenerate the ranking
python match_demo_with_game.py    # regenerate the ranking from existing data files
pytest tests.py                   # run the tests
ruff check . && ruff format --check .   # lint
```

Both scripts accept `--help` to list the available options (input/output file paths, debug limits, number of parallel requests).

## Results ##

- `wilson_ranking.txt` ranks the rated games which offer a demo, best first, with a link to the game, a link to its demo, and the `steam://install/` command.
- `unmatched_demos.txt` lists the demos which could not be matched with a rated game, usually because the game is not released yet (and thus not rated), or because the demo name does not explicitly contain the game name.

## References ##
* [a NeoGAF post](http://www.neogaf.com/forum/showpost.php?p=243096033&postcount=1579).
