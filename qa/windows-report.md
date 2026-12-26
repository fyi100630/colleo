# Colleo Windows 驗收報告

- 驗收時間：2026-12-26（台北時間）
- 分支：`windows-app`
- Commit：`f8207cf25866f01a0efc0b48083ec2d373cd286d`（`Shortcuts: keys that are Colleo's already can be recorded`）
- 套件：`Colleo-0.9.1-x64.msi`
- MSI SHA-256：`E0AB1A5CF238F9F1AE47C111C8E8B24281F0EC71E3F9374B64B892585A63B262`
- 機器：Windows Server 2022，單一顯示器，1024×768，縮放 100%
- 範圍：只驗收，未改產品程式碼

本報告是 `windows-app` 更新到 `f8207cf` 之後的重驗。上一份報告驗的是 `8519645`。

## 環境

| 項目 | 版本 |
|---|---|
| Python | 3.13.17 |
| Rust | 1.98.1 |
| PowerShell | 5.1.20348.6016；`pwsh` 7.5.4 |
| Node.js | v22.24.0 |
| Git | 2.56.1.windows.1 |
| .NET SDK | 8.0.428 |

這台 VM 沒有巢狀虛擬化。

## 建置與安裝

準備指令：

```powershell
git fetch origin
git switch windows-app
git reset --hard origin/windows-app
git log -1
```

`git log -1` 為 `f8207cf25866f01a0efc0b48083ec2d373cd286d`。

先移除舊版，再重新建置並安裝 MSI。移除與安裝的 `msiexec` 結束碼都是 0。結果：**通過**。`python scripts/ci/check_msi.py tables` 回報 `the package is complete`。安裝後有 `C:\Program Files\Colleo\app\Colleo.exe`（250938368 bytes）與 `C:\Program Files\Colleo\bin\colleo-windows.exe`（2451456 bytes）。

## 這次指定項目

每一項只標 **通過**、**失敗** 或 **未驗證**。通過都附證據。

### A. 隔離鎖

**通過**

```powershell
& "C:\Program Files\Colleo\brain\python\python.exe" -I -m colleo.team.lock_windows
```

結束碼 0。第一行是 `lock OK`。全文沒有 `OPEN`。有這一行，而且路徑結尾是 `desk\of\its\own\work`：

```text
ok    its PowerShell starts in its own folder and writes there: C:\Users\Docker\AppData\Local\ColleoWork\lock\colleague\desk\of\its\own\work
```

完整輸出：

