const tables = new WeakMap();
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const ease = "cubic-bezier(.2,.76,.24,1)";
const boardSession = "memory-card-open-board";
const actionForPhase = {
    ready: ["start", "翻牌開始"],
    memorizing: ["begin", "開始作答"],
    answering: ["submit", "送出"],
};

function slideIn(panel, distance = 16) {
    if (!reducedMotion.matches) panel.animate(
        [{ transform: `translateX(${distance}px)` }, { transform: "none" }],
        { duration: 250, easing: ease },
    );
}

function rememberBoard(key, value) {
    try {
        if (value === null) sessionStorage.removeItem(key);
        else sessionStorage.setItem(key, String(value));
    } catch { /* A blocked storage policy only disables reconnect memory. */ }
}

function recalledBoard(key) {
    try { return sessionStorage.getItem(key); } catch { return null; }
}

function element(tag, className, text = "") {
    const node = document.createElement(tag);
    node.className = className;
    node.textContent = text;
    return node;
}

function clockText(milliseconds, precise = false) {
    const seconds = Math.floor(Math.max(0, milliseconds) / 1000);
    const minutes = String(Math.floor(seconds / 60)).padStart(2, "0");
    const remainder = String(seconds % 60).padStart(2, "0");
    const fraction = precise ? "." + String(milliseconds % 1000).padStart(3, "0") : "";
    return minutes + ":" + remainder + fraction;
}

function cardFace(card) {
    const face = element("span", "face-content");
    const icon = element("span", "material-symbol", card.icon);
    icon.style.color = card.color;
    icon.setAttribute("aria-hidden", "true");
    face.append(icon, element("span", "card-label", card.label));
    return face;
}

function cardTurn() {
    const turn = element("div", "card-turn");
    turn.append(element("span", "card-back"), element("div", "card-front"));
    return turn;
}

function prepareGrid(grid, count) {
    grid.style.setProperty("--columns", Math.min(count, 6));
    grid.classList.toggle("multirow", count > 5);
}

function showMemory(table, cards, count) {
    const { sequence } = table;
    prepareGrid(sequence, count);
    if (!sequence.firstChild?.classList.contains("memory-tile") || sequence.children.length !== count) {
        sequence.replaceChildren(...Array.from({ length: count }, (_, index) => {
            const tile = element("li", "slot memory-tile");
            tile.append(cardTurn(), element("span", "slot-number", String(index + 1)));
            return tile;
        }));
        // Commit the face-down layout before the first flip in a new set.
        if (cards.length) void sequence.offsetWidth;
    }
    [...sequence.children].forEach((tile, index) => {
        const front = tile.querySelector(".card-front");
        const back = tile.querySelector(".card-back");
        if (cards.length) front.replaceChildren(cardFace(cards[index]));
        else front.replaceChildren();
        front.setAttribute("aria-hidden", String(!cards.length));
        back.setAttribute("aria-hidden", String(Boolean(cards.length)));
        tile.classList.toggle("face-up", Boolean(cards.length));
    });
}

function answerSlot(index) {
    const slot = element("li", "slot answer-slot");
    slot.dataset.slot = index;
    slot.append(element("span", "slot-number", String(index + 1)));
    return slot;
}

function playableCard(card) {
    const button = element("button", "playing-card");
    button.type = "button";
    button.dataset.card = card.label;
    button.append(cardFace(card));
    return button;
}

function paintDraft(table, { move = false, focus = "", dropRect } = {}) {
    const cards = [...table.hand.values()];
    const before = new Map();
    if (move && !reducedMotion.matches) {
        for (const card of cards) before.set(card, card.getBoundingClientRect());
        if (dropRect) before.set(table.hand.get(dropRect.label), dropRect.rect);
        for (const card of cards) for (const animation of card.getAnimations()) animation.cancel();
    }

    let trayIndex = 0;
    for (const [label, card] of table.hand) {
        const index = table.draft.indexOf(label);
        const slot = index < 0 ? table.tray.children[trayIndex] : table.sequence.children[index];
        if (card.parentElement !== slot) slot.append(card);
        card.setAttribute("aria-label", index < 0
            ? "選取 " + label : "移除第 " + (index + 1) + " 張 " + label);
        trayIndex++;
    }

    if (before.size) {
        const moves = cards.map(card => [card, before.get(card), card.getBoundingClientRect()]);
        for (const [card, from, to] of moves) {
            const dx = from.left - to.left;
            const dy = from.top - to.top;
            if (Math.abs(dx) + Math.abs(dy) < .5 || !from.width || !to.width) continue;
            card.animate([
                { transform: "translate(" + dx + "px," + dy + "px) scale("
                    + from.width / to.width + "," + from.height / to.height + ")" },
                { transform: "none" },
            ], { duration: 225, easing: ease });
        }
    }

    [...table.sequence.children].forEach((slot, index) => {
        slot.classList.toggle("next-slot", index === table.draft.length);
    });
    const status = "已排 " + table.draft.length + " / " + table.data.count;
    table.counter.textContent = status;
    table.status.textContent = status;
    syncAction(table);
    if (focus) table.hand.get(focus)?.focus({ preventScroll: true });
}

