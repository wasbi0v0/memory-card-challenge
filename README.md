# 記憶牌挑戰

W10 Redis 個人小專題。一款用 Python 和 Streamlit 製作的記憶遊戲，從 5 張牌開始，每過一關就多 1 張。Redis 保存對局與排牌事件，維護分關排名，並提供榜單更新和個人錯位統計。

**[開啟雲端遊戲](https://memory-card-w10.streamlit.app/)**

## 玩法

1. 在首頁按「翻牌開始」，記住牌的順序，再按「開始作答」。
2. 點選或拖曳牌卡來排列答案。點已排好的牌可以移除，也能拖曳調整順序。排滿後按「送出」。
3. 過關可進入下一關，成績也會登記到該關排行榜。答錯會結束挑戰，可以打開「本局紀錄」查看各關的步數、用時、結果和牌序對照。點步數旁的「回放」可以逐步看操作。

每關從翻牌完成計時到送出。選牌、移除和重排各算一步。作答或記牌途中重新整理會中止當局，已同步的步數仍可查看。

## 排行榜與自我分析

暱稱是選填。網站用瀏覽器儲存的玩家編號辨識成績。同一個瀏覽器開同一網址的新分頁仍是同一位玩家，換瀏覽器或清除網站資料會產生新編號。

- 「分關榜單」顯示各關最快的 10 筆過關成績，每位玩家每關只留最快的一筆。榜單開啟時每秒檢查成績事件與暱稱版本。改名或清除暱稱會同步到正在觀看的榜單，名次和用時維持原值。短暫斷線後會接續讀取事件，超過事件保留範圍時直接載入最新榜單。
- 「我的各關最佳成績」一次列出已過關的最快用時及個人順位，包含前十名以外的名次。
- 首頁「自我分析」按牌數顯示全對次數與最常從哪格開始排錯。若正確順序是 `A B C D E`，送出 `A C D E B`，這次只為第 2 格加一次。重新整理中止的關卡不計入統計。

每位玩家的首個錯位統計存於 `memory-card:first-error:<玩家ID>`。欄位 `attempts:5` 是 5 張牌的作答次數，`first:5:2` 是首個錯位發生在第 2 格的次數。

### Redis Key 對照

| Key | 類型 | 內容 |
| --- | --- | --- |
| `memory-card:tab:<分頁ID>` | String | 分頁目前的對局 ID |
| `memory-card:run:<對局ID>` | Hash | 對局進度與結果 |
| `memory-card:run:<對局ID>:replay:<關卡>` | Stream | 該關的操作與送出紀錄 |
| `memory-card:rank:<關卡>` | Sorted Set | 該關每位玩家的最快通關毫秒數 |
| `memory-card:rank:<關卡>:events` | Stream | 該關新增或刷新的最佳成績 |
| `memory-card:names` | Hash | 玩家 ID 與暱稱 |
| `memory-card:names:version` | String | 暱稱更新次數 |
| `memory-card:first-error:<玩家ID>` | Hash | 該玩家依牌數累積的首次排錯位置 |

## Redis 用途

| Redis 功能 | 在遊戲中負責的工作 | 指令 |
| --- | --- | --- |
| Hash | 保存對局狀態、關卡結果、暱稱與依牌數累計的首個錯位次數。 | `HSET`、`HGETALL`、`HMGET`、`HINCRBY` |
| String | 保存分頁對應的對局編號與暱稱版本。 | `SET`、`GET`、`INCR` |
| Sorted Set | 每關各留玩家最快成績。公開榜單可取前十，個人成績可直接讀自己的順位與用時。 | `ZADD LT CH`、`ZRANGE`、`ZRANK WITHSCORE` |
| Stream | 排牌事件供計步和回放。榜單變動事件讓其他分頁更新榜單及重連補讀。 | `XADD`、`XRANGE`、`XREAD` |
| Transaction | 同一關只結算一次，將結果、送出事件、自我分析和符合條件的榜單變動一併處理。 | `WATCH`、`MULTI`、`EXEC` |
| Pipeline | 一次查多關的個人名次或本局各關的操作事件，並將榜單成績事件與暱稱版本一起讀取。 | 批次 `ZRANK WITHSCORE`、`XRANGE`、`XREAD`、`GET` |
| Lua | 成績首次上榜或刷新最快用時時，才寫入榜單變動事件。暱稱有變更時，同步更新暱稱版本。 | `EVAL` |

例如玩家先放錯一張、移除後再把 5 張牌排好，步數會是 7。第一關答對時會寫入第一關的 Sorted Set。第二關答錯仍有步數、用時與回放，該關則不會新增排名。相關程式在 [Redis 資料存取](memory_game/redis_game.py) 和 [Streamlit 進入點](app.py)。

## 專題結構

```text
app.py             Streamlit 進入點，接收操作並傳回畫面資料
assets/            牌桌、排行榜、對局紀錄的 HTML、JavaScript 和 CSS
memory_game/       牌組、計分規則與 Redis 資料存取
tests/             遊戲規則、牌組和真實 Redis 整合測試
.streamlit/        Streamlit 深色主題設定
requirements.txt   Python 套件版本
```

## 本機啟動

使用 Python 3.13 和 Docker。以下指令以 Windows PowerShell 為例，請從包含 `app.py` 的資料夾執行。

第一次啟動 Redis 時執行下列指令。已在 W10 工作區用 `docker compose up -d --wait redis` 啟動 `6385` 的人，可以直接使用該服務。之前有建過獨立容器時，可以用 `docker start memory-card-redis` 重新啟動。

```powershell
docker run -d --name memory-card-redis -p 127.0.0.1:6385:6379 -v memory-card-redis-data:/data redis:8.2-alpine redis-server --appendonly yes
```

建立 Python 環境、安裝套件並啟動遊戲。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1 --server.port 8511
```

在瀏覽器開啟 [本機遊戲](http://127.0.0.1:8511/)。預設使用 `redis://127.0.0.1:6385/0`，要連接其他 Redis 時，設定 `MEMORY_CARD_REDIS_URL` 再啟動。

## 測試

從本資料夾執行以下指令。這會使用本機 Redis 的第 1 號資料庫。每個 Redis 測試都使用獨立的鍵前綴，測完會清理該次測試的資料。

```powershell
$env:MEMORY_GAME_REDIS_TEST_URL = 'redis://127.0.0.1:6385/1'
.\.venv\Scripts\python.exe -B -m unittest discover -v
```

測試涵蓋逐關加牌、過關與失敗判定、本局步數與回放、重複送出、分關最佳成績、名次及暱稱同步的資料更新。首個錯位測試包含後面多張牌接連錯位的情況。沒有設定 `MEMORY_GAME_REDIS_TEST_URL` 時，只會執行不需連資料庫的測試。

## 雲端部署

公開網站部署在 Streamlit Community Cloud，來源是 `wasbi0v0/memory-card-challenge` 的 `main` 分支，進入點是根目錄的 `app.py`。雲端部署使用 Python 3.14 與 Redis 相容的 Aiven Valkey。本機測試使用 Python 3.13，排行榜和對局資料各自保存。

資料庫連線由 Streamlit Secrets 的 `MEMORY_CARD_REDIS_URL` 提供，使用 `rediss://` 加密連線。GitHub 收到 `main` 的更新後，Community Cloud 會同步新版。更新後可開啟首頁和排行榜確認資料庫可用。如果頁面還留著舊程式的狀態，可到管理介面重新啟動應用程式。 [Streamlit 部署管理說明](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app)
