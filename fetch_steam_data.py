# Objective: download the list of Steam demos and the review counts of the matching
# games from public Steam store endpoints (no API key and no login required), then
# regenerate the input files used by match_demo_with_game.py.
import argparse
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import match_demo_with_game

DEMO_SEARCH_URL = 'https://store.steampowered.com/search/'
APP_DETAILS_URL = 'https://store.steampowered.com/api/appdetails'
REVIEW_HISTOGRAM_URL = (
    'https://store.steampowered.com/appreviewhistogram/{appid}?l=english'
)

USER_AGENT = 'Mozilla/5.0'
DEMO_CATEGORY_ID = 10
SEARCH_PAGE_SIZE = 25
REQUEST_DELAY_SECONDS = 1.0
MAX_BACKOFF_SECONDS = 60

SEARCH_RESULT_PATTERN = re.compile(
    r'data-ds-appid="(?P<appid>\d+)".*?<span class="title">(?P<title>.*?)</span>',
    re.DOTALL,
)
TOTAL_COUNT_PATTERN = re.compile(r'(?P<total>[\d,]+)\s+results match your search')


def _fetch(
    url: str, params: dict | None, retries: int, parse: Callable[[bytes], Any]
) -> Any:
    if params:
        url = f'{url}?{urllib.parse.urlencode(params)}'
    last_error = None
    for attempt in range(retries):
        try:
            request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
            with urllib.request.urlopen(request, timeout=30) as response:
                return parse(response.read())
        except urllib.error.HTTPError as error:
            if 400 <= error.code < 500 and error.code != 429:
                raise RuntimeError(
                    f'Failed to fetch {url}: HTTP {error.code}'
                ) from error
            last_error = error
        except (urllib.error.URLError, TimeoutError, ValueError) as error:
            last_error = error
        if attempt < retries - 1:
            time.sleep(min(2**attempt, MAX_BACKOFF_SECONDS))
    raise RuntimeError(f'Failed to fetch {url}: {last_error}')


def fetch_bytes(url: str, params: dict | None = None, retries: int = 8) -> bytes:
    return _fetch(url, params, retries, lambda content: content)


def fetch_json(url: str, params: dict | None = None, retries: int = 8) -> dict:
    return _fetch(
        url, params, retries, lambda content: json.loads(content.decode('utf8'))
    )


def safe_fetch(func, appid: int, default):
    try:
        return func(appid)
    except RuntimeError:
        return default


def parse_search_page(page_html: str) -> tuple[int | None, list[tuple[int, str]]]:
    total_match = TOTAL_COUNT_PATTERN.search(page_html)
    total_count = (
        int(total_match.group('total').replace(',', '')) if total_match else None
    )
    demos = [
        (int(match.group('appid')), html.unescape(match.group('title')).strip())
        for match in SEARCH_RESULT_PATTERN.finditer(page_html)
    ]
    return total_count, demos


def fetch_all_demos(max_pages: int | None = None) -> list[tuple[int, str]]:
    demos = {}
    start = 0
    total_count = None
    page = 0
    while total_count is None or start < total_count:
        if max_pages is not None and page >= max_pages:
            break
        page_html = fetch_bytes(
            DEMO_SEARCH_URL,
            params={
                'category1': DEMO_CATEGORY_ID,
                'cc': 'us',
                'l': 'english',
                'start': start,
                'count': SEARCH_PAGE_SIZE,
            },
        ).decode('utf8')
        page_total_count, page_demos = parse_search_page(page_html)
        if total_count is None:
            total_count = page_total_count
            print('#demos =', total_count)
        if not page_demos:
            break
        for appid, name in page_demos:
            demos[appid] = name
        start += SEARCH_PAGE_SIZE
        page += 1
        time.sleep(REQUEST_DELAY_SECONDS)
    print('#demos fetched =', len(demos))
    return sorted(demos.items())


def fetch_fullgame(appid: int) -> tuple[int, str] | None:
    payload = fetch_json(
        APP_DETAILS_URL, params={'appids': appid, 'cc': 'us', 'l': 'english'}
    )
    entry = payload.get(str(appid), {})
    if not entry.get('success'):
        return None
    fullgame = entry.get('data', {}).get('fullgame')
    if not fullgame:
        return None
    fullgame_appid = fullgame.get('appid')
    fullgame_name = fullgame.get('name')
    if fullgame_appid is None or fullgame_name is None:
        return None
    return int(fullgame_appid), fullgame_name