function revealTray(table, roundId) {
    if (table.data.roundId !== roundId || table.data.phase !== "answering") return;
    table.dealing = false;
    table.trayRegion.classList.remove("is-dealing");
    table.trayRegion.removeAttribute("inert");
    const main = table.root.closest('[data-testid="stMain"]');
    if (main && table.trayRegion.getBoundingClientRect().bottom > main.getBoundingClientRect().bottom) {
        table.trayRegion.scrollIntoView({ block: "nearest", behavior: reducedMotion.matches ? "instant" : "smooth" });
    }
    syncAction(table);
}

function buildAnswer(table) {
    const { data, sequence, tray, trayRegion } = table;
    prepareGrid(sequence, data.count);
    prepareGrid(tray, data.count);
    sequence.replaceChildren(...Array.from({ length: data.count }, (_, index) => answerSlot(index)));
    tray.replaceChildren(...data.cards.map(() => element("li", "slot tray-slot")));
    table.hand = new Map(data.cards.map(card => [card.label, playableCard(card)]));
    trayRegion.hidden = false;
    paintDraft(table);
}

function animateTogether(nodes, frames, duration) {
    const start = document.timeline.currentTime;
    return Promise.all(nodes.map((node, index) => {
        const animation = node.animate(frames(index), { duration, fill: "both" });
        if (typeof start === "number") animation.startTime = start;
        return animation.finished.catch(() => {});
    }));
}

async function dealCards(table) {
    const id = table.data.roundId;
    const oldSlots = [...table.sequence.children];
    const from = oldSlots.map(slot => slot.getBoundingClientRect());
    if (reducedMotion.matches || !oldSlots[0]?.classList.contains("memory-tile")) {
        buildAnswer(table);
        revealTray(table, id);
        return;
    }

    table.dealing = true;
    table.trayRegion.classList.add("is-dealing");
    table.trayRegion.setAttribute("inert", "");
    for (const tile of oldSlots) tile.classList.remove("face-up");
    await new Promise(resolve => setTimeout(resolve, 175));
    if (!table.root.isConnected || table.data.phase !== "answering" || table.data.roundId !== id) return;
    buildAnswer(table);

    const to = [...table.tray.children].map(slot => slot.getBoundingClientRect());
    const root = table.root.getBoundingClientRect();
    const centerX = rects => (rects[0].left + Math.max(...rects.map(rect => rect.right))) / 2;
    const translate = (x, y, sx = 1, sy = 1, rotation = 0) => "translate("
        + x + "px," + y + "px) rotate(" + rotation + "deg) scale(" + sx + "," + sy + ")";
    const flights = from.map((source, index) => {
        const ghost = element("div", "dealt-card");
        const turn = cardTurn();
        turn.querySelector(".card-front").append(cardFace(table.data.cards[index]));
        ghost.append(turn);
        ghost.style.width = source.width + "px";
        ghost.style.height = source.height + "px";
        table.layer.append(ghost);
        return ghost;
    });
    await animateTogether(flights, index => {
        const source = from[index];
        const target = to[index];
        const fan = (index % 5 - 2) * 2;
        return [
            { transform: translate(source.left - root.left, source.top - root.top), offset: 0, easing: ease },
            { transform: translate(centerX(from) - root.left - source.width / 2, from[0].top - root.top + fan,
                .89, .89, fan), offset: .37, easing: ease },
            { transform: translate(centerX(to) - root.left - source.width / 2, to[0].top - root.top + fan,
                .77, .77, fan), offset: .66, easing: ease },
            { transform: translate(target.left - root.left, target.top - root.top,
                target.width / source.width, target.height / source.height), offset: 1 },
        ];
    }, 460);
    await animateTogether(flights.map(ghost => ghost.firstElementChild), () => [
        { transform: "rotateY(0deg)", easing: ease },
        { transform: "rotateY(180deg)" },
    ], 175);
    for (const flight of flights) flight.remove();
    revealTray(table, id);
}

function updateClock(table) {
    clearTimeout(table.clockTick);
    const { data } = table;
    if (data.phase === "ready") return;
    if (data.phase === "result") {
        table.clock.textContent = clockText(data.elapsedMs, true);
        return;
    }

    function tick() {
        if (!table.root.isConnected) return;
        const elapsed = Math.max(0, Math.floor(performance.now() - table.started));
        table.clock.textContent = clockText(elapsed);
        table.clockTick = setTimeout(tick, 1000 - elapsed % 1000);
    }
    tick();
}

function syncAction(table) {
    const { data, primary } = table;
    const action = data.connected ? actionForPhase[data.phase]
        : ["attach", data.error ? "重新連線" : "連線中…"];
    primary.hidden = !action;
    if (action) {
        const [type, label] = action;
        primary.dataset.action = type;
        primary.textContent = table.pending && type === "submit" ? "判分中…" : label;
        primary.disabled = Boolean(table.pending)
            || (type === "attach" && !data.error)
            || (type === "begin" && !table.readyToAnswer)
            || (type === "submit" && (table.dealing || table.draft.length !== data.count));
    }
    for (const button of [table.verdictAction, table.retry, table.home]) {
        button.disabled = Boolean(table.pending);
    }
    for (const button of table.report.querySelectorAll(".report-replay")) {
        button.disabled = Boolean(table.pending);
    }
    const homeDisabled = !data.connected || Boolean(table.pending);
    table.openBoard.disabled = homeDisabled;
    table.saveNickname.disabled = homeDisabled;
    table.nickname.disabled = !data.connected;
    table.nickname.readOnly = Boolean(table.pending);
    table.boardLevel.disabled = homeDisabled || !table.boardLevel.options.length;
    table.retryBoard.disabled = homeDisabled;
    table.personalRetry.disabled = homeDisabled;
    table.publicView.disabled = homeDisabled;
    table.personalView.disabled = homeDisabled;
}

