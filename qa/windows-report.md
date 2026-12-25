# Colleo Windows 驗收報告

- 驗收時間：2026-12-25 至 2026-12-26（台北時間）
- 分支：`windows-app`
- Commit：`bc6ab1ace0afc0d82453bead93239e92509cc69b`（`Merge main into windows-app`）
- 套件：`Colleo-0.9.1-x64.msi`
- MSI SHA-256：`CADA1212FEAC57608DD59A62CA64D92F0836E5243A6C05892FBE26C9EA0CA08C`
- 機器：Windows Server 2022，單一顯示器 `VDD by MTT`，1024×768，縮放 100%
- 範圍：只驗收，未改產品程式碼

本報告只記錄 `bc6ab1a` 這一版的結果。

## 環境

建置與安裝前已備妥：

| 項目 | 版本 |
|---|---|
| Python | 3.13.17 x64 |
| Rust | 1.98.1 |
| PowerShell | 7.5.4 |
| Node.js | v22.24.0 |
| Git | 2.56.1.windows.1 |
| .NET SDK | 8.0.428 |
| MSVC | VS Build Tools 2022，14.44.35207 |

這台 VM 開機時沒有巢狀虛擬化，事後也無法補開。WSL 2 因此無法完成。

## 建置

指令：

```powershell
pwsh clients/windows/packaging/build-msi.ps1 -HostPython python
```

結果：**通過**。產出 `clients/windows/packaging/out/Colleo-0.9.1-x64.msi`。未出現 `LNK1104`。

`python scripts/ci/check_msi.py tables`：**通過**，輸出 `the package is complete`。

## 自動測試

### `python -m pip install -e ".[dev]"`

**通過**。套件裝到使用者 site-packages，因為 `C:\Program Files\Python313` 不可寫。

### `python -m pytest -p no:cacheprovider`

**失敗**：9 failed，5594 passed，456 skipped，807.11s。同一批 9 項重跑仍失敗。

| 測試 | 實際結果 |
|---|---|
| `tests/test_browser_plugin.py::test_the_list_shows_names_only_and_needs_no_key` | `signins.sources() == []` |
| `tests/test_browser_plugin.py::test_only_the_picked_websites_are_read` | `SignInError: That browser was not found on this Mac.` |
| `tests/test_browser_plugin.py::test_a_wrong_key_copies_nothing` | 同上 |
| `tests/test_browser_webkit.py::test_nothing_changes_when_the_sign_ins_cannot_be_read` | 未拋出 `EngineBusy` |
| `tests/test_browser_windows.py::test_only_who_can_read_the_file_is_answered` | `path.stat().st_mode & 0o77 == 0` 在 Windows 失敗（`33206 & 63`） |
| `tests/test_chatgpt_provider.py::test_doctor_without_posix_ownership_checks` | 得到 `Codex CLI not found...`，沒有 `lookup skipped` / `ownership` |
| `tests/test_local_speech.py::test_speech_model_command` | 輸出以 `windows ready` 開頭，不是 `needs-runtime` |
| `tests/test_team_lock_windows.py::test_nobody_starts_when_the_lock_does_not_hold` | 測試設了 `HOME`，Windows 仍讀到 `C:\Users\Docker\.colleo` |
| `tests/test_windows_app.py::test_the_package_turns_electrons_side_doors_off_and_pins_what_it_downloads` | 暫存套件的 `colleo_app.py --check` 在 `ink.brain_module("commands")` 發生 `StopIteration` |

### `cargo test --locked --manifest-path clients/Cargo.toml`

**通過**：各 suite 皆 ok，合計 428 passed，1 ignored。當時未設 `COLLEO_WINDOWS_E2E=1`，`e2e_windows` 的 4 項以 0.00s 略過。

之後補跑桌面 e2e，見手動項目。

## 手動驗收

每一項只標 **通過**、**失敗** 或 **未驗證**。通過都附證據。沒跑到的標未驗證。

畫面截圖用桌面擷取。Colleo 自己的視窗在這台機器上畫不出像素，所以多數「桌面截圖」只看得到底下的主控台。UI Automation 仍讀得到控制項名稱，設定頁與精靈是靠這條路操作的。

### 1. 安裝、啟動、解除安裝、再安裝

**失敗**

重現步驟：

