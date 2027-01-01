# Terminator Workspace

[English](README.md) | 繁體中文

在同一個地方操作許多 [Terminator](https://github.com/gnome-terminator/terminator) 視窗。從清單點選視窗、tab 或窗格就能直接使用，不必在長得很像的視窗之間來回找。整個工作區，包括分割、tmux session、Claude Code 對話與啟動指令，也可以儲存起來，重開機後一次還原。

![工作模式](docs/work-zh.png)

- **快速切換**：清單固定在左邊，點一下，真正的 Terminator 視窗就出現在旁邊，並切到正確的 tab 與窗格，可以直接打字。選取的項目會標示出來，隨時知道自己在哪裡；清單也會顯示哪個 Claude 忙碌或閒置
- **儲存與還原**：視窗名稱、tab、分割比例、目錄；tmux 會連同 window 與窗格重建，Claude Code 會用 `claude --resume` 接回原本的對話
- **直接編輯存檔**：改名、分割、新增或刪除，也可以把執行中的視窗拖進存檔
- **自訂啟動指令**：每個窗格可依序執行多個指令，也可先用 SSH 連到遠端
- **自動儲存**：每 5 分鐘在背景檢查一次，和手動存檔分開，非預期重開機時也有備援
- **快照**：每次變更前自動留一份，可隨時回復
- 中文與英文介面，五種配色

## 需求

- Linux，Python 3.10 以上，Terminator 2.1
- GTK 3、PyGObject、pycairo、configobj、dbus-python：Terminator 本身就需要，通常已經有了
- 可選：`tmux`；工作模式需要 X11 桌面與 `gir1.2-wnck-3.0`。在 Wayland 下不能使用工作模式

在 Ubuntu 22.04（GNOME、X11）上開發與測試，其他發行版沒有測試過。Ubuntu／Debian 可一次裝齊：

```bash
sudo apt install git terminator tmux python3-gi python3-gi-cairo gir1.2-gtk-3.0 python3-configobj python3-dbus gir1.2-wnck-3.0
```

## 安裝

```bash
git clone https://github.com/icegod2/terminator-workspace.git
cd terminator-workspace
./install.sh
```

不需要 `sudo`，全部裝在你的家目錄。會先檢查相依套件，缺少時列出名稱，不會裝到一半。指令與捷徑直接使用這個資料夾，所以安裝後請保留它；搬動過就再執行一次 `./install.sh`。

裝好後，在執行中的 Terminator **開一個新分頁或分割**，外掛就會啟動，再執行 `tws` 或從應用程式選單開啟「Terminator Workspace」。

安裝內容：

| 項目 | 位置 |
|---|---|
| Terminator 外掛 | `~/.config/terminator/plugins/`，並在 Terminator 設定中啟用（原設定先備份成 `config.bak.<時間>`） |
| `tws` 指令 | `~/.local/bin/` |
| 應用程式捷徑 | `~/.local/share/applications/` |
| 自動儲存排程 | `~/.config/systemd/user/tws-autosave.{service,timer}` |
| 登入時自動開啟（可選） | `~/.config/autostart/`，安裝時會詢問，也可用 `--autostart` 或 `--no-autostart` 指定 |

### 更新

```bash
git pull
./install.sh
```

然後重新開啟 dashboard；Terminator 也要重新開啟，才會使用新版外掛。

### 移除

```bash
./install.sh --uninstall
```

會移除上表的所有項目，**保留你的存檔**。也不需要存檔時，再刪除 `~/.local/state/terminator-workspace/`。

## 使用

```bash
tws                          # 開啟 dashboard
tws save                     # 儲存所有 Terminator 視窗，取代目前選取的手動存檔，可綁定快捷鍵
tws save --name 名稱         # 存成新的一份
tws list [--name 名稱]       # 列出存檔內容，以及有哪些手動存檔
tws restore [N…]             # 開啟全部或指定編號的視窗
tws restore --dry-run        # 只顯示會做什麼
tws list --auto              # 自動儲存的內容；重開機後為重開機前的那份
tws restore --auto           # 還原自動儲存
```

標題列左邊可切換兩種模式，每次啟動都是備份模式。備份模式下方有一行按鈕：儲存現況、還原管理、快照管理，以及復原與套用編輯。

### 工作模式

dashboard 縮成螢幕左側的窄欄，列出執行中的視窗、tab 與窗格，以及 Claude 忙碌或閒置。

- **點窗格**：真正的 Terminator 視窗移到右邊填滿剩餘空間，並切到該 tab、聚焦該窗格，可以直接打字。點視窗名稱則保留目前的 tab。點箭頭可收合一個視窗，清單上方可全部收合或展開。
- **背景 tmux**：沒有開在任何視窗裡的 session。點選會開一個新的 Terminator 視窗接上，離開工作模式後視窗仍會保留。
- **切回備份模式或關閉 dashboard**：移動過的視窗回到原本的位置、大小與最大化狀態；你自己移走的不會再動。
- 從其他程式點回 dashboard 時，右邊的視窗會一起回到前面。

dashboard 若異常結束，視窗會留在右邊。

### 備份模式

![備份模式](docs/backup-zh.png)

左右兩側的顏色不同：左邊是可編輯的存檔，右邊是唯讀的執行中（預設的 Nord 為灰綠與冰藍）。

- **手動存檔**可以有多份。按「儲存現況」時可命名並存成新的一份，或取代目前顯示的那份。左側上方的選單可切換要顯示、編輯與還原哪一份，旁邊可改名或刪除；刪除前會留一份快照。還原視窗的選單裡也能直接選其他份。
- **左側**是選取的手動存檔，雙擊 tab 或窗格即可編輯。左右兩側的視窗預設都是收合的；點視窗標題可收合或展開，欄位上方可全部收合或展開。雙擊視窗名稱或點右邊的鉛筆可修改視窗名稱，編輯的小視窗可修改 tab 名稱與所有設定，按「儲存」就直接寫入存檔。在窗格上按右鍵可左右或上下分割，或刪除窗格（由旁邊的窗格補滿）。tab 列右邊的「+」可新增 tab，tab 上的「✕」可刪除該 tab（只剩一個 tab 時會刪除整個視窗）；垃圾桶可從存檔刪除該視窗。直接在畫面上改名、分割窗格、新增或刪除 tab、刪除視窗，則要按「套用編輯」才寫入。都在下次還原時生效。
- **右側**是執行中的狀態，唯讀，每 2 秒更新。把視窗（標題或窗格）拖到左側，可只把這個視窗加入手動存檔；存檔裡已有同一個視窗時，會詢問要取代還是另外新增。拖 tab 的名稱到左側某個視窗上，可只加入這個 tab；存檔的其他視窗已有它時，可選擇移過來。目標在畫面外時，拖到欄位上下邊緣停著就會捲動。按「套用編輯」才寫入。
- **還原**只會開新視窗，不會關閉現有視窗。還原視窗裡點一下可選取或取消，也可用「全選」「全消」；每個視窗預設收合，點兩下或按箭頭可展開細目，有注意事項的會標出 ⚠ 與數量。tmux session 存在就接回；Claude 對話若已在別處開啟或對話檔不存在，只開 shell。
- **快照**在每次取代、編輯、刪除存檔前自動建立。可用快照取代目前的存檔，或加為新的手動存檔。命名的不會自動刪除。
- **自訂指令**可以有多個，還原時在同一個 shell 依序執行，所以 `cd`、`export`、啟用 venv 對後面的指令有效，完成後停在該 shell。前一個結束才會執行下一個，不會自己結束的指令請放最後；有指令失敗就停止並顯示哪些沒有執行。
- **SSH**：填了主機，指令就全部在遠端執行，完成後留在遠端；不填指令則只連線。可填 `user@server`、`~/.ssh/config` 裡的名稱或 `ssh://user@server:2222`。不儲存密碼，需要時 ssh 會在該窗格詢問。遠端需有 `bash` 與 `base64`。
- 自訂指令只會來自你輸入或按下按鈕採用的內容。儲存時會記下前景程式供參考，但不會自動重跑，ssh 也不會自動重連。

有視窗讀不到時（例如外掛未載入、窗格放大中），`save` 不會動原本的存檔，除非明確選擇只存一部分。

### 設定

![設定](docs/settings-zh.png)

標題列右邊的齒輪可選擇語言（中文、英文）與配色（預設 Nord，另有 Dracula、Gruvbox、Solarized Dark、Catppuccin），點選後立即生效並記住。第一次開啟時依系統語言決定；也可查看版本，或執行 `tws --version`。語言也適用於 `tws` 指令的訊息。

## 手動存檔與自動儲存

兩者是不同的檔案，互不影響：

| | 手動存檔 | 自動儲存 |
|---|---|---|
| 何時寫入 | 按「儲存現況」、執行 `tws save`、套用編輯、從快照回復 | 每 5 分鐘在背景檢查，有變動才寫入 |
| 用途 | dashboard 左側顯示的正本，會一直保留 | 非預期重開機時的備援 |
| 還原 | `tws restore [--name 名稱]` | `tws restore --auto` |
| 歷史 | 最近 50 份快照 | 另外計算的最近 50 份快照，以及最近 10 次重開機前的版本 |

自動儲存認定的變動：視窗、tab、分割、名稱、目錄、tmux 結構或 Claude session 改變。視窗大小與位置、自動標題、執行中的其他程式、對話內容都不算。

重開機後，前一次開機最後的自動儲存會先另外保留，dashboard 上方會提示是否還原。tmux session 會連同 window、分割、目錄與各窗格的 Claude 對話一起重建。

有視窗讀不到時，以及還原後的 2 分鐘內，不會自動儲存。dashboard 最下方與 `tws list` 最後一行會顯示上次自動儲存的結果。

## 常見問題

- **顯示「尚未載入外掛」**：在該 Terminator 開一個新分頁或分割。仍無效時，到 Terminator 的「偏好設定 → 外掛」勾選 `TerminatorWorkspace`，或重新開啟 Terminator。
- **找不到 `tws` 指令**：`~/.local/bin` 不在 `PATH` 裡。重新登入通常就會加入；也可以從應用程式選單開啟。
- **「工作模式」不能選**：把滑鼠停在按鈕上會顯示原因。需要 X11 桌面（登入時選「Ubuntu on Xorg」）與 `gir1.2-wnck-3.0`。
- **工作模式不會切換到選取的 tab**：外掛是舊版。執行 `./install.sh --plugin-only`，再重新開啟 Terminator。
- **沒有自動儲存**：dashboard 最下方會顯示上次的結果；`systemctl --user status tws-autosave.timer` 可查看排程。

## 安全與隱私

- 所有資料只留在你的電腦，程式本身不連線到網路；只有你設定的 SSH 指令會連線。
- 存檔包含目錄、視窗名稱、Claude session id 與你輸入的指令，只有你的帳號可以讀取。**不要把密碼或金鑰寫在自訂指令裡**，它們會以純文字儲存。
- 程式不會要求或儲存 SSH 密碼。
- 外掛只提供視窗結構，以及切換到某個窗格；不能透過它執行指令。

## 運作方式

外掛在 Terminator 內讀取視窗結構與每個終端機的 PID，經由私有的 Unix socket 提供；另一個 socket 只接受要切換到哪個窗格。兩者都不能執行指令。之後以 PID 與 tty 對應 tmux 及 Claude Code（`~/.claude/sessions`），不從畫面文字猜測。

資料在 `~/.local/state/terminator-workspace/`，只有自己可讀取：`current.json` 與 `saves/`（手動）、`active`（選取的是哪一份）、`settings.json`（語言與配色）、`auto.json`（自動）、`snapshots/`、`run/`（還原時產生的設定與腳本，Terminator 結束後會清掉）。

## 限制

- Terminator 不會顯示單一 tab 的名稱，所以只有一個 tab 的視窗還原後看不到 tab 名稱。
- 重建 tmux 時，Claude 與自訂指令以外的程式不會重新執行，捲動紀錄也不會回來。自訂指令只能設定在存檔時顯示的那個窗格。
- 沒有視窗連著的背景 tmux session 不會儲存。
- 看不到 ssh 遠端，以及使用其他 socket（`tmux -L`／`-S`）的 tmux。
- `~/.claude/sessions` 是 Claude Code 的內部格式，改版後可能需要調整。
- 不儲存 shell 歷史；分割的比例目前只能檢視，新分割的兩邊各佔一半。

## 開發

### 支援其他程式

在 `tws/providers/` 新增一個 `Provider` 子類別，並加入 `__init__.py` 的 `PROVIDERS`：

| 方法 | 用途 |
|---|---|
| `collect` | 每次更新時讀取一次全域狀態 |
| `detect` | 判斷某個終端機是否在執行這個程式，回傳要儲存的資料 |
| `icon`、`title`、`describe`、`status`、`fields` | dashboard 的顯示與編輯欄位 |
| `validate`、`identity` | 檢查資料；下次儲存時辨識同一項目 |
| `launch` | 還原時執行的指令 |

`group = "main"` 的項目在同一個終端機內只能擇一。

### 文字與版本

程式裡的文字以中文撰寫並包在 `tr()` 裡，英文對照在 `tws/english.py`；漏翻時測試會失敗。配色在 `tws/theme.py` 的 `THEMES`，版本在 `tws/__init__.py`。

### 測試

```bash
python3 -m unittest discover tests        # 全部，約一分鐘
python3 -m unittest tests.test_tws     # 只測邏輯，幾秒
python3 -m unittest tests.test_ui         # 只測介面
```

`tests/test_ui.py` 在獨立的虛擬螢幕裡，以真正的滑鼠與鍵盤事件操作介面：點擊、雙擊、拖拉、改名、套用與還原前的選擇。全部使用假資料，不會動到你的存檔、執行中的視窗或滑鼠。

測試預設在背景執行，不會出現視窗，需要 `xvfb` 與 `libxtst6`（`sudo apt install xvfb`），沒有時會略過。想看著它操作時：

```bash
TWS_TEST_VISIBLE=1 python3 -m unittest tests.test_ui   # 需要 xserver-xephyr
```

## 授權

[MIT](LICENSE)

這是獨立的專案，不屬於 Terminator，也和它的開發者沒有關係。