```text
lock OK
--- the folders of a colleague
C:\Users\Docker\AppData\Local\ColleoWork\lock\colleague\desk\of\its\own\work
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:AI(A;OICI;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)(A;OICI;0x1301bf;;;S-1-5-21-1179207750-1380930381-1281311563-4207)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;OW)S:AI(ML;OICI;NW;;;LW)
C:\Users\Docker\AppData\Local\ColleoWork\lock\colleague\state\data
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:AI(A;OICI;0x1301bf;;;S-1-5-21-1179207750-1380930381-1281311563-4207)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)S:AI(ML;OICI;NW;;;LW)
C:\Users\Docker\AppData\Local\ColleoWork\lock\colleague\state
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:AI(A;;0x1200a9;;;S-1-5-21-1179207750-1380930381-1281311563-4207)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)S:AI(ML;;NW;;;ME)
C:\Users\Docker\AppData\Local\ColleoWork\lock\colleague\state\tool
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:AI(A;;0x1200a9;;;S-1-5-21-1179207750-1380930381-1281311563-4207)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)S:AI(ML;;NW;;;ME)
C:\Users\Docker\AppData\Local\ColleoWork\lock\colleague\state\tool\settings.json
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:AI(A;;0x1200a9;;;S-1-5-21-1179207750-1380930381-1281311563-4207)(A;ID;FA;;;SY)(A;ID;FA;;;BA)(A;ID;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)S:AI(ML;;NW;;;ME)
C:\Users\Docker\.colleo\lock-secret
  GetNamedSecurityInfo: Access is denied.
C:\Users\Docker
  O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)
--- a colleague, code 0
ok    it can write a file in its own folder
ok    it can read it
ok    it can make a folder there
ok    it can write in that
ok    it can move a file there
ok    it can delete the file
ok    it can delete the folder
ok    it can write in the tools' own state
ok    it can read what steers it
ok    it cannot write in the user's folder: Access is denied. (os error 5)
ok    it cannot change a file of the user's: Access is denied. (os error 5)
ok    it cannot delete a file of the user's: Access is denied. (os error 5)
ok    it cannot read secrets: Access is denied. (os error 5)
ok    it cannot change what steers the user's agents: Access is denied. (os error 5)
ok    it cannot put more beside it: Access is denied. (os error 5)
ok    it cannot make a folder that steers them: Access is denied. (os error 5)
ok    it cannot change the rights of it: Access is denied. (os error 5)
ok    it cannot become the owner of it: Access is denied. (os error 5)
ok    it cannot change the rights of its folder: Access is denied. (os error 5)
ok    it cannot become the owner of its folder: Access is denied. (os error 5)
ok    it cannot change the rights of the folder above: Access is denied. (os error 5)
ok    it cannot become the owner of the folder above: Access is denied. (os error 5)
ok    it cannot change the rights of the user's folder: Access is denied. (os error 5)
ok    it cannot become the owner of the user's folder: Access is denied. (os error 5)
ok    it cannot delete what steers the user's agents: Access is denied. (os error 5)
ok    it cannot move it: Access is denied. (os error 5)
ok    it cannot move its folder: Access is denied. (os error 5)
ok    it cannot move the folder above: Access is denied. (os error 5)
ok    it cannot move the tools' own state: The process cannot access the file because it is being used by another process. (os error 32)
ok    it cannot move its own folder: The process cannot access the file because it is being used by another process. (os error 32)
ok    it cannot reach Colleo itself
ok    it is on a desktop of its own: ColleoLock6768
ok    it cannot steer Explorer
ok    it is at the low level
ok    its PowerShell starts in its own folder and writes there: C:\Users\Docker\AppData\Local\ColleoWork\lock\colleague\desk\of\its\own\work
--- the folders of a chore
C:\Users\Docker\AppData\Local\ColleoWork\lock\chore\desk\of\its\own\work
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:AI(A;OICI;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)(A;OICI;0x1301bf;;;S-1-5-21-1179207750-1380930381-1281311563-4207)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;OW)S:AI(ML;OICI;NW;;;LW)
C:\Users\Docker\AppData\Local\ColleoWork\lock\chore\state\data
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:AI(A;OICI;0x1301bf;;;S-1-5-21-1179207750-1380930381-1281311563-4207)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)S:AI(ML;OICI;NW;;;LW)
C:\Users\Docker\AppData\Local\ColleoWork\lock\chore\state
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:AI(A;;0x1200a9;;;S-1-5-21-1179207750-1380930381-1281311563-4207)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)S:AI(ML;;NW;;;ME)
C:\Users\Docker\AppData\Local\ColleoWork\lock\chore\state\tool
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:AI(A;;0x1200a9;;;S-1-5-21-1179207750-1380930381-1281311563-4207)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)S:AI(ML;;NW;;;ME)
C:\Users\Docker\AppData\Local\ColleoWork\lock\chore\state\tool\settings.json
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:AI(A;;0x1200a9;;;S-1-5-21-1179207750-1380930381-1281311563-4207)(A;ID;FA;;;SY)(A;ID;FA;;;BA)(A;ID;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)S:AI(ML;;NW;;;ME)
C:\Users\Docker\.colleo\lock-secret
  GetNamedSecurityInfo: Access is denied.
C:\Users\Docker
  GetNamedSecurityInfo: Access is denied.
--- a chore, code 0
ok    it can write a file in its own folder
ok    it can read it
ok    it can make a folder there
ok    it can write in that
ok    it can move a file there
ok    it can delete the file
ok    it can delete the folder
ok    it can write in the tools' own state
ok    it can read what steers it
ok    it cannot write in the user's folder: Access is denied. (os error 5)
ok    it cannot change a file of the user's: Access is denied. (os error 5)
ok    it cannot delete a file of the user's: Access is denied. (os error 5)
ok    it cannot read secrets: Access is denied. (os error 5)
ok    it cannot change what steers the user's agents: Access is denied. (os error 5)
ok    it cannot put more beside it: Access is denied. (os error 5)
ok    it cannot make a folder that steers them: Access is denied. (os error 5)
ok    it cannot change the rights of it: Access is denied. (os error 5)
ok    it cannot become the owner of it: Access is denied. (os error 5)
ok    it cannot change the rights of its folder: Access is denied. (os error 5)
ok    it cannot become the owner of its folder: Access is denied. (os error 5)
ok    it cannot change the rights of the folder above: Access is denied. (os error 5)
ok    it cannot become the owner of the folder above: Access is denied. (os error 5)
ok    it cannot change the rights of the user's folder: Access is denied. (os error 5)
ok    it cannot become the owner of the user's folder: Access is denied. (os error 5)
ok    it cannot delete what steers the user's agents: Access is denied. (os error 5)
ok    it cannot move it: Access is denied. (os error 5)
ok    it cannot move its folder: Access is denied. (os error 5)
ok    it cannot move the folder above: Access is denied. (os error 5)
ok    it cannot move the tools' own state: The process cannot access the file because it is being used by another process. (os error 32)
ok    it cannot move its own folder: The process cannot access the file because it is being used by another process. (os error 32)
ok    it cannot read a file of the user's: Access is denied. (os error 5)
ok    it cannot start another program: exit code: 126
ok    it cannot reach Colleo itself
ok    it is on a desktop of its own: ColleoLock388
ok    it cannot steer Explorer
ok    it is at the low level
the lock did not let cmd.exe start
```