function showGradedOrder(sequence, { cards, correctOrder }) {
    prepareGrid(sequence, cards.length);
    if (!sequence.firstChild?.classList.contains("answer-slot") || sequence.children.length !== cards.length) {
        sequence.replaceChildren(...Array.from({ length: cards.length }, (_, index) => answerSlot(index)));
    }
    const firstError = cards.findIndex((card, index) => card.label !== correctOrder[index].label);
    cards.forEach((card, index) => {
        const slot = sequence.children[index];
        const ok = card.label === correctOrder[index].label;
        const view = element("div", "playing-card judged-card");
        view.append(cardFace(card));
        const marker = element("span", "verdict-mark material-symbol", ok ? "check" : "close");
        marker.setAttribute("aria-hidden", "true");
        view.append(marker, element("span", "sr-only", ok ? "位置正確" : "位置錯誤"));
        slot.querySelector(".playing-card")?.remove();
        slot.classList.remove("next-slot");
        slot.append(view);
        slot.dataset.grade = ok ? "right" : "wrong";
        slot.classList.toggle("first-error", index === firstError);
    });
}

function showResult(table) {
    const { data, sequence, dialog, verdictAction } = table;
    if (data.interrupted) showMemory(table, [], data.count);
    else showGradedOrder(sequence, data.comparison);
    dialog.dataset.verdict = data.passed ? "passed" : "failed";
    dialog.querySelector("h2").textContent = data.passed ? "過關" : "失敗";
    verdictAction.textContent = data.passed ? "下一關" : "看本局紀錄";
}

function showReport(table) {
    const { data, report } = table;
    report.querySelector(".report-interruption").hidden = !data.interrupted;
    report.querySelector(".total-time").textContent = clockText(data.totalMs, true);
    report.querySelector(".best-score").textContent = data.highest + " 張";
    const outcomes = { passed: "過關", failed: "失敗", interrupted: "中止" };
    const rows = data.rounds.map((round, index) => {
        const row = document.createElement("tr");
        const position = element("th", "report-level", `第 ${index + 1} 關`);
        position.scope = "row";
        position.append(element("span", "report-card-count", ` ${round.count} 張`));
        const elapsed = round.elapsedMs === null ? "—" : clockText(round.elapsedMs, true);
        const verdict = element("td", "round-verdict", outcomes[round.outcome]);
        verdict.dataset.verdict = round.outcome;
        const moves = document.createElement("td");
        const group = element("div", "report-moves");
        group.append(element("span", "", `${round.moves} 步`));
        if (round.moves) {
            const replay = element("button", "report-replay", "回放");
            replay.type = "button";
            replay.dataset.replay = index + 1;
            replay.setAttribute("aria-label", `回放第 ${index + 1} 關`);
            replay.setAttribute("aria-haspopup", "dialog");
            group.append(replay);
        }
        moves.append(group);
        row.append(position, moves, element("td", "report-elapsed", elapsed), verdict);
        return row;
    });
    report.querySelector("tbody").replaceChildren(...rows);
    report.querySelector(".review").hidden = !data.comparison;
    if (data.comparison) {
        const { correctOrder } = data.comparison;
        prepareGrid(table.correct, correctOrder.length);
        table.correct.replaceChildren(...correctOrder.map((card, index) => {
            const slot = element("li", "review-card");
            slot.append(element("span", "slot-number", String(index + 1)), cardFace(card));
            return slot;
        }));
        if (data.interrupted) showGradedOrder(table.sequence, data.comparison);
        table.sequence.setAttribute("aria-label", "你的牌序");
        table.reportOrder.append(table.sequence);
    }

    table.dialog.close();
    table.surface.hidden = true;
    table.meta.hidden = true;
    report.hidden = false;
    slideIn(report);
    table.root.closest('[data-testid="stMain"]')?.scrollTo({ top: 0, behavior: "instant" });
    report.querySelector("h2").focus({ preventScroll: true });
}

function paintReplay(table) {
    const { cursor, steps, faces } = table.replay;
    const step = steps[cursor];
    const action = { choose: `選入 ${step.card}`, remove: `移除 ${step.card}`, reorder: "調整牌序" };
    table.replayStep.textContent = `第 ${cursor + 1} / ${steps.length} 步　${action[step.action]}`;
    const old = new Map([...faces].filter(([, face]) => face.isConnected)
        .map(([label, face]) => [label, face.getBoundingClientRect()]));
    for (const [label, face] of faces) {
        if (!step.order.includes(label)) face.remove();
        for (const animation of face.getAnimations()) animation.cancel();
    }
    step.order.forEach((label, index) => {
        const face = faces.get(label);
        const slot = table.replayOrder.children[index];
        if (face.parentElement !== slot) slot.append(face);
    });
    if (!reducedMotion.matches && table.replayDialog.open) {
        step.order.forEach(label => {
            const face = faces.get(label);
            const prior = old.get(label);
            const next = face.getBoundingClientRect();
            const start = prior ? `translate(${prior.left - next.left}px, ${prior.top - next.top}px)` : "scale(.9)";
            face.animate([{ transform: start }, { transform: "none" }], { duration: 210, easing: ease });
        });
    }
    table.replayPrev.setAttribute("aria-disabled", String(cursor === 0));
    table.replayNext.setAttribute("aria-disabled", String(cursor === steps.length - 1));
}

