# LTSER Lyudao

## Development開發

### Docker環境

1. 安裝Docker與docker compose
Docker 最好更新到24版之後，預設會有`docker compose`指令，而不是舊版的script: `docker-compose`。新版的執行docker也會需要用sudo權限。

2. Build docker images

```
sudo docker compose build
```

不用特別指定設定檔，預設會讀`compose.yml`跟`compose.override.yml`2個檔案。


3. 啟動 docker compose

```
sudo docker compose up
```

Notice:

- Django 預設使用port 8000
- 如果需要在開發端安裝管理資料庫的網頁界面(adminer.php)，就可以把`compose.override.yml`裡的adminer拿掉註解。
- 會自動產生一個`ltser-lyudao-volumes`目錄，放置跟docker volumes的對應，之後static活pgdata的檔案也可以設定在這邊比較方便備份


#### Database Schema Migration

改了Database Schema (通常是models.py)，需要做migration。

Docker compose跑起來後，執行以下：

```
sudo docker compose exec app bash
```

進入Django docker的環境，然後執行

```
python manage.py makemigrations
```

產生migration檔案後，就可以`exit`退出，回到開發主機環境。

重新啟動，執行`docker compose down`，`docker compose up`，entrypoint.sh會自動跑`migrate`。

## Deployment部署

目前放在AWS EC2上，https已經用certbot跟`init-letsencrypt.sh`處理好，之後會自動更新。

開啟只要執行:

```
sudo docker compose -f compose.yml -f compose.prod.yml up -d
```


還沒設定自動部署(branch有更動的話會自動部署到EC2)，目前都是手動到AWS EC2 去更新跟重新 docker restart，之後可以考慮使用bitbucket的pipeline。
### 前端程式

已透過Nginx把`/`的連線導到`frontend`目錄，所以前端執行`yarn build`後的build目錄就直接複製到`ltser-lyudao-volumes/frontend`目錄即可。

## 資料庫

增加一個`ltserLyudao/initdb`目錄，可以把dump出來的xxx.sql.gz檔放在這個目錄裡，如果資料庫是空的就會自動import這個匯出檔。

如果要清空資料庫，可以執行：

```
sudo docker volume rm postgres_data
```

正式站沒有對外開DB port (5432)，所以如果要從csv匯入postgres的話就要到正式站進去docker環境去處理

```
sudo docker compose -f compose.yml -f compse.prod.yml exec db bash
```

## Notice

- django後端的static url跟前端的static url會衝突，剛好目前沒用到django的static，所以目前nginx是設定`/stati/admin`才會指向volumes的static folder。

## 產業狀態（村別店家數）

前台入口：社會觀測 → 社會經濟資料 → 土地與海域利用 → 產業狀態，
路徑為 `/site-data/social-observation/socioeconomic-data/businesses`。
三個村別共用一張長條圖，可選擇單年或比較兩年。

部署時在 Django 環境執行 `python manage.py migrate`，套用 `api` 的
`0133_business_statistics`、`0134_seed_business_statistics`。初始資料取自
`2024.xlsx` 的 3 村 × 5 類別，2024 年預設發布。種子 migration 重跑不會覆蓋後台修訂。

在 Django admin 的「產業狀態年度調查」新增年度（西元年），於下方「村別店家數」
逐筆填入村別、產業類別及店家數，確認後勾選「發布」。新增年度預設為草稿。
數值 0 表示沒有店家；尚未調查的項目不新增紀錄，前台會顯示無資料。
「產業狀態類別」可調整名稱、英文名稱與排序。維護者需具有這兩個模型及
「村別店家數」的對應 Django admin 權限。

公開唯讀 API：`GET /api/social_economy/businesses`，僅回傳已發布年度的村別統計。
標題旁「查看資料集與研究方法」連到 https://data.depositar.io/dataset/businesses 。

驗證：在已配置專案測試資料庫的 Django 環境執行
`python manage.py test api.test_businesses`；前端執行
`CI=true npm test -- --watchAll=false --runInBand --runTestsByPath src/components/SiteData/SocialEconomyData/Page/Businesses.test.tsx`。

## 氣象觀測即時資料（LI-COR）

入口：環境觀測 → 陸域與海域環境觀測 → 氣象觀測即時資料，
網址 `/site-data/environmental-observation/weather-realtime`。
原 `/site-data/environmental-observation/weather` 改名為「氣象觀測歷史資料」，
原有資料樓／depositar 更新流程維持不變。即時功能不新增資料表或 migration。

