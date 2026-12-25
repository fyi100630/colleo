# Colleo Windows 驗收報告

- 驗收時間：2026-12-26（台北時間）
- 分支：`windows-app`
- Commit：`cafcb5a2e356ebf5ff60225690e218d5e9e96c1a`（`Windows: no window is larger than the screen with its shadow`）
- 套件：`Colleo-0.9.1-x64.msi`
- MSI SHA-256：`D632D8A0E686AD5DC1FA718391D1DE5D475590E9F5A92E73C6CF61A712E71992`
- 機器：Windows Server 2022，單一顯示器 `Virtual Display Driver` / `VDD by MTT`，1024×768，縮放 100%
- 範圍：只驗收，未改產品程式碼

本報告只記錄 `cafcb5a` 這一版的結果。上一份報告驗的是 `bc6ab1a`。

## 環境

| 項目 | 版本 |
|---|---|
| Python | 3.13.17 x64 |
| Rust | 1.98.1 |
| PowerShell | 7.5.4 |
| Node.js | v22.24.0 |
| Git | 2.56.1.windows.1 |
| .NET SDK | 8.0.428 |
| MSVC | VS Build Tools 2022，14.44.35207 |

這台 VM 沒有巢狀虛擬化。`wsl --status` 結束碼 50，WSL 2 無法完成。

## 建置與安裝

指令：

```powershell
pwsh clients/windows/packaging/build-msi.ps1 -HostPython python
```

結果：**通過**。`python scripts/ci/check_msi.py tables` 輸出 `the package is complete`。

安裝前這台沒有舊版 `C:\Program Files\Colleo`。以系統管理員靜默安裝 `msiexec /i ... /qn`，結束碼 0。之後有 `C:\Program Files\Colleo\app\Colleo.exe`、開始功能表 `Colleo.lnk`（目標為 `Colleo.exe`），Apps 項目版本 0.9.1。使用者資料目錄事先不存在，第一次啟動 `onboarded` 為 false。

## 自動測試

### `python -m pip install -e ".[dev]"`

**通過**。套件裝到使用者 site-packages。

### `python -m pytest -p no:cacheprovider`

**通過**：5613 passed，457 skipped，770.84s。

上一版的 9 項失敗這次都沒有再出現。完整套件第一次跑時，環境裡留著 `COLLEO_APPRUN`，因此 `test_the_lock_holds_here` 有執行並失敗；同一輪還有 `test_another_key_just_after_the_prompt_still_interrupts_the_line[0.01]` 失敗，單獨重跑兩次都通過。其後依指定指令、不設 `COLLEO_APPRUN` 重跑完整套件，結果如上。沒有安裝用戶端時，`lock_windows.client()` 為 `None`，鎖測試會略過。

### `cargo test --locked --manifest-path clients/Cargo.toml`

**通過**：431 passed，0 failed，1 ignored。當時未設 `COLLEO_WINDOWS_E2E=1`。

### 桌面 e2e

```powershell
$env:COLLEO_PYTHON = (python -c "import sys; print(sys.executable)")
$env:COLLEO_WINDOWS_E2E = "1"
cargo test --locked --manifest-path clients/Cargo.toml -p colleo-windows --test e2e_windows -- --nocapture
```

**通過**：4 passed，結束碼 0，2.98s。四項都在各自的行程裡跑完，沒有存取違規。

## 這次指定項目

每一項只標 **通過**、**失敗** 或 **未驗證**。通過都附證據。

### A. 隔離鎖

**失敗**

```powershell
& "C:\Program Files\Colleo\brain\python\python.exe" -I -m colleo.team.lock_windows
```

連續兩次結束碼都是 1。完整輸出：

```text
the lock around colleagues does not hold on this computer: it can delete what steers your own agents; it can move what steers your own agents
for a colleague, code 1:
it can delete what steers your own agents
it can move what steers your own agents
C:\Users\Docker\AppData\Local\ColleoWork\lock
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)
C:\Users\Docker\AppData\Local\ColleoWork\lock\work
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:AI(A;;0x1201bf;;;S-1-5-21-1179207750-1380930381-1281311563-4207)(A;OICIIO;0x1301bf;;;S-1-5-21-1179207750-1380930381-1281311563-4207)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)S:AI(ML;OICI;NW;;;LW)
C:\Users\Docker\AppData\Local\ColleoWork\lock\state\tool
  GetNamedSecurityInfo: The system cannot find the file specified.
C:\Users\Docker\AppData\Local\ColleoWork\lock\state\tool\settings.json
  GetNamedSecurityInfo: The system cannot find the path specified.
C:\Users\Docker\.colleo
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;OW)S:AI(ML;OICI;NWNRNX;;;ME)
```

第一行不是 `lock OK`。依規則，同事與任務委派沒有測。

### B. 畫面

**失敗**

先確認 Colleo 已結束，再執行：

```powershell
& "C:\Program Files\Colleo\app\Colleo.exe" --show-in-captures
```