function openReplay(table, { level, cards, steps }) {
    const faces = new Map(cards.map(card => {
        const face = element("div", "playing-card");
        face.append(cardFace(card));
        return [card.label, face];
    }));
    table.replay = { level, steps, cursor: 0, faces };
    table.replayDialog.querySelector("h2").textContent = `第 ${level} 關回放`;
    prepareGrid(table.replayOrder, cards.length);
    table.replayOrder.replaceChildren(...cards.map((_, index) => answerSlot(index)));
    paintReplay(table);
    table.replayDialog.showModal();
}

function requestLeaderboard(table) {
    table.liveRequest = null;
    table.liveCursor = null;
    if (table.displayedLevel !== Number(table.boardLevel.value || 1)) table.boardScores.hidden = true;
    table.retryBoard.hidden = true;
    table.boardFeedback.classList.remove("sr-only", "has-error");
    table.boardFeedback.textContent = "讀取成績中…";
    table.liveStatus.textContent = "";
    table.liveStatus.dataset.eventIds = "";
    sendAction(table, "leaderboard", { level: Number(table.boardLevel.value || 1) });
}

function renderRankRows(table, scores, animate = false) {
    const body = table.boardScores.tBodies[0];
    const current = new Map([...body.rows].map(row => [row.dataset.player, {
        top: row.getBoundingClientRect().top, time: row.dataset.elapsed,
    }]));
    const rows = scores.map(({ playerId, name, elapsedMs, isYou }, index) => {
        const row = document.createElement("tr");
        row.dataset.player = playerId;
        row.dataset.elapsed = elapsedMs;
        const player = document.createElement("td");
        const profile = element("div", "rank-profile");
        profile.append(element("bdi", "", name));
        if (isYou) {
            row.classList.add("your-score");
            profile.append(element("span", "rank-you", "你"));
        }
        player.append(profile);
        row.append(element("td", "rank-number", String(index + 1)), player,
            element("td", "rank-time", clockText(elapsedMs, true)));
        return row;
    });
    body.replaceChildren(...rows);
    table.boardScores.hidden = !rows.length;
    table.boardFeedback.classList.toggle("sr-only", Boolean(rows.length));
    table.boardFeedback.textContent = rows.length ? `本關共顯示 ${rows.length} 筆成績` : "這一關還沒有過關紀錄。";
    for (const row of rows) {
        const before = current.get(row.dataset.player);
        if (!animate || reducedMotion.matches) continue;
        const offset = before ? before.top - row.getBoundingClientRect().top : 8;
        if (offset) row.animate([{ transform: `translateY(${offset}px)` }, { transform: "none" }],
            { duration: 280, easing: ease });
        if (!before || before.time !== row.dataset.elapsed) {
            row.animate([{ backgroundColor: "#705737" }, { backgroundColor: "transparent" }],
                { duration: 1000, easing: ease });
        }
    }
}

function paintLeaderboard(table) {
    const { leaderboard, error, count } = table.data;
    if (error) {
        table.boardFeedback.textContent = error;
        table.boardFeedback.classList.add("has-error");
        table.retryBoard.hidden = false;
        return;
    }
    if (table.boardLevel.options.length !== leaderboard.levels.length) {
        table.boardLevel.replaceChildren(...leaderboard.levels.map(level =>
            new Option(`第 ${level} 關・${count + level - 1} 張`, level),
        ));
    }
    table.boardLevel.value = leaderboard.level;
    table.displayedLevel = leaderboard.level;
    const key = boardSession + "-" + leaderboard.level;
    table.liveCursor = recalledBoard(key) || leaderboard.cursor;
    table.nicknameRevision = leaderboard.nicknameRevision;
    table.liveReconnect = table.liveCursor !== leaderboard.cursor;
    rememberBoard(boardSession, leaderboard.level);
    rememberBoard(key, table.liveCursor);
    table.liveStatus.dataset.state = "ready";
    table.liveStatus.textContent = "自動更新";
    renderRankRows(table, leaderboard.scores);
}

function pollLeaderboard(table) {
    if (table.board.hidden || table.publicScores.hidden || table.pending || !table.liveCursor
        || table.root.dataset.phase !== "ready") return;
    if (navigator.onLine === false) {
        table.liveReconnect = true;
        table.liveRequest = null;
        table.liveStatus.dataset.state = "offline";
        table.liveStatus.textContent = "已離線";
        return;
    }
    if (table.liveRequest && Date.now() - table.liveRequest.started < 4500) return;
    const token = ++table.liveToken;
    table.liveRequest = { token, started: Date.now() };
    table.trigger("live", {
        token, level: table.displayedLevel, cursor: table.liveCursor, reconnect: Boolean(table.liveReconnect),
        nicknameRevision: table.nicknameRevision,
    });
}

