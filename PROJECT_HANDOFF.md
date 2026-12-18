# Script TF V2 交接

## 974 項回歸的 V2 發布候選

本節為 2026-12-15 的 615 項基線之後的交接入口。[版本紀錄](CHANGELOG.md) 說明新增功能及限制。發布候選以 `f90e21d` 為直接父提交，預定同時快轉 main 與 v2，v1 維持原狀。候選建立不代表已發布。

### 驗證方式

完整執行最後一項 FANUC 外部診斷整合測試需要 Node.js 與 [Robo Programmer V5.0 的固定提交](https://github.com/criedel95/Robo-Programmer/tree/17535c749fd07297dd2812035e3e04a9e72fec8b)。單純 clone 本專案會收集 974 項，其中 1 項因外部相依性未安裝而跳過。要驗證全部 974 項，請在外層根目錄、尚未安裝該工具的環境先執行下列命令。已有安裝時先核對版本，不覆寫既有檔案。

```powershell
git clone --no-checkout https://github.com/criedel95/Robo-Programmer.git Robo-Programmer
git -C Robo-Programmer checkout --detach 17535c749fd07297dd2812035e3e04a9e72fec8b
Get-FileHash Robo-Programmer/V5.0/app.js -Algorithm SHA256
```

app.js 必須符合 `b315a8eb43390b60da15899efc047acc28727dabc0b4fdbd8de71eca8d5617ed`，並可從 PATH 呼叫 node。外部靜態診斷不能取代原廠驗證，也不授予匯出資格。

使用 Python 3.11 以上的獨立環境，在外層根目錄執行以下命令。測試不要求安裝 Ollama、原廠軟體或 RoboDK。

```powershell
Set-Location script_tf
python -m pip install -r requirements.txt
$env:GRADIO_ANALYTICS_ENABLED = 'False'
python -B -X utf8 -m pytest -q
```

驗收基準為 974 項，含原檔下載、純等待正例、缺件阻擋、PR、偏移、圓弧、I/O、工具與速度。若出現缺檔，先核對版本及檔案清單，不能以略過測試代替。未轉出動作不得回報完成。更換來源、品牌、附檔或單位後，不沿用舊的驗證資格。

### 證據與限制

- 發布倉庫的 tests 使用隨版文字 fixtures，保留欄位、物理行號與反例。測試中的速度、點位與 I/O 只供離線回歸。
- 原始 RoboDK 驗收另列。P03～P10 每組四品牌各往另外三家共 96 路，另有 96 組明示單位對照。原工作目錄曾驗證 32 份同品牌主檔逐位元一致及 69 份程式雜湊。這些是原始來源的外部紀錄，不計入新 clone 的 pytest 數字。
- GP12 的 P08_ORG 是直角基準，CAR 和 2CA 的首點相對基準偏差約 1188 mm。只有明示同機構、同基準和相對應教點後才可比較。不得從單檔推定根因或修正量。
- 仍需現場提供控制器版本、工具與工作座標校正、接線表、脈波當量及實際單位。各家原廠載入、編譯和上機均未完成，不能以測試通過作為試車授權。