def fetch_all_fullgames(
    demo_appids: list[int], max_workers: int = 8, max_demos: int | None = None
) -> dict[int, tuple[int, str] | None]:
    if max_demos is not None:
        demo_appids = demo_appids[:max_demos]
    fullgames = {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        for index, (demo_appid, fullgame) in enumerate(
            zip(
                demo_appids,
                executor.map(
                    lambda appid: safe_fetch(fetch_fullgame, appid, None), demo_appids
                ),
                strict=True,
            )
        ):
            fullgames[demo_appid] = fullgame
            if (index + 1) % 2000 == 0:
                print(f'#fullgame links fetched = {index + 1}/{len(demo_appids)}')
    print('#fullgame links fetched =', len(fullgames))
    return fullgames


def wilson_score_lower_bound(
    num_positive: int, num_negative: int, z: float = 1.96
) -> float:
    n = num_positive + num_negative
    if n == 0:
        return 0.0
    p = num_positive / n
    z2 = z * z
    denominator = 1 + z2 / n
    centre = p + z2 / (2 * n)
    margin = z * ((p * (1 - p) / n + z2 / (4 * n * n)) ** 0.5)
    return (centre - margin) / denominator


def parse_review_histogram(payload: dict) -> tuple[int, int]:
    if not payload.get('success'):
        return 0, 0
    rollups = payload.get('results', {}).get('rollups', [])
    positive = sum(rollup.get('recommendations_up', 0) for rollup in rollups)
    negative = sum(rollup.get('recommendations_down', 0) for rollup in rollups)
    return positive, negative


def fetch_review_counts(appid: int) -> tuple[int, int]:
    payload = fetch_json(REVIEW_HISTOGRAM_URL.format(appid=appid))
    return parse_review_histogram(payload)


def fetch_all_review_counts(
    appids: list[int], max_workers: int = 8, max_games: int | None = None
) -> dict[int, tuple[int, int]]:
    if max_games is not None:
        appids = appids[:max_games]
    counts = {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        for index, (appid, counts_for_appid) in enumerate(
            zip(
                appids,
                executor.map(
                    lambda appid: safe_fetch(fetch_review_counts, appid, (0, 0)), appids
                ),
                strict=True,
            )
        ):
            counts[appid] = counts_for_appid
            if (index + 1) % 2000 == 0:
                print(f'#review counts fetched = {index + 1}/{len(appids)}')
    print('#review counts fetched =', len(counts))
    return counts


def collect_candidate_games(
    demos: list[tuple[int, str]], fullgames: dict[int, tuple[int, str] | None]
) -> dict[int, str]:
    candidate_games = {}
    for demo_appid, demo_name in demos:
        fullgame = fullgames.get(demo_appid)
        if fullgame is not None:
            candidate_games[fullgame[0]] = fullgame[1]
        else:
            candidate_games[demo_appid] = match_demo_with_game.infer_game_name(
                demo_name
            )
    return candidate_games


def write_demo_file(demos: list[tuple[int, str]], output_filename: str) -> None:
    with Path(output_filename).open('w', encoding='utf8') as outfile:
        for appid, name in demos:
            print(f'{appid}\tDemo\t{name}\t', file=outfile)
    print('#demos written =', len(demos))


def write_game_file(games: list[dict], output_filename: str) -> None:
    sorted_games = sorted(games, key=lambda game: game['wilson_score'], reverse=True)
    with Path(output_filename).open('w', encoding='utf8') as outfile:
        for rank, game in enumerate(sorted_games, start=1):
            wilson_percentage = f"{game['wilson_score'] * 100:.2f}%"
            steam_percentage = f"{game['steam_score'] * 100:.2f}%"
            print(
                f'{rank}.\t{game["appid"]}\t{game["name"]}\t'
                f'{game["num_positive_reviews"]}\t{game["num_negative_reviews"]}\t'
                f'{wilson_percentage}\t{steam_percentage}',
                file=outfile,
            )
    print('#games written =', len(sorted_games))


def check_data_drop(filename: str, new_count: int, min_ratio: float = 0.5) -> None:
    path = Path(filename)
    if not path.exists():
        return
    with path.open(encoding='utf8') as infile:
        old_count = sum(1 for _ in infile)
    if old_count == 0:
        return
    if new_count == 0 or new_count < old_count * min_ratio:
        raise RuntimeError(
            f'Refusing to overwrite {filename}: {old_count} lines would become '
            f'{new_count} lines (minimum ratio: {min_ratio}). '
            'Check the Steam endpoints, or rerun with --no-validate.'
        )


def main(
    demo_filename: str = 'demo_on_steam.txt',
    game_filename: str = 'top_rated_games_on_steam.txt',
    output_filename: str = 'wilson_ranking.txt',
    error_filename: str = 'unmatched_demos.txt',
    max_pages: int | None = None,
    max_demos: int | None = None,
    max_games: int | None = None,
    workers: int = 8,
    verbose: bool = False,
    validate: bool = True,
    min_ratio: float = 0.5,
) -> bool:
    demos = fetch_all_demos(max_pages=max_pages)

    fullgames = fetch_all_fullgames(
        [appid for appid, _ in demos], max_workers=workers, max_demos=max_demos
    )
    candidate_games = collect_candidate_games(demos, fullgames)
    print('#candidate games =', len(candidate_games))

    counts = fetch_all_review_counts(
        sorted(candidate_games), max_workers=workers, max_games=max_games
    )

    games = []
    for appid, (positive, negative) in counts.items():
        if positive + negative == 0:
            continue
        games.append(
            {
                'appid': appid,
                'name': candidate_games[appid],
                'num_positive_reviews': positive,
                'num_negative_reviews': negative,
                'wilson_score': wilson_score_lower_bound(positive, negative),
                'steam_score': positive / (positive + negative),
            }
        )

    if validate and max_pages is None and max_demos is None and max_games is None:
        check_data_drop(demo_filename, len(demos), min_ratio)
        check_data_drop(game_filename, len(games), min_ratio)

    write_demo_file(demos, demo_filename)
    write_game_file(games, game_filename)

    return match_demo_with_game.main(
        game_filename=game_filename,
        demo_filename=demo_filename,
        output_filename=output_filename,
        error_filename=error_filename,
        verbose=verbose,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description='Fetch demos and review counts from public Steam endpoints, '
        'then regenerate the ranking.'
    )
    parser.add_argument(
        '--demos',
        default='demo_on_steam.txt',
        help='output file with the list of demos',
    )
    parser.add_argument(
        '--games',
        default='top_rated_games_on_steam.txt',
        help='output file with the rated games that have a demo',
    )
    parser.add_argument(
        '--output',
        default='wilson_ranking.txt',
        help='output file with the ranked matches',
    )
    parser.add_argument(
        '--unmatched',
        default='unmatched_demos.txt',
        help='output file with unmatched demos',
    )
    parser.add_argument(
        '--max-pages',
        type=int,
        default=None,
        help='debug: only fetch the first N pages of demo search results',
    )
    parser.add_argument(
        '--max-demos',
        type=int,
        default=None,
        help='debug: only resolve the full-game link of the first N demos',
    )
    parser.add_argument(
        '--max-games',
        type=int,
        default=None,
        help='debug: only fetch review counts for the first N candidate games',
    )
    parser.add_argument(
        '--workers', type=int, default=8, help='number of parallel requests'
    )
    parser.add_argument(
        '--no-validate',
        dest='validate',
        action='store_false',
        help='overwrite the data files even if their line counts drop sharply '
        '(validation is already skipped when a debug limit is set)',
    )
    parser.add_argument(
        '--min-ratio',
        type=float,
        default=0.5,
        help='minimum allowed ratio between new and existing line counts',
    )
    parser.add_argument('--verbose', action='store_true', help='print more details')
    return parser.parse_args()


if __name__ == '__main__':
    args = parse_args()
    main(
        demo_filename=args.demos,
        game_filename=args.games,
        output_filename=args.output,
        error_filename=args.unmatched,
        max_pages=args.max_pages,
        max_demos=args.max_demos,
        max_games=args.max_games,
        workers=args.workers,
        verbose=args.verbose,
        validate=args.validate,
        min_ratio=args.min_ratio,
    )
