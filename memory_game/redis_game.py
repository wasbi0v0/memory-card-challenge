import json
from dataclasses import asdict, dataclass, replace
from random import sample
from uuid import uuid4

from redis import Redis
from redis.exceptions import WatchError

from .deck import Card, draw_deck
from .game import FIRST_LEVEL_SIZE, Challenge

FLIP_SECONDS = 0.42
DEFAULT_PREFIX = "memory-card"
RANKING_EVENT_LIMIT = 512
UPDATE_RANKING = """
local changed = redis.call('ZADD', KEYS[1], 'LT', 'CH', ARGV[2], ARGV[1])
if changed == 1 then
    redis.call('XADD', KEYS[2], 'MAXLEN', '~', ARGV[3], '*',
               'player', ARGV[1], 'elapsed_ms', ARGV[2])
end
return changed
"""
UPDATE_NICKNAME = """
local previous = redis.call('HGET', KEYS[1], ARGV[1]) or ''
if previous == ARGV[2] then return end
if ARGV[2] == '' then
    redis.call('HDEL', KEYS[1], ARGV[1])
else
    redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
end
redis.call('INCR', KEYS[2])
"""


@dataclass(frozen=True, slots=True)
class SavedResult:
    cards: tuple[Card, ...]
    order: tuple[str, ...]
    elapsed_ms: int
    passed: bool
    submission_id: str


@dataclass(frozen=True, slots=True)
class SavedRun:
    id: str
    owner: str
    phase: str
    round_id: str
    started_at: float
    cards: tuple[Card, ...]
    options: tuple[str, ...]
    results: tuple[SavedResult, ...] = ()
    draft: tuple[str, ...] = ()
    recorded_moves: int = 0

    @property
    def level(self) -> int:
        return len(self.results) + (self.phase != "result")

    def fields(self) -> dict[str, str]:
        return {field: json.dumps(value, ensure_ascii=False) for field, value in asdict(self).items()}

    @classmethod
    def restore(cls, fields: dict[str, str]) -> "SavedRun":
        state = {field: json.loads(value) for field, value in fields.items()}
        state["cards"] = tuple(Card(**card) for card in state["cards"])
        state["options"] = tuple(state["options"])
        state["draft"] = tuple(state["draft"])
        state["results"] = tuple(
            SavedResult(
                tuple(Card(**card) for card in result["cards"]),
                tuple(result["order"]), result["elapsed_ms"], result["passed"], result["submission_id"],
            )
            for result in state["results"]
        )
        return cls(**state)