1. 以系統管理員執行 `Colleo-0.9.1-x64.msi`，接受授權並安裝。
2. 從 `C:\Program Files\Colleo\app\Colleo.exe` 啟動。
3. 解除安裝，確認資料夾、開始功能表、解除安裝項目與 PATH 都消失。
4. 再裝一次並啟動。

預期：安裝精靈可見，啟動後看得到設定精靈或 Colleo 列，解除安裝清乾淨，再安裝後仍可正常使用。

實際：

- 第一次安裝成功。授權頁可見，見 `qa/screenshots/01-installer-license.png`。安裝後出現開始功能表 `Colleo.lnk`、`C:\Program Files\Colleo\`，PATH 含 `C:\Program Files\Colleo\bin`。
- 啟動後處理程序都在，工作列有 Colleo 圖示，但桌面上看不到 Colleo 畫面。第一次啟動與乾淨重開都一樣。見 `qa/screenshots/03-first-launch-desktop.png`、`qa/screenshots/14-launch-after-reinstall.png`。
- 解除安裝成功。確認對話框可見，見 `qa/screenshots/10-uninstall-confirm.png`。之後 `C:\Program Files\Colleo`、開始功能表捷徑、解除安裝項目、PATH 都消失。見 `qa/screenshots/11-after-uninstall.png`。
- 再安裝成功。結束頁的 UI Automation 紀錄為 `finish page visible`。結束頁截圖被提升權限的 PowerShell 視窗擋住，見 `qa/screenshots/13-reinstall-finish-blocked.png`。再啟動後 UI Automation 讀到 `Colleo is Ready`，桌面仍看不到畫面。
- 執行 `Colleo.exe --quit` 兩次都跳出主行程例外，處理程序沒有結束。見缺陷 3。

### 2. 隔離鎖必須印出 `lock OK`

**失敗**（最高嚴重度）

指令：

```powershell
& "C:\Program Files\Colleo\brain\python\python.exe" -I -c "from colleo.team import lock_windows as l; print(l.missing() or 'lock OK')"
```

預期：`lock OK`。

實際：連續多次（含再安裝之後）都得到：

```text
the lock around colleagues does not hold on this computer: its own folder does not work; its own folder does not work
```

依驗收規則，鎖失敗後不再測同事功能。

### 3. 每一個設定頁與每一個按鈕

**失敗**

預期：每個設定頁與按鈕都看得到、點得到。

實際：桌面與 PrintWindow 都是空白或全黑，見 `qa/screenshots/04-settings-printwindow-black.png`、`qa/screenshots/06-settings-general-desktop.png`。UI Automation 讀得到並能切換這些頁：

- General、Models、Voice、Safety & Privacy、Colleagues、Browser、Phone & iPad
- More 展開後：Sandboxes、Memory、Screens、Shortcuts

已用 UI Automation 操作的控制項包括：各頁切換、More、Setup wizard…、Speak replies out loud、More options、Action mode、Open Settings、Remember me、Shortcuts 的 Change / Remove / Cancel、Models 的模型選單與 How carefully、Browser 的 Install、精靈的 Continue / Skip / I understand / Done。

人眼看不到這些頁，滑鼠點在 Colleo 視窗範圍會穿到後面的主控台。見缺陷 2。

### 4. Codex、Claude Code、Antigravity 偵測與未登入提示

**失敗**

預期：畫面提示這三個工具的安裝或登入狀態。這台機器的 PATH 沒有 `codex`、`claude`、`agy`。

實際：UI Automation 讀到正確文案，但畫面上看不到。

- 設定精靈第 1 步：`Codex` / `Works with your ChatGPT account. Not on this computer yet.` / `Set up Codex` / `No ChatGPT plan is signed in on this computer yet.`
- 設定精靈第 5 步與 Settings > Colleagues：`Claude Code`、`Codex`、`AGY` 都是 `Not on this computer yet.`，並有 `Set up Claude Code`、`Set up Codex`、`Set up AGY`。
- Settings > Models：`Sign in to AGY or Claude Code, or save an API key, to let another one take over.`
- 模型選單裡 `ChatGPT plan` 為 `Not set up`。

沒有要求使用者提供密碼。因為畫面不可見，這項標失敗。

### 5. 同事、任務委派、Colleo Browser、沙盒、內建語音辨識

| 項目 | 結果 | 說明 |
|---|---|---|
| 同事 | 未驗證 | 隔離鎖失敗，依規則停止 |
| 任務委派 | 未驗證 | 隔離鎖失敗，依規則停止 |
| Colleo Browser | 失敗 | UI Automation 按下 Install 後出現 `Installed. Your team uses it for websites.` 與 `Ready`。畫面上看不到瀏覽器視窗，無法用眼睛確認實際操作 |
| 沙盒 | 未驗證 | Settings > Sandboxes 寫著需要 WSL 2。`wsl --status` 回報尚未啟用選用元件。這台 VM 沒有巢狀虛擬化，也還沒重開機完成 WSL |
| 內建語音辨識 | 通過 | `windows_speech.languages()` 為 `['en-US']`。用 Windows TTS 產生 “hello colleo this is a speech test”，`hear()` 兩次都得到 `Hello Collier this is a speech test`。設定精靈語音步驟也列出 `Windows Speech` / `Built in` |

### 6. 視窗貼齊、螢幕擷取、不同縮放、多螢幕、快捷鍵、連按兩次 Esc、密碼欄遮罩

| 項目 | 結果 | 說明 |
|---|---|---|
| 視窗貼齊 | 失敗 | 對 Settings 視窗從標題附近拖到左緣再放開，視窗仍停在 `84,30,856,668`。畫面上看不到拖曳把手 |
| 螢幕擷取 | 通過 | `COLLEO_WINDOWS_E2E=1` 下 `full_screen_capture_sends_the_primary_display` 單獨跑兩次都通過，畫面 1024×768，JPEG 開頭 `FF D8`。命令列 `colleo-windows --yes --mode dry-run` 有開始分享主螢幕，之後因沒有 OpenRouter 金鑰結束 |
| 不同縮放 | 未驗證 | 這台只有 100% |
| 多螢幕 | 未驗證 | 這台只有一個 1024×768 顯示器 |
| 快捷鍵 | 失敗 | 預設 `Ctrl + Alt + Space` 曾開出第二個 Colleo 視窗 `728x383+148+4`，但畫面仍不可見。在 Shortcuts 重錄同一組鍵兩次，都存成 `ctrl+alt+ `，並跳出 `not a shortcut: ctrl+alt+`。見缺陷 4 |
| 連按兩次 Esc | 通過 | `the_hooks_see_the_users_escape_twice_and_ignore_the_agents` 在完整 e2e 兩次都通過。圖形介面裡對真實任務連按兩次 Esc：**未驗證**，因為畫面不可見 |
| 密碼欄遮罩 | 通過 | `private_background_session_types_and_presses_through_ui_automation` 單獨跑兩次都通過：密碼欄不列入元素表，密文沒有離開用戶端，名稱欄寫入後按鈕被按下 |

## 缺陷

### 缺陷 1：隔離鎖失敗

- 嚴重度：最高
- 重現：安裝後執行第 2 項的 lock 指令。已重現多次，再安裝後仍在。
- 預期：`lock OK`
- 實際：`its own folder does not work; its own folder does not work`
- 影響：同事相關功能全部停測

### 缺陷 2：Colleo 視窗畫不出來，點擊會穿透

- 嚴重度：最高
- 重現：安裝後啟動 Colleo，或開 Settings、設定精靈、Colleo 列。已在第一次啟動、重開、再安裝後重現。
- 預期：看得到設定精靈、設定頁與 Colleo 列，並能用滑鼠操作。
- 實際：處理程序與 UI Automation 視窗都在。桌面截圖、PrintWindow、另一路桌面操作都看不到 Colleo 像素。點 Colleo 列所在位置會點到後面的 `node.exe` 主控台。PrintWindow 得到全黑圖。
- 紀錄：設定精靈主視窗曾位於 `816x728+104+-44`，有 44 像素超出螢幕上緣。
- 截圖：`qa/screenshots/03-first-launch-desktop.png`、`qa/screenshots/05-colleo-printwindow-black.png`、`qa/screenshots/15-computeruse-desktop.webp`、`qa/screenshots/16-computeruse-click-through.webp`

### 缺陷 3：`--quit` 造成主行程例外，程式沒有結束

- 嚴重度：高
- 重現：Colleo 執行中執行 `Colleo.exe --quit`。已重現兩次。
- 預期：Colleo 結束。
- 實際：出現錯誤對話框，Colleo 處理程序仍在。

```text
A JavaScript error occurred in the main process
Uncaught Exception:
TypeError: Object has been destroyed
    at Timeout.follow [as _onTimeout] (C:\Program Files\Colleo\app\resources\app\main.js:196:38)