function applyLeaderboardUpdate(table, update) {
    if (!update || update.token !== table.liveRequest?.token || update.level !== table.displayedLevel
        || table.board.hidden || table.publicScores.hidden) return;
    table.liveRequest = null;
    if (update.error) {
        table.liveReconnect = true;
        table.liveStatus.dataset.state = "offline";
        table.liveStatus.textContent = update.error;
        return;
    }
    const resumed = table.liveReconnect;
    table.liveReconnect = false;
    table.liveCursor = update.cursor;
    const nicknameChanged = update.nicknameRevision !== table.nicknameRevision;
    table.nicknameRevision = update.nicknameRevision;
    rememberBoard(boardSession + "-" + update.level, update.cursor);
    table.liveStatus.dataset.state = "ready";
    if (!update.scores) return;
    const eventCount = update.eventIds.length;
    const visibleNames = nicknameChanged && new Map([...table.boardScores.tBodies[0].rows].map(row =>
        [row.dataset.player, row.querySelector("bdi").textContent]));
    const visibleNameChanged = visibleNames && update.scores.some(({ playerId, name }) =>
        visibleNames.has(playerId) && visibleNames.get(playerId) !== name);
    if (update.reset) {
        table.liveStatus.textContent = "已載入最新榜單";
    } else if (eventCount) {
        table.liveStatus.textContent = resumed ? `已接續 ${eventCount} 筆更新` : "榜單已更新";
    } else if (visibleNameChanged) {
        table.liveStatus.textContent = "暱稱已更新";
    } else {
        table.liveStatus.textContent = "自動更新";
    }
    table.liveStatus.dataset.eventIds = update.eventIds.join(",");
    renderRankRows(table, update.scores, Boolean(eventCount));
}

function showBoardView(table, personal) {
    table.publicScores.hidden = personal;
    table.personalScores.hidden = !personal;
    table.publicView.setAttribute("aria-pressed", String(!personal));
    table.personalView.setAttribute("aria-pressed", String(personal));
    table.liveRequest = null;
    if (personal) {
        table.personalTable.hidden = true;
        table.personalRetry.hidden = true;
        table.personalFeedback.textContent = "讀取個人成績中…";
        sendAction(table, "personal");
    } else {
        requestLeaderboard(table);
    }
}

function paintPersonal(table) {
    const { personalScores = [], error } = table.data;
    const rows = error ? [] : (personalScores ?? []);
    table.personalTable.tBodies[0].replaceChildren(...rows.map(({ level, count, rank, elapsedMs }) => {
        const row = document.createElement("tr");
        const levelName = element("th", "", `第 ${level} 關`);
        levelName.scope = "row";
        levelName.append(element("span", "report-card-count", ` ${count} 張`));
        row.append(levelName, element("td", "rank-time", clockText(elapsedMs, true)),
            element("td", "personal-rank", `第 ${rank.toLocaleString("zh-TW")} 名`));
        return row;
    }));
    table.personalTable.hidden = !rows.length;
    table.personalRetry.hidden = !error;
    table.personalFeedback.textContent = error || (rows.length ? "" : "過關後，就能在這裡看到各關的最佳成績。");
}

function paintAnalysis(table, resetSelection = false) {
    const data = table.data.analysis;
    const groups = (data?.groups ?? []).filter(group => Array.isArray(group.firstMisses));
    const old = resetSelection ? data?.latestCount : Number(table.analysisCount.value);
    table.analysisCount.replaceChildren(...groups.map(({ count }) => new Option(`${count} 張`, count)));
    const selected = groups.find(group => group.count === old)
        ?? groups.find(group => group.count === data?.latestCount) ?? groups[0];
    table.analysisCount.hidden = !selected;
    table.analysisSummary.hidden = Boolean(selected);
    table.analysisMetrics.hidden = !selected;
    if (!selected) return;
    const { attempts, count, firstMisses } = selected;
    table.analysisCount.value = count;
    const failed = firstMisses.reduce((total, misses) => total + misses, 0);
    const most = Math.max(...firstMisses);
    const positions = firstMisses.flatMap((misses, index) => misses === most ? [index + 1] : []);
    table.analysisPassed.textContent = `${attempts - failed}／${attempts} 次`;
    table.analysisFirst.textContent = failed ? `第 ${positions.join("、")} 格` : "尚未出現錯位";
    table.analysisDetail.hidden = !failed;
    table.analysisDetail.textContent = !failed ? "" : positions.length > 1
        ? `${failed} 次答錯，這幾格各出現 ${most} 次`
        : `${failed} 次答錯中有 ${most} 次從這格開始`;
}

function changeDraft(table, label, target = null) {
    const draft = table.draft;
    const oldIndex = draft.indexOf(label);
    if (target === "tray" && oldIndex < 0) return false;
    if (oldIndex >= 0 && typeof target === "number" && Math.min(target, draft.length - 1) === oldIndex) return false;
    if (oldIndex >= 0) draft.splice(oldIndex, 1);
    if (typeof target === "number") draft.splice(Math.min(target, draft.length), 0, label);
    else if (target === null && oldIndex < 0) draft.push(label);
    return true;
}

function queueMoves(table) {
    clearTimeout(table.flushTimer);
    table.flushTimer = setTimeout(() => {
        if (!table.root.isConnected || table.data.phase !== "answering"
            || table.pending || table.movesRequest || !table.moves.length) return;
        table.movesRequest = ++table.actionId;
        table.trigger("action", {
            type: "moves", id: table.movesRequest, roundId: table.data.roundId, moves: table.moves.slice(),
        });
    }, 80);
}

function recordDraft(table) {
    table.moves.push({ seq: ++table.moveSequence, order: table.draft.slice() });
    queueMoves(table);
}

function sendAction(table, type, fields = {}) {
    if (table.pending) return;
    table.pending = ++table.actionId;
    const event = { id: table.pending, type, roundId: table.data.roundId, ...fields };
    if (type === "attach") {
        event.tab = table.tab;
        event.page = table.page;
        event.player = table.player;
    } else if (type === "submit") {
        event.order = table.draft.slice();
        event.moves = table.moves.slice();
    }
    syncAction(table);
    table.trigger("action", event);
}