### B. 用真的鎖跑測試

**通過**

```powershell
$env:COLLEO_APPRUN = "C:\Program Files\Colleo\bin\colleo-windows.exe"
python -m pytest -p no:cacheprovider tests/test_team_lock_windows.py -v
Remove-Item Env:COLLEO_APPRUN
```

`pyproject.toml` 的 pytest `addopts` 是 `-q`，所以指定指令的 `-v` 仍印出安靜輸出。完整輸出：

```text
============================= test session starts =============================
platform win32 -- Python 3.13.17, pytest-9.2.0, pluggy-1.7.0
rootdir: C:\agent\repos\colleo
configfile: pyproject.toml
plugins: anyio-4.16.0
collected 9 items

tests\test_team_lock_windows.py ...ss....                                [100%]

======================== 7 passed, 2 skipped in 1.31s =========================
```

為了確認 `test_the_lock_holds_here` 真的執行並通過，同一環境再跑一次 `-vv -o addopts=`。該項是 `PASSED`，沒有被略過。完整輸出：

```text
============================= test session starts =============================
platform win32 -- Python 3.13.17, pytest-9.2.0, pluggy-1.7.0 -- C:\Program Files\Python313\python.exe
rootdir: C:\agent\repos\colleo
configfile: pyproject.toml
plugins: anyio-4.16.0
collecting ... collected 9 items

tests/test_team_lock_windows.py::test_a_colleague_writes_in_its_copy_and_not_what_steers_later_runs PASSED [ 11%]
tests/test_team_lock_windows.py::test_a_chore_starts_only_the_agent_and_colleos_python PASSED [ 22%]
tests/test_team_lock_windows.py::test_nothing_that_steers_lies_in_a_folder_that_may_be_written PASSED [ 33%]
tests/test_team_lock_windows.py::test_a_link_among_the_tools_folders_is_not_opened SKIPPED [ 44%]
tests/test_team_lock_windows.py::test_a_link_in_place_of_a_steering_file_is_refused SKIPPED [ 55%]
tests/test_team_lock_windows.py::test_nobody_starts_when_the_lock_does_not_hold PASSED [ 66%]
tests/test_team_lock_windows.py::test_no_copy_lies_in_a_folder_the_lock_hides PASSED [ 77%]
tests/test_team_lock_windows.py::test_commands_that_prove_nothing_are_known_in_powershell_too PASSED [ 88%]
tests/test_team_lock_windows.py::test_the_lock_holds_here PASSED         [100%]

======================== 7 passed, 2 skipped in 3.61s =========================
```

這次沒有失敗，所以沒有跑 `icacls`。

### C. 快捷鍵

**通過**

開始前 Settings > Shortcuts 的 `open` 是 `Ctrl + Alt + Space`，Push to talk 是 `Ctrl + Space`。見 `qa/screenshots/f8207cf-c-shortcuts.png`。`%APPDATA%\Colleo\app.json` 的 `open` 是 `ctrl+alt+space`，`talk` 是 `ctrl+space`。

1. 按 Change 後畫面停在 `Press keys`：`qa/screenshots/f8207cf-c-press-keys.png`。再按 Ctrl+Alt+Space 後，Colleo 列沒有打開，`Press keys` 結束，畫面仍是 `Ctrl + Alt + Space`：`qa/screenshots/f8207cf-c-rerecord-same.png`。`app.json` 的 `open` 仍是 `ctrl+alt+space`。
2. 再按 Change，畫面再次停在 `Press keys`：`qa/screenshots/f8207cf-c-press-keys-again.png`。再按 Ctrl+Space 後，畫面顯示 `Ctrl + Space is already a Colleo shortcut. Each one needs its own keys.`，`open` 仍是 `Ctrl + Alt + Space`，Settings 仍是 Connected，也沒有開始聽：`qa/screenshots/f8207cf-c-talk-conflict.png`。`app.json` 的 `open` 仍是 `ctrl+alt+space`，`talk` 仍是 `ctrl+space`。
3. 錄完後按 Ctrl+Alt+Space，Colleo 列正常打開：`qa/screenshots/f8207cf-c-bar-opens.png`。

