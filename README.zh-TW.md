# Terminator Workspace

[English](README.md) | 繁體中文

Terminator Workspace 是 [Terminator](https://github.com/gnome-terminator/terminator) 終端機的工作區管理工具，提供視窗快速切換，以及工作區的儲存與還原。支援的範圍包含視窗、分頁（tab）、分割配置、tmux session、Claude Code、Antigravity CLI（`agy`）與 Codex CLI 對話，以及自訂啟動指令。

![工作模式](docs/work-zh.png)

## 功能特色

- **快速切換**：於單一清單中檢視所有執行中的視窗、分頁與窗格，點選後即切換至對應的 Terminator 視窗並取得輸入焦點。清單會標示目前選取的項目，以及 Claude Code、agy 與 Codex 的忙碌或閒置狀態。
- **工作區儲存與還原**：保存視窗名稱、分頁、分割比例與工作目錄；還原時重建 tmux 的 window 與窗格，並透過 `claude --resume`、`agy --conversation` 與 `codex resume` 接續原有的對話。
- **存檔編輯**：可直接對存檔重新命名、分割、新增或刪除項目，亦可將執行中的視窗或分頁拖曳至存檔。
- **自訂啟動指令**：每個窗格可設定多個依序執行的指令，並支援透過 SSH 於遠端主機執行。
- **自動儲存**：每 5 分鐘於背景檢查工作區，與手動存檔分開保存，作為非預期重新開機時的備援。
- **快照**：存檔變更前自動建立快照，可隨時回復至先前版本。
- **介面**：提供繁體中文與英文介面，以及五種配色。

## 系統需求

| 項目 | 需求 |
|---|---|
| 作業系統 | Linux |
| Python | 3.10 以上 |
| Terminator | 2.1 |
| 必要套件 | GTK 3、PyGObject、pycairo、configobj、dbus-python（均為 Terminator 的相依套件，通常已安裝） |
| 選用套件 | `tmux`；`gir1.2-wnck-3.0`（工作模式所需）；`gir1.2-ayatanaappindicator3-0.1`（頂端列圖示所需） |

支援 X11 與 Wayland 桌面環境。於 Wayland 使用工作模式時，Terminator 須透過 XWayland 執行，詳見[於 Wayland 使用工作模式](#於-wayland-使用工作模式)；其餘功能不受此限制。

本專案於 Ubuntu 22.04（GNOME，X11 與 Wayland）開發與測試，尚未於其他發行版驗證。Ubuntu 與 Debian 可使用下列指令安裝所有相依套件：

```bash
sudo apt install git terminator tmux python3-gi python3-gi-cairo gir1.2-gtk-3.0 python3-configobj python3-dbus gir1.2-wnck-3.0 gir1.2-ayatanaappindicator3-0.1
```

## 安裝

```bash
git clone https://github.com/icegod2/terminator-workspace.git
cd terminator-workspace
./install.sh
```

安裝程式會先檢查相依套件；若有缺少，將列出缺少的項目並中止，不會變更任何檔案。所有檔案均安裝於使用者的家目錄，不需要 `sudo` 權限。

安裝完成後，請於執行中的 Terminator **開啟新的分頁或分割窗格**以載入外掛，再執行 `tws`，或由應用程式選單啟動「Terminator Workspace」。啟動後僅於桌面頂端列顯示圖示，點選圖示即可開啟主視窗。

> **注意**：指令與應用程式捷徑直接參照此專案資料夾，安裝後請勿刪除。若變更資料夾位置，請重新執行 `./install.sh`。

### 安裝項目

| 項目 | 位置 |
|---|---|
| Terminator 外掛 | `~/.config/terminator/plugins/`，並於 Terminator 設定中啟用（原設定備份為 `config.bak.<時間>`） |
| `tws` 指令 | `~/.local/bin/` |
| 應用程式捷徑 | `~/.local/share/applications/` |
| 自動儲存排程 | `~/.config/systemd/user/tws-autosave.{service,timer}` |
| 登入時自動啟動（選用） | `~/.config/autostart/` |
| 於 Wayland 透過 XWayland 啟動 Terminator | `~/.local/bin/tws-terminator`、`~/.local/share/applications/terminator.desktop` 與 GNOME 的預設終端機設定 |

### 安裝選項

| 選項 | 說明 |
|---|---|
| `--autostart` | 登入桌面時自動啟動，僅顯示頂端列圖示，不另行詢問 |
| `--no-autostart` | 停用登入時自動啟動，不另行詢問 |
| `--plugin-only` | 僅安裝 Terminator 外掛 |
| `--uninstall` | 移除所有安裝項目，保留存檔 |

### 更新

```bash
git pull
./install.sh
```

更新後請重新啟動 Terminator Workspace。外掛的更新須重新啟動 Terminator 才會生效。

### 解除安裝

```bash
./install.sh --uninstall
```

此操作會移除上述所有安裝項目，並**保留存檔**。如需一併移除存檔，請刪除 `~/.local/state/terminator-workspace/`。

## 使用方式

### 指令

```bash
tws                          # 啟動，於背景執行，僅顯示頂端列圖示；已執行時則開啟主視窗
tws gui                      # 啟動並直接開啟主視窗
tws save                     # 儲存所有 Terminator 視窗，取代目前選取的手動存檔
tws save --name 名稱         # 另存為新的手動存檔
tws list [--name 名稱]       # 列出存檔內容與現有的手動存檔
tws restore [N…]             # 還原全部視窗，或指定編號的視窗
tws restore --dry-run        # 僅顯示將執行的動作
tws list --auto              # 列出自動儲存的內容（重新開機後為開機前的版本）
tws restore --auto           # 還原自動儲存
tws --version                # 顯示版本
```

圖形介面提供「備份模式」與「工作模式」，可由標題列左側切換，啟動時預設為備份模式。

### 工作模式

工作模式將主視窗縮為螢幕左側的窄欄，列出執行中的視窗、分頁與窗格，並將選取的 Terminator 視窗配置於右側的剩餘空間。

| 操作 | 結果 |
|---|---|
| 點選窗格 | 顯示所屬視窗，切換至對應分頁，並將輸入焦點移至該窗格 |
| 點選視窗名稱 | 顯示該視窗，維持其目前的分頁 |
| 點選背景 tmux session | 開啟新的 Terminator 視窗並連接至該 session；離開工作模式後，此視窗仍會保留 |
| 點選箭頭 | 展開或收合單一視窗（預設為收合）；清單上方的按鈕可收合或展開全部視窗 |

切換回備份模式或關閉主視窗時，曾移動的視窗會恢復原有的位置、大小與最大化狀態；由使用者自行移動的視窗則維持不變。若程式異常終止，視窗將停留於右側。

#### 於 Wayland 使用工作模式

Wayland 不允許程式移動其他程式的視窗，因此主視窗與 Terminator 須透過 XWayland 執行。安裝程式會自動完成設定：主視窗、由本程式還原的視窗，以及由應用程式選單與 `Ctrl+Alt+T` 開啟的 Terminator，均會採用此方式；於終端機內啟動的程式不受影響。於 X11 桌面則照常執行，因此可任意切換兩種桌面，無須重新安裝。

安裝前已開啟的 Terminator 須關閉所有視窗後重新開啟。由其他方式啟動時，請使用 `tws-terminator` 取代 `terminator`。

螢幕採用非整數縮放（例如 125%）時，透過 XWayland 執行的視窗文字可能較為模糊。

### 備份模式

![備份模式](docs/backup-zh.png)

左側為可編輯的手動存檔，右側為執行中的工作區（唯讀，每 2 秒更新），兩側以不同顏色區分。視窗預設為收合狀態，點選標題即可展開。

#### 管理手動存檔

- 「儲存現況」可將目前的工作區另存為新的存檔，或取代目前顯示的存檔。
- 左側上方的選單用於切換存檔，並提供重新命名與刪除功能。
- 若有視窗無法讀取（例如外掛尚未載入，或窗格處於放大狀態），`tws save` 將保留原有存檔，除非明確指定僅儲存可讀取的部分。

#### 編輯存檔

| 操作 | 結果 |
|---|---|
| 雙擊分頁或窗格 | 開啟設定視窗；按下「儲存」後立即寫入存檔 |
| 雙擊視窗名稱，或點選鉛筆圖示 | 重新命名視窗 |
| 於窗格按右鍵 | 左右分割、上下分割或刪除窗格 |
| 點選分頁列的「+」或分頁上的「✕」 | 新增或刪除分頁 |
| 點選垃圾桶圖示 | 自存檔刪除該視窗 |
| 將右側的視窗拖曳至左側 | 將該視窗加入存檔；若已存在，可選擇取代或另外新增 |
| 將右側的分頁拖曳至左側的視窗 | 將該分頁加入指定視窗；若已存在於其他視窗，可選擇移動 |

除設定視窗外，其餘變更須按下「套用編輯」才會寫入存檔，並於下次還原時生效。所有編輯僅影響存檔，不影響執行中的視窗。

#### 還原

「還原管理」用於選擇要還原的存檔與視窗，並可於還原前檢視各視窗將執行的動作。還原僅開啟新視窗，不會關閉現有視窗。

- 若 tmux session 仍存在，將直接連接；否則依存檔重建。
- 若 Claude Code、agy 或 Codex 對話已於其他位置開啟，或對話檔不存在，則僅開啟 shell。尚未送出任何訊息的對話沒有可接續的內容，同樣僅開啟 shell。
- 接續對話時不會帶入原本的啟動參數，例如 `--model`。

#### 快照

取代、編輯或刪除存檔前，系統會自動建立快照。「快照管理」可檢視快照與目前存檔的差異，並以快照取代目前存檔，或將其加為新的手動存檔。已命名的快照不會自動刪除。

#### 自訂啟動指令

- 多個指令於同一個 shell 中依序執行，因此 `cd`、`export` 與虛擬環境的啟用對後續指令均有效。
- 前一個指令結束後才會執行下一個，持續執行的指令應置於最後。
- 任一指令失敗時即停止執行，並列出尚未執行的指令。
- 設定 SSH 主機後，所有指令均於遠端執行。主機可使用 `user@server`、`~/.ssh/config` 中的名稱，或 `ssh://user@server:2222` 格式；遠端須具備 `bash` 與 `base64`。
- 儲存時會記錄前景程式供參考，但未經使用者確認，不會於還原時自動執行；SSH 連線亦不會自動重新建立。

### 頂端列圖示

![頂端列圖示](docs/tray-zh.png)

程式啟動後僅於桌面頂端列顯示圖示，不會開啟主視窗。圖示的選單可開啟主視窗、切換至執行中的視窗、儲存、還原與結束程式。由選單切換視窗時不會改變視窗的位置與大小；Wayland 的限制與工作模式相同。

關閉主視窗後，程式仍於頂端列繼續執行；如需完全結束，請選擇圖示選單的「結束」。此功能可於設定中停用，停用後關閉主視窗即結束程式。

Ubuntu 預設支援此功能，其他 GNOME 桌面須安裝 AppIndicator 擴充功能。桌面不支援或於設定中停用時，啟動後即開啟主視窗，關閉主視窗即結束程式。

### 設定

![設定](docs/settings-zh.png)

標題列右側的齒輪按鈕可設定介面語言（繁體中文、英文）與配色（Nord、Dracula、Gruvbox、Solarized Dark、Catppuccin），以及是否顯示頂端列圖示，並顯示版本資訊。變更立即生效並自動保存。首次啟動時依系統語言決定介面語言，預設配色為 Nord。

## 儲存機制

手動存檔與自動儲存使用不同的檔案，互不影響：

| | 手動存檔 | 自動儲存 |
|---|---|---|
| 寫入時機 | 儲存現況、執行 `tws save`、套用編輯或回復快照 | 每 5 分鐘於背景檢查，僅於內容變動時寫入 |
| 用途 | 長期保存的工作區設定 | 非預期重新開機時的備援 |
| 還原方式 | `tws restore [--name 名稱]` | `tws restore --auto` |
| 歷史版本 | 最近 50 份快照 | 最近 50 份快照，以及最近 10 次重新開機前的版本 |

- **變動的判定**：包含視窗、分頁、分割、名稱、工作目錄、tmux 結構，以及 Claude Code、agy 與 Codex 對話的改變；不包含視窗大小與位置、自動標題、其他執行中的程式與對話內容。
- **重新開機後**：保留開機前最後一次的自動儲存，並於主視窗上方提示是否還原。
- **暫停條件**：有視窗無法讀取時，以及還原後 2 分鐘內，不執行自動儲存。最近一次的執行結果顯示於主視窗底部及 `tws list` 的最後一行。

## 疑難排解

| 狀況 | 處理方式 |
|---|---|
| 顯示「尚未載入外掛」 | 於該 Terminator 開啟新的分頁或分割窗格。若仍無效，請於 Terminator 的「偏好設定 → 外掛」啟用 `TerminatorWorkspace`，或重新啟動 Terminator |
| 找不到 `tws` 指令 | 確認 `~/.local/bin` 已加入 `PATH`；通常重新登入後即生效 |
| 無法選擇「工作模式」 | 將游標停留於按鈕上可檢視原因。此模式需要 X11 或 XWayland，以及 `gir1.2-wnck-3.0` |
| 顯示「以 Wayland 方式執行」 | 執行 `./install.sh`，關閉該 Terminator 的所有視窗後重新開啟 |
| 工作模式未切換至選取的分頁 | 外掛版本過舊。請執行 `./install.sh --plugin-only` 並重新啟動 Terminator |
| 未執行自動儲存 | 檢視主視窗底部的執行結果，或以 `systemctl --user status tws-autosave.timer` 檢查排程狀態 |

## 安全性與隱私

- 所有資料均儲存於本機。程式本身不進行網路連線，僅使用者設定的 SSH 指令會連線至遠端主機。
- 存檔包含工作目錄、視窗名稱、Claude Code、agy 與 Codex 的對話 ID，以及自訂指令，檔案權限限制為僅擁有者可存取。
- 自訂指令以純文字儲存，**請勿於其中包含密碼或金鑰**。
- 程式不會要求或儲存 SSH 密碼。
- Terminator 外掛僅提供視窗結構與切換窗格的功能，無法用於執行指令。

## 運作原理

外掛於 Terminator 內讀取視窗結構與各終端機的 PID，並透過僅限擁有者存取的 Unix socket 提供；另一個 socket 僅接受切換窗格的請求。主程式依據 PID 與 tty 比對 tmux、Claude Code（`~/.claude/sessions`）、agy 與 Codex（行程開啟中的 `~/.gemini/antigravity-cli/presence` 與 `~/.codex/thread-writer-locks` 鎖定檔）的狀態，不解析終端機的畫面內容。

資料儲存於 `~/.local/state/terminator-workspace/`：

| 路徑 | 內容 |
|---|---|
| `current.json`、`saves/` | 手動存檔 |
| `active` | 目前選取的手動存檔 |
| `auto.json` | 自動儲存 |
| `snapshots/` | 快照 |
| `settings.json` | 語言、配色與頂端列圖示 |
| `tws.log` | 於終端機啟動時的訊息與錯誤 |
| `run/` | 還原時產生的設定與腳本；對應的 Terminator 結束後，於後續還原時清除 |

## 已知限制

- Terminator 不顯示單一分頁的名稱，因此僅有一個分頁的視窗於還原後不會顯示分頁名稱。
- 重建 tmux session 時，僅執行 Claude Code、agy、Codex 與自訂指令，不還原其他程式與捲動紀錄。自訂指令僅能設定於儲存時顯示的窗格。
- 未連接至任何視窗的 tmux session 不會納入存檔。
- 無法偵測 SSH 遠端的狀態，以及使用其他 socket（`tmux -L` 或 `-S`）的 tmux。
- Codex 0.180 起預設由共用的背景服務管理所有對話，無法得知各終端機開啟的是哪一個對話。此時僅依工作目錄判斷：該目錄只有一個 Codex，且背景服務中也只有一個該目錄的對話時才會記錄，否則顯示警告且不記錄。背景服務會保留已關閉的對話，因此在同一目錄開啟過多個 Codex 後通常無法判斷。如需準確記錄，可用 `codex --no-daemon` 啟動，或於 `~/.codex/config.toml` 的 `[features]` 加入 `daemon_auto_start = false`；後者於背景服務結束後（例如重新開機）生效，並會停用遠端控制等依賴背景服務的功能。還原時不會帶入 `--no-daemon`，因此建議採用後者。本程式不會變更 Codex 的設定。
- `~/.claude/sessions`、`~/.gemini/antigravity-cli` 與 `~/.codex` 為各程式的內部格式，可能因其版本更新而需要調整。agy 與 Codex 的支援分別以 1.6.7 與 0.180.0 版確認。
- 不儲存 shell 歷史紀錄。分割比例目前僅供檢視，新增的分割固定為各佔一半。

## 開發

### 擴充支援的程式

於 `tws/providers/` 新增 `Provider` 的子類別，並加入 `__init__.py` 的 `PROVIDERS`：

| 方法 | 用途 |
|---|---|
| `collect` | 於每次更新時讀取一次全域狀態 |
| `detect` | 判斷終端機是否正在執行該程式，並傳回要儲存的資料 |
| `icon`、`title`、`describe`、`status`、`fields` | 定義圖形介面的顯示內容與編輯欄位 |
| `validate`、`identity` | 驗證資料，並於後續儲存時識別同一項目 |
| `launch` | 產生還原時執行的指令 |

`group = "main"` 的項目在同一個終端機中僅能擇一。

### 多國語言與版本

介面文字以中文撰寫並以 `tr()` 包覆，英文對照定義於 `tws/english.py`；缺少翻譯時測試將失敗。配色定義於 `tws/theme.py` 的 `THEMES`，版本定義於 `tws/__init__.py`。

### 測試

```bash
python3 -m unittest discover tests        # 執行所有測試，約一分鐘
python3 -m unittest tests.test_tws        # 僅執行邏輯測試
python3 -m unittest tests.test_ui         # 僅執行介面測試
```

介面測試於獨立的虛擬螢幕中，以模擬的滑鼠與鍵盤事件操作圖形介面。測試僅使用虛構資料，不會影響現有的存檔、執行中的視窗與桌面操作。

介面測試需要 `xvfb` 與 `libxtst6`，未安裝時將略過。如需觀察執行過程，可安裝 `xserver-xephyr` 並執行：

```bash
TWS_TEST_VISIBLE=1 python3 -m unittest tests.test_ui
```

## 授權條款

本專案採用 [MIT 授權條款](LICENSE)。

本專案為獨立開發，與 Terminator 專案及其開發者無隸屬或合作關係。