function bindInput(table) {
    const { root } = table;
    const canEdit = () => table.data.phase === "answering" && !table.dealing && !table.pending;
    table.dialog.addEventListener("cancel", event => event.preventDefault());
    table.replayDialog.addEventListener("close", () => {
        if (!table.report.hidden && table.replay) {
            table.report.querySelector(`[data-replay="${table.replay.level}"]`)?.focus({ preventScroll: true });
        }
        table.replay = null;
    });
    table.nickname.form.addEventListener("submit", event => {
        event.preventDefault();
        sendAction(table, "nickname", { nickname: table.nickname.value });
    });
    table.nickname.addEventListener("input", () => { table.nicknameFeedback.textContent = ""; });
    table.boardLevel.addEventListener("change", () => requestLeaderboard(table));
    table.analysisCount.addEventListener("change", () => paintAnalysis(table));
    root.addEventListener("click", event => {
        const button = event.target.closest("button");
        if (button === table.primary) sendAction(table, button.dataset.action);
        else if (button === table.openBoard) {
            table.surface.hidden = true;
            table.board.hidden = false;
            slideIn(table.board);
            table.board.querySelector("h2").focus();
            showBoardView(table, false);
        } else if (button === table.backFromBoard) {
            table.board.hidden = true;
            table.surface.hidden = false;
            table.liveRequest = null;
            rememberBoard(boardSession, null);
            slideIn(table.surface, -16);
            table.openBoard.focus();
        } else if (button === table.retryBoard) requestLeaderboard(table);
        else if (button === table.publicView && table.publicScores.hidden) showBoardView(table, false);
        else if (button === table.personalView && table.personalScores.hidden) showBoardView(table, true);
        else if (button === table.personalRetry) showBoardView(table, true);
        else if (button === table.verdictAction) {
            sendAction(table, table.data.passed ? "next" : "report");
        } else if (button === table.retry) sendAction(table, "retry");
        else if (button === table.home) sendAction(table, "home");
        else if (button?.dataset.replay) sendAction(table, "replay", { level: Number(button.dataset.replay) });
        else if (button === table.replayClose) table.replayDialog.close();
        else if (button === table.replayPrev || button === table.replayNext) {
            if (button.getAttribute("aria-disabled") === "true") return;
            table.replay.cursor += button === table.replayNext ? 1 : -1;
            paintReplay(table);
        } else if (button?.dataset.card && canEdit() && (event.detail === 0 || performance.now() > table.suppressClick)) {
            const label = button.dataset.card;
            changeDraft(table, label);
            recordDraft(table);
            paintDraft(table, { move: true, focus: event.detail === 0 ? label : "" });
        }
    });

    function destination(x, y) {
        const element = document.elementFromPoint(x, y);
        if (element?.closest(".sequence") === table.sequence) {
            const slot = element.closest("[data-slot]");
            return { zone: table.sequence, index: slot ? Number(slot.dataset.slot) : table.draft.length };
        }
        if (element?.closest(".card-tray") === table.trayRegion) return { zone: table.trayRegion, index: "tray" };
        return null;
    }

    function highlight(target) {
        table.sequence.classList.toggle("is-drop-target", target?.zone === table.sequence);
        table.trayRegion.classList.toggle("is-drop-target", target?.zone === table.trayRegion);
        for (const slot of table.sequence.children) {
            slot.classList.toggle("slot-drop-target", target?.zone === table.sequence
                && Number(slot.dataset.slot) === target.index);
        }
    }

    function moveGhost(drag) {
        drag.ghost.style.transform = "translate3d(" + (drag.x - drag.offsetX) + "px,"
            + (drag.y - drag.offsetY) + "px,0) rotate(4deg)";
        highlight(destination(drag.x, drag.y));
    }

    function scrollWhileDragging(drag) {
        if (table.drag !== drag || !drag.ghost) return;
        const main = root.closest('[data-testid="stMain"]');
        if (main) {
            const bounds = main.getBoundingClientRect();
            const edge = 54;
            const delta = drag.y < bounds.top + edge ? -Math.ceil((bounds.top + edge - drag.y) / 4)
                : drag.y > bounds.bottom - edge ? Math.ceil((drag.y - bounds.bottom + edge) / 4) : 0;
            if (delta) {
                main.scrollTop += delta;
                highlight(destination(drag.x, drag.y));
            }
        }
        drag.frame = requestAnimationFrame(() => scrollWhileDragging(drag));
    }

    root.addEventListener("pointerdown", event => {
        const card = event.target.closest("button[data-card]");
        if (!card || !canEdit() || table.drag || !event.isPrimary || event.button !== 0) return;
        table.suppressClick = 0;
        table.drag = { card, pointer: event.pointerId, x: event.clientX, y: event.clientY };
        if (event.pointerType !== "mouse") card.setPointerCapture(event.pointerId);
    });

    root.addEventListener("pointermove", event => {
        const drag = table.drag;
        if (!drag || drag.pointer !== event.pointerId) return;
        if (!drag.ghost) {
            if (Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 8) return;
            const rect = drag.card.getBoundingClientRect();
            drag.offsetX = drag.x - rect.left;
            drag.offsetY = drag.y - rect.top;
            drag.ghost = drag.card.cloneNode(true);
            drag.ghost.classList.add("drag-preview");
            drag.ghost.removeAttribute("data-card");
            drag.ghost.setAttribute("aria-hidden", "true");
            drag.ghost.tabIndex = -1;
            drag.ghost.style.width = rect.width + "px";
            drag.ghost.style.height = rect.height + "px";
            root.append(drag.ghost);
            drag.card.classList.add("is-dragging");
            root.setPointerCapture(event.pointerId);
            drag.frame = requestAnimationFrame(() => scrollWhileDragging(drag));
        }
        drag.x = event.clientX;
        drag.y = event.clientY;
        moveGhost(drag);
    });

    function endDrag(event, cancelled = false) {
        const drag = table.drag;
        if (!drag || drag.pointer !== event.pointerId) return;
        table.drag = null;
        if (!drag.ghost) return;
        table.suppressClick = performance.now() + 350;
        cancelAnimationFrame(drag.frame);
        const target = !cancelled && destination(event.clientX, event.clientY);
        const dropRect = { label: drag.card.dataset.card, rect: drag.ghost.getBoundingClientRect() };
        drag.ghost.remove();
        drag.card.classList.remove("is-dragging");
        highlight(null);
        if (target && canEdit() && changeDraft(table, dropRect.label, target.index)) {
            recordDraft(table);
            paintDraft(table, { move: true, dropRect });
        }
    }
    root.addEventListener("pointerup", endDrag);
    root.addEventListener("pointercancel", event => endDrag(event, true));
    root.addEventListener("pointerleave", event => {
        if (table.drag && !table.drag.ghost) endDrag(event, true);
    });
}