處理程序有起來。UI Automation 讀到設定精靈視窗 `104,0,816x728`。桌面截圖只有桌布、資源回收筒與工作列，看不到精靈。見 `qa/screenshots/cafcb5a-01-show-in-captures.png`。另一路桌面操作也看不到視窗，見 `qa/screenshots/cafcb5a-computeruse-desktop.webp`。

結束後改用 `--show-in-captures --disable-gpu`。轉譯行程命令列出現 `--disable-gpu-compositing`，畫面仍看不到 Colleo 視窗。見 `qa/screenshots/cafcb5a-02-disable-gpu.png`。兩者差別只有 GPU 合成被關掉，可見度相同。

滑鼠停在精靈按鈕上時，工具提示會畫出來，見 `qa/screenshots/cafcb5a-05-tooltip.png`。Settings > More 的 `Sandboxes` 提示也看得到，見 `qa/screenshots/cafcb5a-settings-more-tooltip.png`。主視窗本身仍是透明的。

為了讀控制項，後來加上 `--force-renderer-accessibility`。這不改變畫面不可見的結果。

設定精靈可用滑鼠依序走完：Agent → What is sent → Permissions → Voice → Browser → Team → Practice → Done。`app.json` 最後 `onboarded` 為 true。

Settings 各頁都用滑鼠點過，UI Automation 讀到對應標題：

- General、Models、Voice、Safety & Privacy、Colleagues、Browser、Phone & iPad
- More 展開後：Sandboxes、Memory、Screens、Shortcuts

已點到並看到狀態變化的控制項包括：Continue、I understand、Done、Models、More options（變成 Fewer options）、Dry-run / Background / Guide / Drive（`mode` 依序變成 `dry-run`、`background`、`guide`、`drive`，`driveConsent` 為 true）、Speak replies out loud（`voiceOn` 為 true）、How carefully: Thorough、Install、Sign in…、Setup wizard…、Shortcuts 的 Change。Models 頁較低的 Save 與 How carefully 要先捲動才進入視窗範圍，捲動後座標回到視窗內。

Codex、Claude Code、Antigravity：精靈第 1 步寫 `Codex` / `Not on this computer yet.` / `Set up Codex` / `No ChatGPT plan is signed in on this computer yet.`。Team 步與 Settings > Colleagues 寫 Claude Code、Codex、AGY 都是 `Not on this computer yet.`，並有對應的 Set up 按鈕。這台 PATH 沒有 `codex`、`claude`、`agy`。偵測文字正確，但主畫面仍看不見。

Colleo Browser：Settings > Browser 按 Install 後出現 `Installed. Your team uses it for websites.` 與 `Ready`。再按 Sign in…，出現可見的瀏覽器視窗，標題 `about:blank`，位置 `0,0,1024x728`，工作列也多了圖示。見 `qa/screenshots/cafcb5a-19-browser-signin.png`。

### C. 滑鼠點擊與貼齊

點擊：**通過**。Settings 在 Browser 頁時，滑鼠點 `230,242`（Models 按鈕），頁面標題變成 `Models`，並出現 `You choose who thinks with which model.`。設定精靈的 Continue 點在 `782,647` 後，`onboardingStep` 從 `agent` 變成 `share`。另一路桌面操作點視窗中心後，該點仍屬於 Colleo 視窗，沒有點到後面的桌面。見 `qa/screenshots/cafcb5a-computeruse-center-click.webp`。

貼齊：**失敗**。Settings 視窗先在 `84,30,856x668`。從標題列 `500,90` 拖到螢幕左緣 `0,360`，放開後變成 `-404,293,856x668`，沒有變成左半邊。重開 Settings 後再拖一次，結果是 `-404,332,856x668`。兩次都重現。

### D. `--quit`

**通過**

```powershell
& "C:\Program Files\Colleo\app\Colleo.exe" --quit
```

第一次：結束前有 Colleo、colleo-windows 與內附 Python。8 秒後這些處理程序都消失，沒有錯誤框。見 `qa/screenshots/cafcb5a-17-after-quit.png`。

第二次：重新啟動後再 `--quit`，8 秒後處理程序同樣全部消失，沒有錯誤框。見 `qa/screenshots/cafcb5a-18-after-quit.png`。

### E. 重錄 Ctrl+Alt+Space

**通過**

Settings > Shortcuts > Open the Colleo bar > Change，畫面變成 `Press keys`。先錄成 `ctrl+alt+o`，確認錄製有作用。再 Change 並按下 Ctrl+Alt+Space，`app.json` 的 `open` 為 `ctrl+alt+space`，畫面顯示 `Ctrl + Alt + Space`。同樣步驟再做一次，結果相同。沒有出現 `not a shortcut`。

### F. 設定精靈在螢幕內

**通過**（位置）

工作區是 `0,0,1024x728`。第一次啟動與從 Settings 再開，精靈視窗都是 `104,0,816x728`。上緣 0、下緣 728，左右也在 1024 之內。畫面本身仍不可見，見 B。

