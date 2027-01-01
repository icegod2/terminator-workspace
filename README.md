# Workspace Dashboard

檢視、編輯、儲存與還原 Terminator 工作區的 GTK 桌面程式：視窗名稱、tab 名稱、分割方式、tmux session、Claude Code session，以及自訂啟動指令。

## 安裝

需要 Terminator 2.1、Python 3.10、GTK 3（`python3-gi`）、`python3-configobj`、`python3-dbus`；tmux 可選。

```bash
./install.sh
```

安裝內容：

- Terminator 外掛 → `~/.config/terminator/plugins/`，並在 Terminator 設定的 `enabled_plugins` 啟用（原設定先備份成 `config.bak.<時間>`）
- `wsdash` 指令 → `~/.local/bin/`
- 應用程式選單的「Workspace Dashboard」
- 自動儲存排程 → `~/.config/systemd/user/wsdash-autosave.{service,timer}`

執行中的 Terminator 開一個新分頁或分割後，外掛就會啟動。若 dashboard 仍顯示「尚未載入外掛」，請到 Terminator 的「偏好設定 → 外掛」勾選 `WorkspaceDashboard`，或重新開啟 Terminator。更新外掛後需要重新開啟 Terminator。

移除：執行 `systemctl --user disable --now wsdash-autosave.timer`，取消勾選外掛，刪除上述檔案與 `~/.local/state/workspace-dashboard/`。

## 使用

```bash
wsdash                       # 開啟 dashboard
wsdash save [--partial]      # 儲存所有 Terminator 視窗，可綁定快捷鍵
wsdash list                  # 列出存檔內容
wsdash restore [N…]          # 開啟全部或指定編號的視窗
wsdash restore --dry-run     # 只顯示會做什麼
wsdash autosave [--resume]   # 由排程執行；--resume 略過還原，恢復自動儲存
```

- **左側**是上次存檔，點窗格即可編輯。按「套用編輯」才寫入，下次還原時生效。
- **右側**是執行中的狀態，唯讀，每 2 秒更新。
- **還原**只會開新視窗，不會關閉現有視窗。tmux session 存在就接回；Claude 對話若已在別處開啟或對話檔不存在，只開 shell。
- **快照**在每次儲存、編輯、回復前自動建立。未命名的保留最近 50 份，命名的不會自動刪除。
- **自訂指令**只會來自你輸入或按下按鈕採用的內容。儲存時會記下前景程式供參考，但不會自動重跑。

有視窗讀不到時（例如外掛未載入、窗格放大中），`save` 不會動原本的存檔，除非明確選擇只存一部分。

## 自動儲存與重開機

每 5 分鐘檢查一次，工作區有變動才儲存：視窗、tab、分割、名稱、目錄、tmux 結構或 Claude session 改變。視窗大小與位置、自動標題、執行中的其他程式、對話內容都不算變動。

重開機後登入，執行 `wsdash restore`（或按「還原…」）即可。tmux session 會連同 window、分割、目錄與各窗格的 Claude 對話一起重建。

自動儲存會在下列情況暫停，直到還原、手動儲存或選擇恢復：

- **重開機後**：前一次開機的存檔先保留成「重開機前」快照（最近 10 份），而且不會被自動覆蓋。
- **編輯過或從快照回復的存檔**：內容和執行中的視窗不同時。只改名稱或自訂指令不會暫停。

有視窗讀不到時該次不會儲存。`wsdash list` 最後一行會顯示上次自動儲存的結果。還原後的 2 分鐘內也不會自動儲存。

最多可能漏掉重開機前 5 分鐘的變動；要重開機前可先執行 `wsdash save`。若在重開機前逐一關閉視窗，自動儲存可能只記到剩下的視窗，請從快照回復較早的版本。

## 運作方式

外掛在 Terminator 內讀取視窗結構與每個終端機的 PID，經由私有的 Unix socket 提供；它不接受任何指令。之後以 PID 與 tty 對應 tmux 及 Claude Code（`~/.claude/sessions`），不從畫面文字猜測。

資料在 `~/.local/state/workspace-dashboard/`，只有自己可讀取：`current.json`、`snapshots/`、`run/`（還原時產生的設定與腳本，Terminator 結束後會清掉）。

## 支援其他程式

在 `wsdash/providers/` 新增一個 `Provider` 子類別，並加入 `__init__.py` 的 `PROVIDERS`：

| 方法 | 用途 |
|---|---|
| `collect` | 每次更新時讀取一次全域狀態 |
| `detect` | 判斷某個終端機是否在執行這個程式，回傳要儲存的資料 |
| `describe`、`status`、`fields` | dashboard 的顯示與編輯欄位 |
| `validate`、`identity` | 檢查資料；下次儲存時辨識同一項目 |
| `launch` | 還原時執行的指令 |

`group = "main"` 的項目在同一個終端機內只能擇一。

## 限制

- Terminator 不會顯示單一 tab 的名稱，所以只有一個 tab 的視窗還原後看不到 tab 名稱。
- 重建 tmux 時，Claude 與自訂指令以外的程式不會重新執行，捲動紀錄也不會回來。自訂指令只能設定在存檔時顯示的那個窗格。
- 沒有視窗連著的背景 tmux session 不會儲存。
- 看不到 ssh 遠端，以及使用其他 socket（`tmux -L`／`-S`）的 tmux。
- `~/.claude/sessions` 是 Claude Code 的內部格式，改版後可能需要調整。
- 不儲存 shell 歷史；分割與窗格位置目前只能檢視。

## 測試

```bash
python3 -m unittest discover tests
```