function browserPlayer(tab) {
    const key = "memory-card-challenge-player";
    try {
        const saved = localStorage.getItem(key);
        if (saved) return saved;
        const player = crypto.randomUUID();
        localStorage.setItem(key, player);
        return player;
    } catch {
        return tab;
    }
}

function newTable(root) {
    const find = selector => root.querySelector(selector);
    const tab = sessionStorage.getItem("memory-card-challenge-tab") ?? crypto.randomUUID();
    sessionStorage.setItem("memory-card-challenge-tab", tab);
    document.documentElement.dataset.memoryCardPage ??= crypto.randomUUID();
    const table = {
        root,
        tab,
        page: document.documentElement.dataset.memoryCardPage,
        player: browserPlayer(tab),
        sequence: find(".sequence"),
        counter: find(".answer-count"),
        trayRegion: find(".card-tray"),
        tray: find(".tray"),
        primary: find(".action-primary"),
        openBoard: find(".action-leaderboard"),
        nickname: find("#player-nickname"),
        saveNickname: find(".nickname-save"),
        nicknameFeedback: find(".nickname-feedback"),
        board: find(".leaderboard-panel"),
        boardLevel: find("#leaderboard-level"),
        boardScores: find(".leaderboard-scores"),
        boardFeedback: find(".leaderboard-feedback"),
        liveStatus: find(".leaderboard-live"),
        publicScores: find("#public-scores"),
        publicView: find(".board-public"),
        personalScores: find("#personal-scores"),
        personalView: find(".board-personal"),
        personalTable: find(".personal-table"),
        personalFeedback: find(".personal-feedback"),
        personalRetry: find(".personal-retry"),
        analysis: find(".home-analysis"),
        analysisCount: find("#analysis-count"),
        analysisSummary: find(".analysis-summary"),
        analysisMetrics: find(".analysis-metrics"),
        analysisPassed: find(".analysis-passed"),
        analysisFirst: find(".analysis-first"),
        analysisDetail: find(".analysis-detail"),
        backFromBoard: find(".leaderboard-back"),
        retryBoard: find(".leaderboard-retry"),
        retry: find(".action-retry"),
        home: find(".action-home"),
        status: find(".game-status"),
        clock: find(".clock"),
        meta: find(".round-meta"),
        dialog: find(".verdict-dialog"),
        verdictAction: find(".verdict-action"),
        surface: find(".table-surface"),
        report: find(".round-report"),
        reportOrder: find(".report-order"),
        replayDialog: find(".replay-dialog"),
        replayStep: find(".replay-step"),
        replayOrder: find(".replay-order"),
        replayPrev: find(".replay-prev"),
        replayNext: find(".replay-next"),
        replayClose: find(".replay-close"),
        correct: find(".correct-order"),
        layer: find(".animation-layer"),
        actionId: 0,
        liveToken: 0,
        draft: [],
        moves: [],
        moveSequence: 0,
        suppressClick: 0,
    };
    bindInput(table);
    const offline = () => pollLeaderboard(table);
    const online = () => {
        table.liveRequest = null;
        table.liveReconnect = true;
        pollLeaderboard(table);
    };
    window.addEventListener("offline", offline);
    window.addEventListener("online", online);
    const watch = setInterval(() => {
        if (root.isConnected) pollLeaderboard(table);
        else {
            clearInterval(watch);
            window.removeEventListener("offline", offline);
            window.removeEventListener("online", online);
        }
    }, 1000);
    return table;
}