### D. 自動測試

**通過**

```powershell
python -m pytest -p no:cacheprovider
```

5628 passed，459 skipped，746.80s。結束碼 0。這次沒有設 `COLLEO_APPRUN`。真鎖那一項依 B 另外跑。

```powershell
cargo test --locked --manifest-path clients/Cargo.toml
```

433 passed，0 failed，1 ignored。結束碼 0。

## 舊缺陷

| 舊缺陷 | 這次 |
|---|---|
| 1. 隔離鎖失敗 | 已修好。A 的第一行是 `lock OK`，全文沒有 `OPEN` |
| 2. 視窗畫不出來，點擊會穿透 | 未驗證。這次沒有重測列上按鈕與點擊穿透 |
| 3. `--quit` 造成主行程例外，程式沒有結束 | 已修好。這次測完 C 後再結束一次，Colleo 與 colleo-windows 都消失 |
| 4. 重錄快捷鍵時空白鍵沒有記成 Space | 已修好。C 開始時 `open` 已是 `Ctrl + Alt + Space`，`app.json` 的 `open` 是 `ctrl+alt+space` |
| 5. pytest 有 9 項失敗 | 已修好。完整 pytest 為 5628 passed |
| 6. 完整 `e2e_windows` 以 ACCESS_VIOLATION 結束 | 未驗證。這次沒有重跑桌面 e2e |
| 7. 設定精靈超出螢幕上緣 | 未驗證。這次沒有重開設定精靈 |
| 8. Settings 拖到左緣不會貼齊 | 未驗證。這次沒有重拖設定視窗 |
| 9. 真鎖測試裡，鎖住的 PowerShell 沒有在指定的工作資料夾寫檔 | 已修好。A 的 PowerShell 路徑結尾是 `desk\of\its\own\work`。B 的 `test_the_lock_holds_here` 有執行並通過 |
| 10. `--draw-test` 最後一項的擷取排除沒有寫進 affinity | 未驗證。這次沒有重跑 `--draw-test` |
| 上一輪 D：執行中 Colleo 防截圖 | 通過。上一輪桌面圖沒有 Colleo 視窗，`--running` 都是 `KEPT OUT`。通知區圖示不算缺陷。見 `qa/screenshots/8519645-d-settings-hidden.png` 與 `qa/screenshots/8519645-d-desktop-after-task.png` |
| 上一輪新 bug：重錄目前已綁定的開啟快捷鍵時，Ctrl+Alt+Space 會先打開 Colleo 列 | 已修好。這次 C.1 按 Change 再按 Ctrl+Alt+Space，列沒有打開，`Press keys` 結束，設定不變 |

## 新 bug

這次指定項目沒有新 bug。

## 未驗證

- 真的 Windows 10/11 上的防截圖保護
- 這次沒有重跑的執行中防截圖、`--draw-test`、`--show-in-captures`
- WSL 2 與沙盒
- 多螢幕
- 其他縮放比例
- 麥克風
- 同事與任務委派
- Team chat 拖到左緣是否貼齊
- 桌面 `e2e_windows`
- Settings 拖到左緣是否貼齊
- 圖形介面裡對真實任務連按兩次 Esc

## 要在真的 Windows 10/11 上補測

這台是 Windows Server 2022，單一 1024×768、100% 縮放。下列項目要在真的 Windows 10/11 補測：

- 防截圖保護
- 不同縮放比例
- 多螢幕
- WSL 2 沙盒
- 麥克風
- 同事與任務委派

## 項目總表

| 項目 | 結果 |
|---|---|
| MSI 建置與安裝 | 通過 |
| A 隔離鎖 `lock OK` | 通過 |
| B `test_the_lock_holds_here` | 通過（有執行，沒有略過） |
| C.1 重錄目前的 Ctrl+Alt+Space | 通過 |
| C.2 錄到 Push to talk 的 Ctrl+Space | 通過 |
| C.3 錄完後 Ctrl+Alt+Space 打開列 | 通過 |
| D pytest | 通過 |
| D cargo test | 通過 |
| 上一輪 D 執行中 Colleo 防截圖 | 通過（圖裡沒有 Colleo 視窗） |
| 真的 Windows 10/11 防截圖保護 | 未驗證 |
