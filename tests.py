import tempfile
import unittest
from pathlib import Path

import fetch_steam_data
import match_demo_with_game


class TestConverters(unittest.TestCase):
    def test_to_integer(self):
        self.assertEqual(match_demo_with_game.to_integer('1,234'), 1234)
        self.assertEqual(match_demo_with_game.to_integer('620'), 620)

    def test_to_percentage(self):
        self.assertAlmostEqual(match_demo_with_game.to_percentage('98.72%'), 0.9872)


class TestInferGameName(unittest.TestCase):
    def test_parenthetical_holds_game_name(self):
        self.assertEqual(
            match_demo_with_game.infer_game_name(
                'Get To The Orange Door Demo (Get To The Orange Door)'
            ),
            'Get To The Orange Door',
        )

    def test_parenthetical_with_keyword_only(self):
        self.assertEqual(
            match_demo_with_game.infer_game_name('Prologue (Demo)'), 'Prologue'
        )

    def test_unambiguous_keyword_suffix(self):
        self.assertEqual(
            match_demo_with_game.infer_game_name('Factorio Demo'), 'Factorio'
        )

    def test_ambiguous_keyword_suffix(self):
        self.assertEqual(
            match_demo_with_game.infer_game_name('Cool Game Free Beta'), 'Cool Game'
        )

    def test_plain_name_is_kept(self):
        self.assertEqual(
            match_demo_with_game.infer_game_name('Zombie Driver'), 'Zombie Driver'
        )

    def test_bare_demo_keyword(self):
        self.assertEqual(match_demo_with_game.infer_game_name('Demo'), 'Demo')


class TestFindClosestName(unittest.TestCase):
    def test_close_match(self):
        self.assertEqual(
            match_demo_with_game.find_closest_name(
                'Zombie Drive', ['Factorio', 'Zombie Driver'], 0.9
            ),
            'Zombie Driver',
        )

    def test_no_match_below_cutoff(self):
        self.assertIsNone(
            match_demo_with_game.find_closest_name('Unknown Thing', ['Factorio'], 0.9)
        )


class TestMatchAppid(unittest.TestCase):
    def setUp(self):
        self.game_data = {
            '427520': {'appid': 427520, 'name': 'Factorio', 'wilson_score': 0.98},
            '31419': {'appid': 31419, 'name': 'Zombie Driver', 'wilson_score': 0.9},
        }
        self.demo_data = {
            '452280': {
                'appid': 452280,
                'name': 'Factorio Demo',
                'game_name': 'Factorio',
            },
            '888888': {
                'appid': 888888,
                'name': 'Factorio Demo',
                'game_name': 'Factorio',
            },
            '999999': {
                'appid': 999999,
                'name': 'Zombie Drive',
                'game_name': 'Zombie Drive',
            },
            '777777': {
                'appid': 777777,
                'name': 'Unknown Thing Demo',
                'game_name': 'Unknown Thing',
            },
        }

    def test_exact_and_fuzzy_matching(self):
        matches, unused = match_demo_with_game.match_appid(
            self.game_data, self.demo_data
        )
        self.assertEqual(set(matches), {'427520', '31419'})
        self.assertEqual(sorted(matches['427520']['demo_appids']), [452280, 888888])
        self.assertEqual(matches['427520']['demo_appid'], 452280)
        self.assertEqual(matches['31419']['demo_appids'], [999999])
        self.assertEqual(list(unused), ['777777'])

    def test_fuzzy_matching_disabled(self):
        matches, unused = match_demo_with_game.match_appid(
            self.game_data, self.demo_data, fuzzy_cutoff=None
        )
        self.assertEqual(set(matches), {'427520'})
        self.assertEqual(len(unused), 2)


class TestFetchHelpers(unittest.TestCase):
    def test_parse_search_page(self):
        page_html = (
            '<p>2 results match your search</p>'
            '<a data-ds-appid="452280" href="https://store.steampowered.com/app/452280">'
            '<span class="title">Factorio Demo</span></a>'
            '<a data-ds-appid="410" href="https://store.steampowered.com/app/410">'
            '<span class="title">Portal &amp; Demo</span></a>'
        )
        total_count, demos = fetch_steam_data.parse_search_page(page_html)
        self.assertEqual(total_count, 2)
        self.assertEqual(demos, [(452280, 'Factorio Demo'), (410, 'Portal & Demo')])

    def test_parse_search_page_without_total(self):
        total_count, demos = fetch_steam_data.parse_search_page('<div>no results</div>')
        self.assertIsNone(total_count)
        self.assertEqual(demos, [])

    def test_parse_review_histogram(self):
        payload = {
            'success': 1,
            'results': {
                'rollups': [
                    {'recommendations_up': 10, 'recommendations_down': 2},
                    {'recommendations_up': 5, 'recommendations_down': 1},
                ]
            },
        }
        self.assertEqual(fetch_steam_data.parse_review_histogram(payload), (15, 3))

    def test_parse_review_histogram_failure(self):
        self.assertEqual(
            fetch_steam_data.parse_review_histogram({'success': 0}), (0, 0)
        )

    def test_wilson_score_lower_bound(self):
        self.assertEqual(fetch_steam_data.wilson_score_lower_bound(0, 0), 0.0)
        score = fetch_steam_data.wilson_score_lower_bound(95, 5)
        self.assertGreater(score, fetch_steam_data.wilson_score_lower_bound(50, 50))
        self.assertLessEqual(score, 1.0)
        self.assertGreaterEqual(score, 0.0)


class TestMainEndToEnd(unittest.TestCase):
    def test_main_writes_outputs_to_given_paths(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            game_file = tmp / 'games.txt'
            demo_file = tmp / 'demos.txt'
            output_file = tmp / 'ranking.txt'
            error_file = tmp / 'unmatched.txt'
            game_file.write_text(
                '1.\t427520\tFactorio\t24,069\t315\t98.54%\t98.71%\n', encoding='utf8'
            )
            demo_file.write_text(
                '452280\tDemo\tFactorio Demo\t\n999999\tDemo\tMystery Demo\t\n',
                encoding='utf8',
            )

            result = match_demo_with_game.main(
                game_filename=str(game_file),
                demo_filename=str(demo_file),
                output_filename=str(output_file),
                error_filename=str(error_file),
            )

            self.assertTrue(result)
            ranking = output_file.read_text(encoding='utf8')
            self.assertIn(
                '[Factorio](https://store.steampowered.com/app/427520)', ranking
            )
            self.assertIn('[demo](https://store.steampowered.com/app/452280)', ranking)
            self.assertIn('steam://install/452280', ranking)
            self.assertIn('0001.', ranking)
            unmatched = error_file.read_text(encoding='utf8')
            self.assertIn('Mystery', unmatched)
            self.assertIn('steam://install/999999', unmatched)


if __name__ == '__main__':
    unittest.main()