class RedisGame:
    def __init__(self, client: Redis, *, prefix: str = DEFAULT_PREFIX) -> None:
        self.client = client
        self.prefix = prefix

    def _run_key(self, run_id: str) -> str:
        return f"{self.prefix}:run:{run_id}"

    def _stream_key(self, run: SavedRun, level: int) -> str:
        return f"{self._run_key(run.id)}:replay:{level}"

    def _leaderboard_key(self, level: int) -> str:
        return f"{self.prefix}:rank:{level}"

    def _ranking_events_key(self, level: int) -> str:
        return f"{self._leaderboard_key(level)}:events"

    def _analysis_key(self, player_id: str) -> str:
        return f"{self.prefix}:first-error:{player_id}"

    def _nickname_revision_key(self) -> str:
        return f"{self.prefix}:names:version"

    def nickname_revision(self) -> int:
        return int(self.client.get(self._nickname_revision_key()) or 0)

    def top_scores(self, level: int) -> list[tuple[str, int]]:
        scores = self.client.zrange(self._leaderboard_key(level), 0, 9, withscores=True)
        return [(player_id, int(elapsed_ms)) for player_id, elapsed_ms in scores]

    def leaderboard_snapshot(self, level: int) -> tuple[list[tuple[str, int]], str]:
        # Keep the rows and their event cursor at the same point in time.
        with self.client.pipeline() as snapshot:
            snapshot.zrange(self._leaderboard_key(level), 0, 9, withscores=True)
            snapshot.xrevrange(self._ranking_events_key(level), count=1)
            scores, latest = snapshot.execute()
        return [(player, int(elapsed)) for player, elapsed in scores], latest[0][0] if latest else "0-0"

    def ranking_changes(self, level: int, after: str) -> list[tuple[str, dict[str, str]]]:
        events, _ = self.leaderboard_updates(level, after)
        return events

    def leaderboard_updates(self, level: int, after: str) -> tuple[list[tuple[str, dict[str, str]]], int]:
        with self.client.pipeline(transaction=False) as updates:
            updates.xread({self._ranking_events_key(level): after}, count=64)
            updates.get(self._nickname_revision_key())
            events, revision = updates.execute()
        return (events[0][1] if events else []), int(revision or 0)

    def ranking_cursor_expired(self, level: int, after: str) -> bool:
        info = self.client.xinfo_stream(self._ranking_events_key(level))
        first = info["first-entry"]
        if not first or info["entries-added"] == info["length"]:
            return False
        return tuple(map(int, after.split("-"))) < tuple(map(int, first[0].split("-")))

    def personal_scores(self, player_id: str, levels: range) -> list[dict]:
        with self.client.pipeline(transaction=False) as batch:
            for level in levels:
                batch.zrank(self._leaderboard_key(level), player_id, withscore=True)
            results = batch.execute()
        return [
            {"level": level, "count": FIRST_LEVEL_SIZE + level - 1,
             "rank": int(result[0]) + 1, "elapsedMs": int(result[1])}
            for level, result in zip(levels, results) if result is not None and result != []
        ]

    def player_analysis(self, player_id: str | None) -> dict:
        if not player_id:
            return {"latestCount": None, "groups": []}
        values = self.client.hgetall(self._analysis_key(player_id))
        groups = []
        for field, attempts in values.items():
            if field.startswith("attempts:"):
                count = int(field.split(":")[1])
                first_misses = [
                    int(values.get(f"first:{count}:{position}", 0)) for position in range(1, count + 1)
                ]
                groups.append({"count": count, "attempts": int(attempts), "firstMisses": first_misses})
        return {"latestCount": int(values["latest"]) if groups else None,
                "groups": sorted(groups, key=lambda group: group["count"])}

    def leaderboard_levels(self) -> range:
        prefix = f"{self.prefix}:rank:"
        levels = (key.removeprefix(prefix) for key in self.client.scan_iter(match=f"{prefix}*"))
        highest = max((int(level) for level in levels if level.isdecimal()), default=0)
        return range(1, max(2, highest + 1) + 1)

    def nicknames(self, player_ids: list[str]) -> dict[str, str]:
        if not player_ids:
            return {}
        names = self.client.hmget(f"{self.prefix}:names", player_ids)
        return {player_id: name for player_id, name in zip(player_ids, names) if name}

    def save_nickname(self, player_id: str, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("請輸入暱稱。")
        name = value.strip()
        if len(name) > 16 or (name and not name.isprintable()):
            raise ValueError("暱稱最多 16 個字，請使用可顯示的字元。")
        self.client.eval(UPDATE_NICKNAME, 2, f"{self.prefix}:names", self._nickname_revision_key(),
                         player_id, name)
        return name

    @staticmethod
    def _new_round(page: str, now: float, run: SavedRun | None = None) -> SavedRun:
        cards = draw_deck(len(run.cards) + 1 if run else FIRST_LEVEL_SIZE)
        labels = tuple(card.label for card in cards)
        options = tuple(sample(labels, len(labels)))
        if options == labels:
            options = options[1:] + options[:1]
        return SavedRun(
            id=run.id if run else uuid4().hex, owner=page, phase="memorizing",
            round_id=uuid4().hex, started_at=now + FLIP_SECONDS, cards=cards, options=options,
            results=run.results if run else (),
        )

    @staticmethod
    def _order(value: object, options: tuple[str, ...]) -> tuple[str, ...]:
        if not isinstance(value, list) or any(not isinstance(card, str) or card not in options for card in value):
            raise ValueError("有無法辨識的牌，請再試一次。")
        if len(value) != len(set(value)):
            raise ValueError("每張牌只能選一次。")
        return tuple(value)

    def _record_moves(self, run: SavedRun, batch: object) -> tuple[SavedRun, list[dict]]:
        if not isinstance(batch, list):
            raise ValueError("排牌紀錄格式不正確。")
        draft, number = run.draft, run.recorded_moves
        events = []
        for move in batch:
            if not isinstance(move, dict) or type(move.get("seq")) is not int:
                raise ValueError("排牌紀錄格式不正確。")
            sequence = move["seq"]
            if sequence <= number:
                continue
            if sequence != number + 1:
                raise ValueError("有排牌步驟尚未同步，請再試一次。")
            updated = self._order(move.get("order"), run.options)
            added = set(updated) - set(draft)
            removed = set(draft) - set(updated)
            if len(added) == 1 and not removed:
                action = "choose"
                card = added.pop()
                if tuple(label for label in updated if label != card) != draft:
                    raise ValueError("選牌時請保留其他牌的順序。")
            elif len(removed) == 1 and not added:
                action = "remove"
                card = removed.pop()
                if tuple(label for label in draft if label != card) != updated:
                    raise ValueError("移除時請保留其他牌的順序。")
            elif not added and not removed and updated != draft:
                action = "reorder"
                card = ""
            else:
                raise ValueError("這個排牌步驟無法重播。")
            number = sequence
            draft = updated
            events.append({"seq": number, "action": action, "card": card, "order": draft})
        return replace(run, draft=draft, recorded_moves=number), events

    def _change(self, run: SavedRun | None, page: str, event: dict, now: float) -> tuple[SavedRun | None, list[dict]]:
        action = event.get("type")
        if action == "attach":
            if run is not None and run.owner != page:
                if run.phase in {"memorizing", "answering"}:
                    return replace(run, owner=page, phase="interrupted"), [
                        {"action": "interrupted", "order": run.draft},
                    ]
                return replace(run, owner=page), []
            return run, []
        if run is None:
            return (self._new_round(page, now) if action == "start" else None), []
        if run.owner != page:
            raise ValueError("這局已在另一個頁面開啟，請重新整理。")
        if event.get("roundId") != run.round_id:
            return run, []

        if action == "begin" and run.phase == "memorizing":
            if now < run.started_at:
                raise ValueError("翻牌完成後才能開始作答。")
            return replace(run, phase="answering"), []
        if action in {"moves", "submit"} and run.phase == "answering":
            updated, events = self._record_moves(run, event.get("moves", []))
            if action == "moves":
                return updated, events
            order = self._order(event.get("order"), run.options)
            if order != updated.draft:
                raise ValueError("有排牌步驟尚未同步，請再送出一次。")
            challenge = Challenge(tuple(card.label for card in run.cards), run.started_at)
            challenge.begin_answering(now=now)
            result = challenge.submit_order(order, now=now)
            saved = SavedResult(run.cards, order, result.elapsed_ms, result.passed, str(event.get("id")))
            events.append({"action": "submit", "order": order, "submission_id": saved.submission_id})
            return replace(updated, phase="result", results=run.results + (saved,)), events
        if action == "next" and run.phase == "result" and run.results[-1].passed:
            return self._new_round(page, now, run), []
        if run.phase == "interrupted" or (run.phase == "result" and not run.results[-1].passed):
            if action == "retry":
                return self._new_round(page, now), []
            if action == "home":
                return None, []
        return run, []

    def apply(
        self, tab: str, page: str, event: dict, *, now: float, player_id: str | None = None,
    ) -> SavedRun | None:
        pointer = f"{self.prefix}:tab:{tab}"
        for _ in range(8):
            with self.client.pipeline() as transaction:
                try:
                    transaction.watch(pointer)
                    run_id = transaction.get(pointer)
                    current = None
                    if run_id:
                        key = self._run_key(run_id)
                        transaction.watch(key)
                        fields = transaction.hgetall(key)
                        if fields:
                            current = SavedRun.restore(fields)
                    updated, events = self._change(current, page, event, now)
                    if updated == current and not events:
                        return updated

                    transaction.multi()
                    if updated is None:
                        transaction.delete(pointer)
                    else:
                        transaction.hset(self._run_key(updated.id), mapping=updated.fields())
                        if updated.id != run_id:
                            transaction.set(pointer, updated.id)
                        for step in events:
                            level = current.level if current else updated.level
                            transaction.xadd(self._stream_key(updated, level), {
                                "step": json.dumps(step, ensure_ascii=False),
                            })
                        if player_id and current and current.phase == "answering" and updated.phase == "result":
                            result = updated.results[-1]
                            count = len(result.cards)
                            analysis = self._analysis_key(player_id)
                            transaction.hincrby(analysis, f"attempts:{count}", 1)
                            transaction.hset(analysis, "latest", count)
                            first_miss = next(
                                (position for position, (card, label) in
                                 enumerate(zip(result.cards, result.order), 1) if card.label != label),
                                None,
                            )
                            if first_miss is not None:
                                transaction.hincrby(analysis, f"first:{count}:{first_miss}", 1)
                            if result.passed:
                                transaction.eval(
                                    UPDATE_RANKING, 2, self._leaderboard_key(updated.level),
                                    self._ranking_events_key(updated.level), player_id, result.elapsed_ms,
                                    RANKING_EVENT_LIMIT,
                                )
                    transaction.execute()
                    return updated
                except WatchError:
                    continue
        raise ValueError("這局正在更新，請再試一次。")

    def round_move_counts(self, run: SavedRun) -> list[int]:
        level_count = len(run.results) + (run.phase == "interrupted")
        with self.client.pipeline(transaction=False) as pipeline:
            for level in range(1, level_count + 1):
                pipeline.xrange(self._stream_key(run, level))
            streams = pipeline.execute()

        return [len(self._move_events(stream)) for stream in streams]

    def round_moves(self, run: SavedRun, level: int) -> list[dict]:
        level_count = len(run.results) + (run.phase == "interrupted")
        if not 1 <= level <= level_count:
            raise ValueError("這一關還沒有操作紀錄。")
        return self._move_events(self.client.xrange(self._stream_key(run, level)))

    @staticmethod
    def _move_events(stream: list[tuple[str, dict[str, str]]]) -> list[dict]:
        events = (json.loads(fields["step"]) for _, fields in stream)
        return [event for event in events if event["action"] in {"choose", "remove", "reorder"}]
