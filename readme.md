# Script TF V2

## V2 發布候選 · 2026-12-15 基線至 974 項回歸

本專案收集 974 項測試。未安裝 Node.js 和指定版本的 Robo Programmer 時，外部診斷整合測試會跳過 1 項。詳見[驗證方式](PROJECT_HANDOFF.md)。

基線為 `f90e21d`（615 項）。本次增加 359 項回歸，涵蓋四品牌的文字解析、草稿、診斷、編修失效與匯出防護。測試數量不代表有同等數量的控制器指令可直接執行。

| 類別 | 本版範圍 |
|---|---|
| 已支援草稿 | FANUC LS、ABB RAPID、KUKA SRC 與選填 DAT、Yaskawa INFORM。保留動作順序、來源行號及缺件。可審閱關節與直線、等待、基本數位交握、圓弧及部分 PR／偏移候選。 |
| 待映射 | 教點、姿態、工具、工作座標、I/O 接線、逼近、逾時分支與機型限制。JBI 線速度單位分來源與目標指定；未知時不猜。脈波不直接當角度。 |
| 正式匯出 | 同品牌未修改時可下載原檔。跨品牌預覽、未完成動作或缺件不可正式匯出。只有符合既有檢查且內容仍一致的結果可匯出。純等待有正例，不能推廣至含運動的程式。 |
| 未驗證 | 尚未完成各家原廠軟體載入、編譯、實際路徑、速度、接線與實機運行驗證。文字草稿不可直接部署。 |

[版本紀錄](CHANGELOG.md) · [交接與驗收](PROJECT_HANDOFF.md) · [四品牌狀態](reference/四品牌轉換差異與指令蒐集紀錄.md) · [預期格式](reference/預期格式.md)

## 快速啟動

在獨立 Python 環境進入程式目錄並安裝相依套件。

```powershell
Set-Location script_tf
python -m pip install -r requirements.txt
python cli.py ui
```

開啟 [本機介面](http://127.0.0.1:7860)。模型對話需另行啟動本機 Ollama。規則式編修與測試可離線執行。

## 測試

在 `script_tf` 目錄執行 `python -B -X utf8 -m pytest -q`。隨附的 [測試資料](script_tf/tests/fixtures/robodk/README.md) 僅供回歸。原廠文件、工作站模型、原始驗收資料夾及虛擬環境不隨版發布。
