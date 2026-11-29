from dataclasses import asdict
from os import getenv
from pathlib import Path
from re import fullmatch
from time import time
from uuid import UUID

import streamlit as st
from redis import Redis
from redis.exceptions import RedisError

from memory_game.game import FIRST_LEVEL_SIZE
from memory_game.redis_game import FLIP_SECONDS, RedisGame, SavedResult, SavedRun

TITLE = "記憶牌挑戰"
ASSETS_DIR = Path(__file__).resolve().parent / "assets"
TABLE_KEY = "card-table"
LOCAL_REDIS = "redis://127.0.0.1:6385/0"

st.set_page_config(page_title=TITLE, layout="wide")
st.set_option("client.toolbarMode", "minimal")
st.html(ASSETS_DIR / "style.css")

card_table = st.components.v2.component(
    "card_table",
    html=(ASSETS_DIR / "table.html").read_text(encoding="utf-8"),
    js=(ASSETS_DIR / "table.js").read_text(encoding="utf-8"),
    isolate_styles=False,
)


@st.cache_resource
def game_store(url: str) -> RedisGame:
    client = Redis.from_url(url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2)
    return RedisGame(client)


def leaderboard_rows(store: RedisGame, scores: list[tuple[str, int]], player_id: str | None) -> list[dict]:
    names = store.nicknames([ranked_player for ranked_player, _ in scores])
    return [
        {"playerId": ranked_player, "name": names.get(ranked_player, f"玩家 {ranked_player[:4].upper()}"),
         "elapsedMs": elapsed_ms, "isYou": ranked_player == player_id}
        for ranked_player, elapsed_ms in scores
    ]


def leaderboard_data(store: RedisGame, level: object, player_id: str | None) -> dict:
    levels = store.leaderboard_levels()
    if type(level) is not int or level not in levels:
        raise ValueError("請選擇榜單上的關卡。")
    scores, cursor = store.leaderboard_snapshot(level)
    nickname_revision = store.nickname_revision()
    return {
        "level": level,
        "levels": list(levels),
        "cursor": cursor,
        "nicknameRevision": nickname_revision,
        "scores": leaderboard_rows(store, scores, player_id),
    }


def refresh_leaderboard() -> None:
    request = st.session_state[TABLE_KEY].get("live")
    if not isinstance(request, dict):
        return
    token, level, cursor = (request.get(key) for key in ("token", "level", "cursor"))
    board = st.session_state.get("leaderboard")
    if (type(token) is not int or not board or type(level) is not int or level != board["level"]
            or st.session_state.get("saved_run") is not None
            or not isinstance(cursor, str) or not fullmatch(r"[0-9]{1,20}-[0-9]{1,20}", cursor)):
        return
    update = {"token": token, "level": level, "cursor": cursor, "eventIds": []}
    try:
        store = game_store(getenv("MEMORY_CARD_REDIS_URL", LOCAL_REDIS))
        events, nickname_revision = store.leaderboard_updates(level, cursor)
        update["nicknameRevision"] = nickname_revision
        if events and store.ranking_cursor_expired(level, cursor):
            scores, update["cursor"] = store.leaderboard_snapshot(level)
            update["scores"] = leaderboard_rows(store, scores, st.session_state.get("player_id"))
            update["reset"] = True
        elif events:
            update["cursor"] = events[-1][0]
            update["eventIds"] = [event_id for event_id, _ in events]
            update["scores"] = leaderboard_rows(store, store.top_scores(level), st.session_state.get("player_id"))
        elif st.session_state.get("live_error") or request.get("reconnect") is True:
            # On reconnect, a full snapshot also handles a stream reset or a missing cursor.
            scores, update["cursor"] = store.leaderboard_snapshot(level)
            update["scores"] = leaderboard_rows(store, scores, st.session_state.get("player_id"))
        elif nickname_revision != request.get("nicknameRevision", board.get("nicknameRevision", 0)):
            update["scores"] = leaderboard_rows(store, store.top_scores(level), st.session_state.get("player_id"))
        st.session_state.live_error = False
    except RedisError:
        st.session_state.live_error = True
        update["error"] = "榜單暫時離線，連線後會繼續更新。"
    st.session_state.board_update = update

def report_rounds(store: RedisGame, run: SavedRun) -> list[dict]:
    moves = store.round_move_counts(run)
    rounds = [
        {"count": len(result.cards), "moves": move_count, "elapsedMs": result.elapsed_ms,
         "outcome": "passed" if result.passed else "failed"}
        for result, move_count in zip(run.results, moves)
    ]
    if run.phase == "interrupted":
        rounds.append({"count": len(run.cards), "moves": moves[-1], "elapsedMs": None, "outcome": "interrupted"})
    return rounds