### G. 自動測試

見上方。pytest、cargo test、e2e 這次指定指令都通過。

### H. 真的鎖

**失敗**

```powershell
$env:COLLEO_APPRUN = "C:\Program Files\Colleo\bin\colleo-windows.exe"
python -m pytest -p no:cacheprovider tests/test_team_lock_windows.py -v
```

`test_the_lock_holds_here` 有執行，沒有被略過。結果失敗：

```text
AssertionError: assert 'the lock around colleagues does not hold on this computer: it can delete what steers your own agents; it can move what steers your own agents' == ''
```

同一測試再跑一次仍失敗。其餘 5 項通過，1 項依 Windows 規則略過。

## 上次缺陷

| 上次缺陷 | 這次 |
|---|---|
| 1. 隔離鎖失敗 | 仍存在。現在的原因是同事能刪除、移動會左右自己代理的檔案。探測後 `lock\state\tool` 與 `settings.json` 已不存在 |
| 2. 視窗畫不出來，點擊會穿透 | 仍存在。`--show-in-captures` 與再加上 `--disable-gpu` 都看不到主視窗。點擊穿透這次沒有重現：座標點擊打得到 Colleo，中心點也不再落到後面的桌面 |
| 3. `--quit` 造成主行程例外，程式沒有結束 | 已修好。兩次都在 8 秒內結束，沒有錯誤框 |
| 4. 重錄快捷鍵時空白鍵沒有記成 Space | 已修好。兩次成功重錄後 `open` 都是 `ctrl+alt+space` |
| 5. pytest 有 9 項失敗 | 已修好。指定的完整 pytest 為 5613 passed |
| 6. 完整 `e2e_windows` 以 ACCESS_VIOLATION 結束 | 已修好。4 項通過，結束碼 0 |
| 7. 設定精靈超出螢幕上緣 | 已修好。視窗為 `104,0,816x728`，完整落在工作區內 |

## 新發現

### 新缺陷 1：Settings 拖到左緣不會貼齊左半邊

- 嚴重度：中
- 重現：打開 Settings，從標題列拖到螢幕左緣再放開。已重現兩次。
- 預期：視窗貼齊左半邊。
- 實際：視窗跟著游標移動，放開後停在 `-404,293,856x668` 或 `-404,332,856x668`，大小不變。
- 說明：上一份報告已把視窗貼齊標為失敗。這次拖曳本身有作用，貼齊仍沒有發生。

主視窗在 `--show-in-captures` 之後仍然看不見，列在上次缺陷 2，不另開新編號。

## 未驗證

- WSL 2 與沙盒：這台沒有巢狀虛擬化，`wsl --status` 無法完成
- 多螢幕
- 其他縮放比例
- 麥克風：這次沒有重測內建語音辨識的實際聽寫
- 同事與任務委派：隔離鎖沒有印出 `lock OK`
- 圖形介面裡對真實任務連按兩次 Esc
- 真的 Windows 10/11 上的透明視窗繪製

## 要在真的 Windows 10/11 上補測

這台是 Windows Server 2022，單一 1024×768、100% 縮放，使用虛擬顯示驅動，且沒有巢狀虛擬化。下列項目要在真的 Windows 10/11 補測：

- `--show-in-captures` 之後，設定精靈、Settings 與 Colleo 列是否畫得出來
- 不同縮放比例
- 多螢幕與 Screens 頁
- WSL 2 沙盒
- 麥克風與內建語音辨識
- 同事與任務委派（須先讓隔離鎖印出 `lock OK`）
- Settings 拖到左緣是否貼齊

## 項目總表

| 項目 | 結果 |
|---|---|
| MSI 建置與安裝 | 通過 |
| A 隔離鎖 `lock OK` | 失敗 |
| B `--show-in-captures` 看得到視窗 | 失敗 |
| B `--disable-gpu` 看得到視窗 | 失敗 |
| B 設定精靈 | 失敗（流程可走完，畫面看不見） |
| B 設定頁與按鈕 | 失敗（頁面可切換、按鈕可點，畫面看不見） |
| B Codex / Claude Code / Antigravity 偵測 | 失敗（文字正確，畫面看不見） |
| B Colleo Browser | 通過 |
| C 滑鼠點設定按鈕 | 通過 |
| C 拖到左緣貼齊 | 失敗 |
| D `--quit` | 通過 |
| E 重錄 Ctrl+Alt+Space | 通過 |
| F 設定精靈在螢幕內 | 通過 |
| G pytest | 通過 |
| G cargo test | 通過 |
| G e2e_windows | 通過 |
| H `test_the_lock_holds_here` | 失敗（有執行，沒有略過） |
| 同事 | 未驗證 |
| 任務委派 | 未驗證 |
| 沙盒 / WSL 2 | 未驗證 |
| 多螢幕 | 未驗證 |
| 其他縮放 | 未驗證 |
| 麥克風 | 未驗證 |