在 `ltserLyudao/.env` 設定 `LICOR_API_TOKEN`（勿提交實際 Token）。
Compose 已將此變數傳給 `app`，變更後在 `ltserLyudao` 目錄執行
`docker compose up -d --force-recreate app`，使容器載入新設定。
非 Docker 環境則設定同名環境變數並重新啟動 Django。

公開 API：`GET /api/data/weather-realtime/?station=22545218`。
`22545218` 為南側氣象站、`22545217` 為北側氣象站；預設南側。
Token 只由 Django 傳給 LI-COR，不會回傳前端。

取得方式與需求方 notebook 一致：使用 UTC 查最近 2 小時，分別挑選各感測器、
量測項目及資料類型的最新有效 CURRENT 讀值。顯示九項既有氣象量測，不顯示
電池及露點；氣壓 mbar 等值標示為 hPa，PAR 保留來源 uE，降雨不推定為日累積。
截斷回應會分割查詢區間，最多 8 次、共用 60 秒時間預算；無法取得完整回應時
顯示更新失敗，不將不完整結果當成最新讀值。

前台每 5 分鐘更新，後端依測站共用 5 分鐘快取並避免同時重複查詢。
預期上傳間隔 30 分鐘，讀值超過 60 分鐘標為延遲；觀測時間以台灣時間顯示。
每項讀值保留自身的觀測時間，缺值不填 0。上游失敗或最近 2 小時無資料時，
若仍有 24 小時內保存的上次成功快取，會帶原觀測時間回傳並標記更新狀態；
這只是快取保留期間，不會自動將 LI-COR 查詢區間擴大至 24 小時。

驗證：`python manage.py test api.test_weather_realtime`。
測試回應取自需求方提供的 63 筆北側氣象站資料，存於
`api/test_data/licor_weather.json`；測試使用 mock，不需 Token，也不連線外部 API。
前端驗證：
`CI=true npm test -- --watchAll=false --runInBand --runTestsByPath src/components/SiteData/WeatherRealtime.test.tsx`。

## 浮標即時資料設備更新（2026-12-15）

即時測站對應：

| 既有資料代碼 | 現行 site | 名稱 | Device ID |
| --- | --- | --- | --- |
| GG | A6S01 | 北側公館浮標 | 5378 |
| GW | A6S02 | 南側龜灣浮標 | 5084 |

`GET /api/data/buoy-realtime/?locationID=GG` 及 `locationID=A6S01` 皆查北側；
`locationID=GW` 及 `locationID=A6S02` 皆查南側。即時測站清單獨立提供，
歷史資料庫仍保留 GG/GW，不需修改歷史資料或執行 migration。

舊設備 3964/3965 的 100xxx 測項 ID 已停用。南北兩站皆依需求方提供的測項
清單各選取 31 個 ID（11 個資訊卡欄位、10 層共 20 個 E/N 分量），定義於
`api/utils/wqdata_api.py` 的 `NORTH_PARAMETER_NAMES`、`SOUTH_PARAMETER_NAMES`。
北側使用 141xxx 測項，南側使用 134xxx 測項；兩站各自以 ID 對應固定名稱，
改變顯示名稱不影響既有資訊卡。

上游回傳使用 `data` 清單；需求方提供的 `parameters` 是測項中繼資料清單，
不應直接當成最新量測值。兩站中繼資料分別另存於
`api/test_data/buoy_a6s01_parameters.json`、`api/test_data/buoy_a6s02_parameters.json`
供對應驗證。北側附件僅缺外層物件結尾，測試檔補齊 JSON 結構，保留全部 137 個測項。

`WQDATA_API_KEY` 仍由後端環境載入；依需求方確認，實際認證測試須在授權網域
的正式環境執行。程式不新增 Origin/Referer 等認證標頭。
缺少金鑰回傳 503，上游認證失敗或無效回應回傳 502，逾時回傳 504；
前端結束載入並顯示共用錯誤提示。無效站碼回傳 400，無資料回傳空的 200。

唯讀確認正式站 API：

```bash
curl -sS --max-time 30 'https://ltsertwlyudao.org/api/data/buoy-realtime/?locationID=A6S01'
curl -sS --max-time 30 'https://ltsertwlyudao.org/api/data/buoy-realtime/?locationID=A6S02'
```

測試：`python manage.py test api.test_buoy_realtime`。測試使用模擬回應，
不需上游金鑰，不修改資料庫；正式站還需檢查回應的觀測時間是否持續更新。