```

- 截圖：`qa/screenshots/09-quit-crash-desktop.png`（對話框本身也沒畫到桌面上；文字來自 UI Automation）

### 缺陷 4：重錄「開啟 Colleo 列」快捷鍵時，空白鍵沒有記成 Space

- 嚴重度：高
- 重現：Settings > Shortcuts > Open the Colleo bar > Change，按下 Ctrl+Alt+Space。已重現兩次。
- 預期：存成 `ctrl+alt+space`，畫面顯示 `Ctrl + Alt + Space`。
- 實際：`app.json` 的 `open` 變成 `ctrl+alt+ `，畫面顯示 `Ctrl + Alt +`，並出現 `not a shortcut: ctrl+alt+`。

### 缺陷 5：pytest 在這台 Windows 上有 9 項失敗

- 嚴重度：中
- 重現：`python -m pytest -p no:cacheprovider`，再重跑失敗項。兩次都是同樣 9 項。
- 預期：通過，或依專案既有 Windows 略過規則處理。
- 實際：見上方自動測試表。

### 缺陷 6：完整 `e2e_windows` 行程以 ACCESS_VIOLATION 結束

- 嚴重度：中
- 重現：

```powershell
$env:COLLEO_PYTHON = (python -c "import sys; print(sys.executable)")
$env:COLLEO_WINDOWS_E2E = "1"
cargo test --locked --manifest-path clients/Cargo.toml -p colleo-windows --test e2e_windows -- --nocapture
```

已重現兩次，結束碼 `0xc0000005`。

- 預期：4 項都通過並正常結束。
- 實際：
  - 第一次：`drive_holds_are_tracked_released_and_kept_on_the_target`、`full_screen_capture_sends_the_primary_display`、`the_hooks_see_the_users_escape_twice_and_ignore_the_agents` 通過，之後行程存取違規。
  - 第二次：擷取測試失敗，`uia: cache request: Unspecified error (0x80004005)`，隨後同樣存取違規。
- 單獨重跑擷取與 Private 模式測試則通過。完整套件一起跑才不穩。

### 缺陷 7：設定精靈主視窗超出螢幕上緣

- 嚴重度：低
- 重現：第一次啟動，`onboarded` 仍為 false。
- 預期：精靈完整出現在工作區內。
- 實際：UI Automation 回報 `816x728+104+-44`。這台工作區高度 728。畫面本身也不可見，見缺陷 2。

## 要在真的 Windows 10/11 上補測

這台是 Windows Server 2022，單一 1024×768、100% 縮放，且沒有巢狀虛擬化。下列項目要在真的 Windows 10/11 補測：

- Colleo 透明視窗是否畫得出來、滑鼠是否點得到
- 不同縮放比例
- 多螢幕與 Screens 頁的分工
- WSL 2 沙盒（需先 `wsl --install --no-distribution` 並重開機）
- 圖形介面裡對真實任務連按兩次 Esc
- 同事與任務委派（須先讓隔離鎖印出 `lock OK`）
- 以系統管理員身分操作安裝精靈時，一般權限的桌面操作能否直接點到提升權限的對話框

## 項目總表

| 項目 | 結果 |
|---|---|
| MSI 建置 | 通過 |
| pip 開發安裝 | 通過 |
| pytest | 失敗 |
| cargo test | 通過 |
| 安裝、啟動、解除安裝、再安裝 | 失敗 |
| 隔離鎖 `lock OK` | 失敗 |
| 設定頁與按鈕 | 失敗 |
| Codex / Claude Code / Antigravity 偵測與未登入提示 | 失敗 |
| 同事 | 未驗證 |
| 任務委派 | 未驗證 |
| Colleo Browser | 失敗 |
| 沙盒 | 未驗證 |
| 內建語音辨識 | 通過 |
| 視窗貼齊 | 失敗 |
| 螢幕擷取 | 通過 |
| 不同縮放 | 未驗證 |
| 多螢幕 | 未驗證 |
| 快捷鍵 | 失敗 |
| 連按兩次 Esc | 通過 |
| 密碼欄遮罩 | 通過 |