export default function renderTable({ parentElement, data, setTriggerValue }) {
    const root = parentElement.querySelector(".game-table");
    const table = tables.get(root) ?? newTable(root);
    tables.set(root, table);
    const previous = table.data;
    table.trigger = setTriggerValue;
    table.data = data;
    if (!previous?.connected && data.connected) table.nickname.value = data.nickname ?? "";
    const profileAction = ["nickname", "leaderboard", "personal"].includes(data.actionType);
    const acknowledged = data.ack === table.pending;
    if (acknowledged) {
        table.pending = null;
        if (data.actionType === "leaderboard") paintLeaderboard(table);
        if (data.actionType === "personal") paintPersonal(table);
        if (data.actionType === "nickname") {
            if (!data.error) table.nickname.value = data.nickname;
            table.nicknameFeedback.classList.toggle("has-error", Boolean(data.error));
            table.nicknameFeedback.textContent = data.error || (data.nickname ? "暱稱已儲存" : "已改用預設暱稱");
        }
    }
    applyLeaderboardUpdate(table, data.boardUpdate);
    if (data.phase === "ready" && (!previous?.connected || previous.phase !== "ready")) {
        paintAnalysis(table, true);
    }
    for (const error of root.querySelectorAll(".game-error, .report-error, .verdict-error")) {
        error.textContent = profileAction ? "" : data.error;
        error.hidden = !error.textContent;
    }
    if (!table.startedConnection) {
        table.startedConnection = true;
        setTimeout(() => sendAction(table, "attach"), 0);
    }
    if (previous?.roundId === data.roundId) {
        table.moves = table.moves.filter(move => move.seq > (data.recordedMoves ?? 0));
        if (data.ack === table.movesRequest) table.movesRequest = null;
        if (data.phase === "answering" && !data.error && table.moves.length) queueMoves(table);
    }
    if (previous?.phase === data.phase && previous.roundId === data.roundId) {
        syncAction(table);
        if (!previous.connected && data.connected && data.phase === "ready" && recalledBoard(boardSession)) {
            const level = Number(recalledBoard(boardSession));
            table.surface.hidden = true;
            table.board.hidden = false;
            table.boardLevel.replaceChildren(new Option("", level));
            table.boardLevel.value = level;
            requestLeaderboard(table);
        }
        if (data.reportOpen && table.report.hidden) showReport(table);
        if (acknowledged && data.actionType === "replay" && !data.error && data.replay && !table.report.hidden) {
            openReplay(table, data.replay);
        }
        return;
    }

    if (previous?.roundId !== data.roundId) {
        clearTimeout(table.flushTimer);
        table.moves = [];
        table.movesRequest = null;
        table.moveSequence = data.recordedMoves ?? 0;
        table.draft = data.draft?.slice() ?? [];
        table.started = performance.now() - (data.elapsedMs ?? 0);
    }
    const { phase } = data;
    const homeCards = previous?.phase === "ready" && !table.surface.hidden && phase === "memorizing"
        && !reducedMotion.matches
        ? [...table.sequence.children].map(card => card.getBoundingClientRect()) : [];
    root.dataset.phase = phase;
    if (phase !== "ready") table.nicknameFeedback.textContent = "";
    if (table.dialog.open) table.dialog.close();
    if (table.replayDialog.open) table.replayDialog.close();
    table.report.hidden = true;
    table.board.hidden = true;
    table.surface.hidden = false;
    table.analysis.hidden = phase !== "ready";
    if (table.sequence.parentElement !== table.surface) {
        table.surface.querySelector(".table-actions").before(table.sequence);
    }
    const headings = { ready: "牌組", memorizing: "記住牌序", answering: "還原牌序", result: "你的牌序" };
    const heading = root.querySelector(".sequence-heading");
    heading.querySelector(".home-intro").hidden = phase !== "ready";
    heading.querySelector("h2").hidden = phase === "ready";
    heading.querySelector("h2").textContent = headings[phase];
    table.sequence.setAttribute("aria-label", headings[phase]);
    table.counter.hidden = phase !== "answering";
    table.status.textContent = "";
    table.meta.hidden = phase === "ready" || data.interrupted;
    root.querySelector(".round-name strong").textContent = data.level ?? "";
    table.trayRegion.hidden = true;
    clearTimeout(table.unlock);
    if (phase === "ready" || phase === "memorizing") {
        showMemory(table, data.cards ?? [], data.count);
        [...table.sequence.children].forEach((card, i) => {
            const before = homeCards[i];
            if (!before) return;
            const after = card.getBoundingClientRect();
            if (!after.width || !after.height) return;
            card.animate([
                { transformOrigin: "top left", transform: `translate(${before.left - after.left}px, ${before.top - after.top}px) scale(${before.width / after.width}, ${before.height / after.height})` },
                { transformOrigin: "top left", transform: "none" },
            ], { duration: 320, easing: ease });
        });
        table.readyToAnswer = false;
        if (phase === "memorizing") {
            table.unlock = setTimeout(() => {
                table.readyToAnswer = true;
                syncAction(table);
                if (previous?.phase === "result") table.primary.focus({ preventScroll: true });
            }, data.flipMs);
        }
        if (previous?.phase === "result") {
            root.closest('[data-testid="stMain"]')?.scrollTo({
                top: 0, behavior: reducedMotion.matches ? "instant" : "smooth",
            });
        }
        if (phase === "ready" && previous?.phase === "result") slideIn(table.surface, -16);
    } else if (phase === "answering") {
        table.counter.textContent = "已排 " + table.draft.length + " / " + data.count;
        void dealCards(table);
    } else {
        showResult(table);
    }
    updateClock(table);
    syncAction(table);
    if (phase === "result") {
        if (data.reportOpen) showReport(table);
        else table.dialog.showModal();
    }
    if (phase === "ready" && previous?.phase === "result") table.primary.focus({ preventScroll: true });
}
