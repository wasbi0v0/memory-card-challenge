# 記憶牌挑戰

W10 Redis 個人小專題。一款用 Python 和 Streamlit 製作的記憶遊戲，從 5 張牌開始，每過一關就多 1 張。Redis 負責保存對局、統計排牌操作、提供回放和分關排名。

**[開啟雲端遊戲](https://memory-card-w10.streamlit.app/)**

## 玩法

1. 在首頁按「翻牌開始」，記住牌的順序，再按「開始作答」。
2. 點選或拖曳牌卡來排列答案。點已排好的牌可以移除，也能拖曳調整順序。排滿後按「送出」。
3. 過關可進入下一關，成績也會登記到該關排行榜。答錯會結束挑戰，可以打開「本局紀錄」查看各關的步數、用時、結果和牌序對照。點步數旁的「回放」可以逐步看操作。

每關從翻牌完成計時到送出。選牌、移除和重排各算一步。作答或記牌途中重新整理會中止當局，已同步的步數仍可查看。排行榜按用時由短到長列出各關最快的 10 筆過關成績，每位玩家每關只留最快的一筆。

暱稱是選填。網站用瀏覽器儲存的玩家編號辨識成績，同一個瀏覽器開同一網址的新分頁仍是同一位玩家。換瀏覽器或清除網站資料會產生新編號。

## Redis 用途

| Redis 功能 | 在遊戲中負責的工作 | 指令 |
| --- | --- | --- |
| Hash | 保存對局狀態、已送出的關卡結果與玩家暱稱。 | `HSET`、`HGETALL`、`HMGET` |
| String | 保存分頁目前對應的對局編號，讓重新整理能判斷上一局停在哪裡。 | `SET`、`GET` |
| Sorted Set | 各關各有一張榜。用玩家編號當成員、毫秒當分數，只有更快的成績會更新，讀取時取前 10 名。 | `ZADD LT`、`ZRANGE` |
| Stream | 依序保存選牌、移除、重排、送出等事件。步數與回放從相同的操作事件取得。 | `XADD`、`XRANGE` |
| Transaction | 檢查對局狀態是否被其他請求更新，避免同一關重複結算。把對局、送出事件和過關成績放在同一個交易寫入。 | `WATCH`、`MULTI`、`EXEC` |
| Pipeline | 開啟「本局紀錄」時，把多關的 `XRANGE` 一起送出，讀回事件後逐關計算步數。 | 批次 `XRANGE` |

例如玩家先放錯一張、移除後再把 5 張牌排好，步數會是 7。第一關答對時會寫入第一關的 Sorted Set。第二關答錯仍有步數、用時與回放，該關則不會新增排名。相關程式在 [Redis 資料存取](memory_game/redis_game.py) 和 [Streamlit 進入點](app.py)。

## 資料夾結構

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

測試包含逐關加牌、過關與失敗判定、最快成績更新、前 10 名、重複送出、中止及回放事件順序。沒有設定 `MEMORY_GAME_REDIS_TEST_URL` 時，只會執行不需連資料庫的測試。

## 雲端部署

公開網站由 Streamlit Community Cloud 執行。部署來源是此儲存庫的 `main` 分支，進入點是 `app.py`。目前雲端執行環境為 Python 3.14，本機測試使用 Python 3.13。雲端採用 Redis 相容的 Aiven Valkey，與本機 Redis 的排行榜及對局分開保存。

部署時，把雲端資料庫的 `rediss://` 連線字串填到 Streamlit Secrets 的 `MEMORY_CARD_REDIS_URL`。含密碼的連線字串只放在 Secrets。Community Cloud 閒置後可能休眠，重新開啟時依網頁提示喚醒即可。