def apply_action() -> None:
    event = st.session_state[TABLE_KEY].get("action")
    if not isinstance(event, dict):
        return

    st.session_state.last_action = event.get("id")
    st.session_state.action_error = ""
    action = event.get("type")
    st.session_state.action_type = action
    try:
        store = game_store(getenv("MEMORY_CARD_REDIS_URL", LOCAL_REDIS))
        if action == "attach":
            if not isinstance(event.get("tab"), str) or not isinstance(event.get("page"), str):
                raise ValueError("無法辨識這個瀏覽器分頁。")
            identity = (UUID(event["tab"]).hex, UUID(event["page"]).hex)
            player = event.get("player")
            player_id = UUID(player).hex if isinstance(player, str) else None
            st.session_state.nickname = store.nicknames([player_id]).get(player_id, "") if player_id else ""
        else:
            identity = st.session_state.get("identity")
            if not identity:
                raise ValueError("尚未連線，請再試一次。")
            player_id = st.session_state.get("player_id")

        if action in {"leaderboard", "personal", "nickname"}:
            if st.session_state.get("saved_run") is not None:
                raise ValueError("回首頁後就能使用這個功能。")
            if action == "leaderboard":
                st.session_state.leaderboard = leaderboard_data(store, event.get("level"), player_id)
                st.session_state.board_update = None
            elif action == "personal":
                if not player_id:
                    raise ValueError("請重新整理後再查看個人成績。")
                st.session_state.personal_scores = store.personal_scores(player_id, store.leaderboard_levels())
            else:
                if not player_id:
                    raise ValueError("請重新整理後再儲存暱稱。")
                st.session_state.nickname = store.save_nickname(player_id, event.get("nickname"))
            return

        run = store.apply(*identity, event, now=time(), player_id=player_id)
        st.session_state.identity = identity
        st.session_state.player_id = player_id
        st.session_state.saved_run = run
        if run is None and action in {"attach", "home"}:
            st.session_state.first_miss_analysis = store.player_analysis(player_id)

        if action in {"attach", "home", "retry", "next", "start"}:
            st.session_state.report_rounds = None
            st.session_state.replay = None
        if not run or event.get("roundId") != run.round_id:
            return
        ended = run.phase == "interrupted" or (run.phase == "result" and not run.results[-1].passed)
        if action == "report" and ended:
            st.session_state.report_rounds = report_rounds(store, run)
        elif action == "replay" and ended and st.session_state.get("report_rounds") is not None:
            level = event.get("level")
            if type(level) is not int:
                raise ValueError("請選擇要回放的關卡。")
            steps = store.round_moves(run, level)
            if not steps:
                raise ValueError("這一關還沒有操作紀錄。")
            cards = run.results[level - 1].cards if level <= len(run.results) else run.cards
            st.session_state.replay = {"level": level, "cards": [asdict(card) for card in cards], "steps": steps}
    except RedisError:
        st.session_state.action_error = "暫時連不到 Redis，請再試一次。"
    except ValueError as error:
        st.session_state.action_error = str(error)


def comparison(result: SavedResult) -> dict:
    cards = {card.label: asdict(card) for card in result.cards}
    return {"cards": [cards[label] for label in result.order], "correctOrder": list(cards.values())}


def table_data(run: SavedRun | None) -> dict:
    data = {
        "phase": "ready",
        "roundId": None,
        "count": FIRST_LEVEL_SIZE,
        "connected": bool(st.session_state.get("identity")),
        "ack": st.session_state.get("last_action"),
        "error": st.session_state.get("action_error", ""),
        "actionType": st.session_state.get("action_type"),
    }
    if run is None:
        analysis = st.session_state.get("first_miss_analysis")
        if analysis is None and data["connected"]:
            # A session can stay open while Streamlit reloads the application.
            try:
                store = game_store(getenv("MEMORY_CARD_REDIS_URL", LOCAL_REDIS))
                analysis = store.player_analysis(st.session_state.get("player_id"))
                st.session_state.first_miss_analysis = analysis
            except RedisError:
                pass
        data.update(
            nickname=st.session_state.get("nickname", ""),
            leaderboard=st.session_state.get("leaderboard"),
            boardUpdate=st.session_state.get("board_update"),
            personalScores=st.session_state.get("personal_scores"),
            analysis=analysis,
        )
        return data

    ended = run.phase in {"result", "interrupted"}
    data.update(
        phase="result" if ended else run.phase,
        roundId=run.round_id,
        count=len(run.cards),
        level=run.level,
        elapsedMs=round((time() - run.started_at) * 1_000),
        flipMs=round(FLIP_SECONDS * 1_000),
        recordedMoves=run.recorded_moves,
    )
    if not ended:
        cards = {card.label: asdict(card) for card in run.cards}
        order = cards.keys() if run.phase == "memorizing" else run.options
        data["cards"] = [cards[label] for label in order]
        if run.phase == "answering":
            data["draft"] = list(run.draft)
        return data

    latest = run.results[-1] if run.results else None
    interrupted = run.phase == "interrupted"
    rounds = st.session_state.get("report_rounds")
    data.update(
        passed=not interrupted and latest.passed,
        interrupted=interrupted,
        elapsedMs=0 if interrupted else latest.elapsed_ms,
        comparison=comparison(latest) if latest else None,
        highest=max((len(result.cards) for result in run.results if result.passed), default=0),
        totalMs=sum(result.elapsed_ms for result in run.results),
        rounds=rounds,
        reportOpen=rounds is not None,
        replay=st.session_state.get("replay"),
    )
    return data


card_table(
    key=TABLE_KEY,
    data=table_data(st.session_state.get("saved_run")),
    on_action_change=apply_action,
    on_live_change=refresh_leaderboard,
)
