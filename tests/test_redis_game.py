import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from redis import Redis

from memory_game.redis_game import RedisGame

TEST_URL = os.getenv("MEMORY_GAME_REDIS_TEST_URL")
TAB = "tab"
PAGE = "page"


@unittest.skipUnless(TEST_URL, "設定 MEMORY_GAME_REDIS_TEST_URL 後執行真實 Redis 測試")
class RedisGameTests(unittest.TestCase):
    def setUp(self):
        self.client = Redis.from_url(TEST_URL, decode_responses=True, socket_timeout=3)
        self.prefix = f"memory-card-test:{uuid4().hex}"
        self.game = RedisGame(self.client, prefix=self.prefix)
        self.addCleanup(self.client.close)
        self.addCleanup(self.clear_case)

    def clear_case(self):
        keys = list(self.client.scan_iter(match=f"{self.prefix}:*"))
        if keys:
            self.client.delete(*keys)

    def start_answering(self, tab=TAB):
        run = self.game.apply(tab, PAGE, {"type": "start"}, now=100)
        return self.game.apply(tab, PAGE, {"type": "begin", "roundId": run.round_id}, now=101)

    def stream_events(self, run, level):
        key = f"{self.prefix}:run:{run.id}:replay:{level}"
        return [json.loads(fields["step"]) for _, fields in self.client.xrange(key)]

    def submit_score(self, run, tab, player_id, elapsed_ms, *, passed=True, order=None):
        if order is None:
            order = [card.label for card in run.cards]
            if not passed:
                order.reverse()
        return self.game.apply(tab, PAGE, {
            "type": "submit", "roundId": run.round_id, "id": 1, "order": order,
            "moves": [{"seq": index, "order": order[:index]} for index in range(1, len(order) + 1)],
        }, now=run.started_at + elapsed_ms / 1_000, player_id=player_id)

    def test_saved_result_is_read_back_and_concurrent_submits_count_once(self):
        run = self.start_answering()
        answer = [card.label for card in run.cards]
        moves = [{"seq": index, "order": answer[:index]} for index in range(1, 6)]
        request = {"type": "submit", "roundId": run.round_id, "id": 9, "order": answer, "moves": moves}
        barrier = Barrier(2, timeout=3)

        def submit():
            barrier.wait()
            return self.game.apply(TAB, PAGE, request, now=106, player_id="player")

        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = [pool.submit(submit) for _ in range(2)]
            self.assertEqual(a.result(timeout=6).results, b.result(timeout=6).results)

        reopened = RedisGame(self.client, prefix=self.prefix)
        saved = reopened.apply(TAB, PAGE, {"type": "report", "roundId": run.round_id}, now=110)
        self.assertEqual((saved.phase, len(saved.results), saved.results[0].passed, saved.results[0].elapsed_ms),
                         ("result", 1, True, 5_580))
        self.assertEqual([step["action"] for step in self.stream_events(saved, 1)].count("submit"), 1)
        self.assertEqual(reopened.round_move_counts(saved), [5])
        self.assertEqual(reopened.top_scores(1), [("player", 5_580)])
        self.assertEqual(reopened.player_analysis("player")["groups"], [
            {"count": 5, "attempts": 1, "firstMisses": [0, 0, 0, 0, 0]},
        ])
        self.assertEqual(len(reopened.ranking_changes(1, "0-0")), 1)

    def test_ranking_cursor_catches_up_only_on_new_bests(self):
        self.submit_score(self.start_answering("first"), "first", "player", 10_200)
        scores, cursor = self.game.leaderboard_snapshot(1)
        self.assertEqual(scores, [("player", 10_200)])
        self.submit_score(self.start_answering("slow"), "slow", "player", 11_000)
        self.submit_score(self.start_answering("equal"), "equal", "player", 10_200)
        self.submit_score(self.start_answering("failed"), "failed", "player", 7_000, passed=False)
        self.assertEqual(self.game.ranking_changes(1, cursor), [])
        self.submit_score(self.start_answering("fast"), "fast", "player", 8_800)
        self.submit_score(self.start_answering("faster"), "faster", "player", 7_600)
        events = self.game.ranking_changes(1, cursor)
        self.assertEqual([int(event["elapsed_ms"]) for _, event in events], [8_800, 7_600])
        self.assertEqual(self.game.leaderboard_snapshot(1), ([("player", 7_600)], events[-1][0]))
        self.assertEqual(self.game.ranking_changes(1, events[-1][0]), [])
        self.assertEqual(self.game.ranking_changes(2, "0-0"), [])
        self.assertEqual(list(self.game.leaderboard_levels()), [1, 2])
        self.client.xadd(f"{self.prefix}:rank:99:events", {"elapsed_ms": "7600"})
        self.assertEqual(list(self.game.leaderboard_levels()), [1, 2])

    def test_personal_scores_include_rank_beyond_public_top_ten(self):
        for level in (1, 2):
            self.client.zadd(self.game._leaderboard_key(level), {
                f"player-{n}": n * 100 for n in range(1, 24)
            })
        self.assertEqual(self.game.personal_scores("player-23", range(1, 4)), [
            {"level": 1, "count": 5, "rank": 23, "elapsedMs": 2_300},
            {"level": 2, "count": 6, "rank": 23, "elapsedMs": 2_300},
        ])
        self.assertNotIn("player-23", dict(self.game.top_scores(1)))

    def test_nickname_updates_without_changing_score_events(self):
        self.submit_score(self.start_answering(), TAB, "player", 6_000)
        scores, cursor = self.game.leaderboard_snapshot(1)
        self.assertEqual(self.game.leaderboard_updates(1, cursor), ([], 0))

        self.game.save_nickname("player", "新暱稱")
        self.assertEqual(self.game.leaderboard_updates(1, cursor), ([], 1))
        self.assertEqual(self.game.nicknames(["player"]), {"player": "新暱稱"})
        self.game.save_nickname("player", " 新暱稱 ")
        self.assertEqual(self.game.nickname_revision(), 1)

        self.game.save_nickname("player", "")
        self.assertEqual(self.game.leaderboard_updates(1, cursor), ([], 2))
        self.assertEqual(self.game.nicknames(["player"]), {})
        self.assertEqual(self.game.leaderboard_snapshot(1), (scores, cursor))

    def test_old_cursor_is_detected_after_ranking_events_are_trimmed(self):
        self.submit_score(self.start_answering("first"), "first", "player", 10_000)
        _, previous = self.game.leaderboard_snapshot(1)
        self.submit_score(self.start_answering("next"), "next", "player", 9_000)
        _, latest = self.game.leaderboard_snapshot(1)
        self.assertFalse(self.game.ranking_cursor_expired(1, previous))
        self.client.xtrim(self.game._ranking_events_key(1), maxlen=1, approximate=False)
        self.assertTrue(self.game.ranking_cursor_expired(1, previous))
        self.assertFalse(self.game.ranking_cursor_expired(1, latest))

    def test_player_analysis_separates_card_counts_and_ignores_interrupted_round(self):
        first = self.submit_score(self.start_answering(), TAB, "player", 6_000)
        second = self.game.apply(TAB, PAGE, {"type": "next", "roundId": first.round_id}, now=110)
        second = self.game.apply(TAB, PAGE, {"type": "begin", "roundId": second.round_id}, now=111)
        answer = [card.label for card in second.cards]
        shifted = [answer[0], *answer[2:], answer[1]]
        self.submit_score(second, TAB, "player", 4_000, order=shifted)
        self.submit_score(second, TAB, "player", 4_000, order=shifted)
        self.submit_score(self.start_answering("wrong"), "wrong", "player", 5_000, passed=False)
        self.start_answering("interrupted")
        self.game.apply("interrupted", "new-page", {"type": "attach"}, now=110, player_id="player")
        self.assertEqual(self.game.player_analysis("player"), {
            "latestCount": 5,
            "groups": [
                {"count": 5, "attempts": 2, "firstMisses": [1, 0, 0, 0, 0]},
                {"count": 6, "attempts": 1, "firstMisses": [0, 1, 0, 0, 0, 0]},
            ],
        })
        self.assertEqual(self.game.player_analysis("other"), {"latestCount": None, "groups": []})

    def test_first_mismatch_totals_are_saved_under_the_player_analysis_key(self):
        self.submit_score(self.start_answering(), TAB, "player", 5_000, passed=False)
        self.assertEqual(self.game.player_analysis("player")["groups"], [
            {"count": 5, "attempts": 1, "firstMisses": [1, 0, 0, 0, 0]},
        ])
        key = f"{self.prefix}:first-error:player"
        self.assertEqual(self.client.hgetall(key), {"latest": "5", "attempts:5": "1", "first:5:1": "1"})

    def test_leaderboard_keeps_the_fastest_pass_for_each_player_and_level(self):
        first = self.start_answering("first-tab")
        passed = self.submit_score(first, "first-tab", "player-a", 8_200)
        self.submit_score(self.start_answering("second-tab"), "second-tab", "player-b", 8_000)
        self.assertEqual(self.game.top_scores(1), [("player-b", 8_000), ("player-a", 8_200)])

        second = self.game.apply("first-tab", PAGE, {"type": "next", "roundId": passed.round_id}, now=111)
        second = self.game.apply("first-tab", PAGE, {"type": "begin", "roundId": second.round_id}, now=112)
        self.submit_score(second, "first-tab", "player-a", 7_000, passed=False)
        self.assertEqual(self.game.top_scores(2), [])
        self.assertEqual(self.game.top_scores(1), [("player-b", 8_000), ("player-a", 8_200)])

        retry = self.start_answering("retry-tab")
        faster = self.submit_score(retry, "retry-tab", "player-a", 7_600)
        second = self.game.apply("retry-tab", PAGE, {"type": "next", "roundId": faster.round_id}, now=111)
        second = self.game.apply("retry-tab", PAGE, {"type": "begin", "roundId": second.round_id}, now=112)
        self.submit_score(second, "retry-tab", "player-a", 10_000)
        self.submit_score(self.start_answering("slower-tab"), "slower-tab", "player-a", 9_100)
        self.assertEqual(self.game.top_scores(1), [("player-a", 7_600), ("player-b", 8_000)])
        self.assertEqual(self.game.top_scores(2), [("player-a", 10_000)])

    def test_leaderboard_returns_only_the_ten_fastest_players(self):
        for seconds in range(11, 0, -1):
            player_id = f"player-{seconds}"
            self.submit_score(self.start_answering(player_id), player_id, player_id, seconds * 1_000)

        self.assertEqual(self.game.top_scores(1), [(f"player-{n}", n * 1_000) for n in range(1, 11)])

    def test_refresh_keeps_passed_result_but_ends_active_next_round(self):
        run = self.start_answering()
        answer = [card.label for card in run.cards]
        self.game.apply(TAB, PAGE, {
            "type": "submit", "roundId": run.round_id, "id": 1, "order": answer,
            "moves": [{"seq": index, "order": answer[:index]} for index in range(1, 6)],
        }, now=104)

        passed = self.game.apply(TAB, "refreshed", {"type": "attach"}, now=110)
        self.assertEqual((passed.phase, passed.level, passed.results[0].elapsed_ms), ("result", 1, 3_580))
        next_round = self.game.apply(TAB, "refreshed", {"type": "next", "roundId": passed.round_id}, now=111)
        self.game.apply(TAB, "refreshed", {"type": "begin", "roundId": next_round.round_id}, now=112)
        self.game.apply(TAB, "refreshed", {
            "type": "moves", "roundId": next_round.round_id,
            "moves": [{"seq": 1, "order": [next_round.options[0]]}],
        }, now=112.5)
        resumed = self.game.apply(TAB, "refreshed", {"type": "attach"}, now=113)
        self.assertEqual(resumed.phase, "answering")
        interrupted = self.game.apply(TAB, "refreshed-again", {"type": "attach"}, now=114)
        self.assertEqual((interrupted.phase, interrupted.level, len(interrupted.cards), interrupted.results),
                         ("interrupted", 2, 6, passed.results))
        self.assertEqual(self.game.round_move_counts(interrupted), [5, 1])
        self.assertEqual([step["action"] for step in self.stream_events(interrupted, 2)], ["choose", "interrupted"])
        moves = self.game.round_moves(interrupted, 2)
        self.assertEqual([(step["action"], step["card"]) for step in moves], [("choose", next_round.options[0])])

    def test_report_counts_remove_and_reorder_once_after_overlapping_move_batches(self):
        run = self.start_answering()
        a, b, c, d, e = [card.label for card in run.cards]
        orders = [[a], [a, b], [a, b, c], [a, c], [d, a, c], [a, c, d], [a, c, d, b], [a, c, d, b, e]]
        moves = [{"seq": index, "order": order} for index, order in enumerate(orders, start=1)]
        updated = self.game.apply(TAB, PAGE, {"type": "moves", "roundId": run.round_id, "moves": moves[:5]}, now=103)
        self.assertEqual((updated.draft, updated.recorded_moves), ((d, a, c), 5))

        saved = self.game.apply(TAB, PAGE, {
            "type": "submit", "roundId": run.round_id, "id": 2, "order": orders[-1], "moves": moves[3:],
        }, now=109)
        events = self.stream_events(saved, 1)
        self.assertEqual([step["order"] for step in events[:-1]], orders)
        self.assertEqual([step["action"] for step in events[3:7]], ["remove", "choose", "reorder", "choose"])
        self.assertEqual((events[-1]["action"], saved.results[0].passed), ("submit", False))
        self.assertEqual(self.game.round_move_counts(saved), [8])
        self.assertEqual(self.game.round_moves(saved, 1), events[:-1])
        with self.assertRaises(ValueError):
            self.game.round_moves(saved, 2)
