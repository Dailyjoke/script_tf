# Script TF V2

離線的跨品牌機器人劇本轉換工具，支援 FANUC、KUKA、ABB、Yaskawa 與 iRUBY。跨品牌草稿供審閱，不代表已通過原廠編譯或可上機。

- `main`：預設分支；`v2`：本次同步的 V2；`v1`：原 fork 基線。
- [四品牌現行狀態](reference/四品牌轉換差異與指令蒐集紀錄.md) · [草稿格式與驗收表](reference/預期格式.md)
- `script_tf/`：程式與測試；`examples/`：回歸用範例。原廠手冊、工作站檔案與本機工具不包含在本 repo。

## 快速啟動（PowerShell）

~~~powershell
Set-Location .\script_tf
uv run --no-project --python 3.11 --with-requirements .\requirements.txt -- python cli.py ui
~~~

開啟 [本機介面](http://127.0.0.1:7860)。需要模型對話時另啟動本機 Ollama；規則式編修不依賴 Ollama。

## 自動測試

從 `script_tf/` 執行：

~~~powershell
uv run --no-project --python 3.11 --with-requirements .\requirements.txt -- python -X utf8 -m pytest -q
~~~
