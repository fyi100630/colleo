# Colleo Windows 驗收報告

- 驗收時間：2026-12-26（台北時間）
- 分支：`windows-app`
- Commit：`0d35d9d79874658e8aea086761312da2e30ebee2`（`Windows: say and test which windows go to a place at an edge`）
- 套件：`Colleo-0.9.1-x64.msi`
- MSI SHA-256：`69E2429DEB5F38BF1A6EC382E516BC518DC70909192E06E72510E7D5E1A50319`
- 機器：Windows Server 2022，單一顯示器 `VDD by MTT`，1024×768，縮放 100%
- 範圍：只驗收，未改產品程式碼

本報告只記錄 `0d35d9d` 這一版的結果。上一份報告驗的是 `cafcb5a`。

## 環境

| 項目 | 版本 |
|---|---|
| Python | 3.13.17 x64 |
| Rust | 1.98.1 |
| PowerShell | 7.5.4 |
| Node.js | v22.24.0 |
| Git | 2.56.1.windows.1 |
| .NET SDK | 8.0.428 |
| MSVC | VS Build Tools 2022 |

這台 VM 沒有巢狀虛擬化。`wsl --status` 結束碼 50，WSL 2 無法完成。

## 建置與安裝

`git log -1` 為 `0d35d9d79874658e8aea086761312da2e30ebee2`。

指令：

```powershell
pwsh clients/windows/packaging/build-msi.ps1 -HostPython python
```

結果：**通過**。安裝前移除舊版，再以系統管理員靜默安裝這一版 MSI。之後有 `C:\Program Files\Colleo\app\Colleo.exe`。

## 這次指定項目

每一項只標 **通過**、**失敗** 或 **未驗證**。通過都附證據。

### A. 繪圖診斷

**通過**（診斷已跑完，主畫面用的透明視窗看得到）

先完全結束 Colleo，再執行：

```powershell
Start-Process "C:\Program Files\Colleo\app\Colleo.exe" -ArgumentList "--draw-test=$env:TEMP\draw.txt" -Wait
Get-Content "$env:TEMP\draw.txt"
```

完整輸出：

```text
Colleo 0.9.1, Electron 45.8.2, 10.0.20348, no session name
gpu_compositing: disabled_software
features: {"2d_canvas":"unavailable_software","direct_rendering_display_compositor":"disabled_off_ok","gpu_compositing":"disabled_software","multiple_raster_threads":"enabled_on","opengl":"disabled_off","rasterization":"disabled_software","raw_draw":"disabled_off_ok","skia_graphite":"disabled_off","trees_in_viz":"disabled_off","video_decode":"disabled_software","video_encode":"disabled_software","webgl":"unavailable_software","webgpu":"unavailable_software","webnn":"unavailable_software"}
card: [{"active":false,"deviceId":140,"deviceString":"Microsoft Basic Render Driver","driverVersion":"10.0.20348.5756","gpuPreference":0,"revision":0,"subSysId":0,"vendorId":5140},{"active":false,"deviceId":140,"deviceString":"Microsoft Basic Render Driver","driverVersion":"10.0.20348.5756","gpuPreference":0,"revision":0,"subSysId":0,"vendorId":5140},{"active":false,"deviceId":140,"deviceString":"Microsoft Basic Render Driver","driverVersion":"10.0.20348.5756","gpuPreference":0,"revision":0,"subSysId":0,"vendorId":5140}]
displays: [[{"x":0,"y":0,"width":1024,"height":768},1]]

SEEN       opaque, no frame
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[255,0,255],"corner":[32,32,32]}
    then   {"visible":true,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[0,255,0],"corner":[32,32,32]}
SEEN       opaque, cut to a shape (--no-transparency)
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[255,0,255],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[0,255,0],"corner":[0,165,247]}
SEEN       see-through
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[255,0,255],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[0,255,0],"corner":[0,165,247]}
SEEN       see-through, lets clicks through
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","TRANSPARENT","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[255,0,255],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","TRANSPARENT","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[0,255,0],"corner":[0,165,247]}
SEEN       see-through, let clicks through and takes them again
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[255,0,255],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[0,255,0],"corner":[0,165,247]}
NOT SEEN   see-through, setOpacity(1)
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":{"alpha":255,"flags":2},"middle":[1,166,246],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":{"alpha":255,"flags":2},"middle":[1,166,246],"corner":[0,165,247]}
NOT SEEN   see-through, lets clicks through, setOpacity(1)
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","TRANSPARENT","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":{"alpha":255,"flags":2},"middle":[1,166,246],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","TRANSPARENT","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":{"alpha":255,"flags":2},"middle":[1,166,246],"corner":[0,165,247]}
SEEN       see-through, as Colleo makes its windows
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[255,0,255],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[0,255,0],"corner":[0,165,247]}
SEEN       see-through, kept out of captures (must be missing)
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[255,0,255],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[0,255,0],"corner":[0,165,247]}

done
```

`see-through, as Colleo makes its windows` 為 `SEEN`。`setOpacity(1)` 的兩項為 `NOT SEEN`。最後一項名稱寫 `must be missing`，這次仍是 `SEEN`，而且 `affinity` 仍是 `none`。診斷用 `GetPixel` 讀螢幕像素，本機看得到視窗本身不能單獨證明擷取排除失敗；`affinity` 沒有變成 `WDA_EXCLUDEFROMCAPTURE` 另列在新發現。

### B. 畫面

**通過**

```powershell
& "C:\Program Files\Colleo\app\Colleo.exe" --show-in-captures
```

設定精靈、Colleo 列、Settings 每一頁都看得到。沒有再改用 `--no-transparency`。

- 設定精靈：`qa/screenshots/0d35d9d-01-wizard.png`
- Colleo 列：`qa/screenshots/0d35d9d-02-bar.png`
- General：`qa/screenshots/0d35d9d-03-settings-general.png`
- Models：`qa/screenshots/0d35d9d-04-settings-models.png`
- Voice：`qa/screenshots/0d35d9d-05-settings-voice.png`
- Safety & Privacy：`qa/screenshots/0d35d9d-06-settings-safety.png`
- Colleagues：`qa/screenshots/0d35d9d-07-settings-colleagues.png`
- Browser：`qa/screenshots/0d35d9d-08-settings-browser.png`
- Phone & iPad：`qa/screenshots/0d35d9d-09-settings-phone.png`
- More 展開：`qa/screenshots/0d35d9d-10-settings-more.png`
- Sandboxes：`qa/screenshots/0d35d9d-11-settings-sandboxes.png`
- Memory：`qa/screenshots/0d35d9d-12-settings-memory.png`
- Screens：`qa/screenshots/0d35d9d-13-settings-screens.png`
- Shortcuts：`qa/screenshots/0d35d9d-14-settings-shortcuts.png`

Your team 也可見：`qa/screenshots/0d35d9d-20-your-team.png`。

### C. Colleo 列

**通過**

後面放 Notepad。連續 10 次：

- 點列上的計畫按鈕：10/10 有反應。橘色像素從 0 變 14、再從 14 變 0，交替出現。第 1 次見 `qa/screenshots/0d35d9d-bar-btn-1.png`，第 10 次見 `qa/screenshots/0d35d9d-bar-btn-10.png`。
- 點列下方空白處：10/10 點到後面的 Notepad，前景變成 `notepad|Untitled - Notepad`。第 1 次見 `qa/screenshots/0d35d9d-bar-through-1.png`，第 10 次見 `qa/screenshots/0d35d9d-bar-through-10.png`。點空白後列會收合，下一次先用 Ctrl+Alt+Space 再開。

### D. 隔離鎖

**通過**

```powershell
& "C:\Program Files\Colleo\brain\python\python.exe" -I -m colleo.team.lock_windows
```

結束碼 0。第一行是 `lock OK`。全文沒有 `OPEN`。

完整輸出：

```text
lock OK
--- the folders of a colleague
C:\Users\Docker\AppData\Local\ColleoWork\lock\colleague\work
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:AI(A;OICI;0x1301bf;;;S-1-5-21-1179207750-1380930381-1281311563-4207)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)S:AI(ML;OICI;NW;;;LW)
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
ok    it is on a desktop of its own: ColleoLock2652
ok    it cannot steer Explorer
ok    it is at the low level
--- the folders of a chore
C:\Users\Docker\AppData\Local\ColleoWork\lock\chore\work
  O:S-1-5-21-2318093728-1308649824-1884992798-1000D:AI(A;OICI;0x1301bf;;;S-1-5-21-1179207750-1380930381-1281311563-4207)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;S-1-5-21-2318093728-1308649824-1884992798-1000)S:AI(ML;OICI;NW;;;LW)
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
ok    it is on a desktop of its own: ColleoLock3856
ok    it cannot steer Explorer
ok    it is at the low level
the lock did not let cmd.exe start
```

### E. 用真的鎖跑測試

**失敗**

```powershell
$env:COLLEO_APPRUN = "C:\Program Files\Colleo\bin\colleo-windows.exe"
python -m pytest -p no:cacheprovider tests/test_team_lock_windows.py -v
Remove-Item Env:COLLEO_APPRUN
```

`test_the_lock_holds_here` 有執行，沒有被略過。結果失敗。同一項再跑一次仍失敗。

```text
tests\test_team_lock_windows.py ...ss...F                                [100%]
FAILED tests/test_team_lock_windows.py::test_the_lock_holds_here
=================== 1 failed, 6 passed, 2 skipped in 1.23s ====================
```

失敗內容：`copy\in.txt` 不存在。stderr 顯示鎖裡的 PowerShell 把 `in.txt` 寫到 `C:\Windows\System32\WindowsPowerShell\v1.0\in.txt`，並被拒絕；寫到測試暫存的 `out.txt` 也被拒絕。測試有把 `cwd` 設成 `copy`。

### F. 同事和任務委派

**未驗證**

Your team 寫 Claude Code、Codex、AGY 都還沒就緒。後來為了找 Team chat，按了 Claude Code 的 Set up。安裝完成後畫面變成 `Sign in with your Claude account.`，並打開 Claude 登入頁。見 `qa/screenshots/0d35d9d-22-claude-setup-progress.png`。沒有輸入帳號、密碼或 token，登入頁已關掉。

`claude auth status`：

```json
{
  "loggedIn": false,
  "authMethod": "none",
  "apiProvider": "firstParty"
}
```

PATH 沒有 `codex`、`agy`。同事與任務委派沒有測。

### G. 收回鎖留下的權限

**通過**

```powershell
& "C:\Program Files\Colleo\brain\python\python.exe" -I -m colleo.team.lock_windows --undo
```

`$LASTEXITCODE` 為 0。`$env:USERPROFILE\.claude` 存在。`icacls` 與 `icacls /T` 都沒有出現 `S-1-5-21-1179207750-1380930381-1281311563-4207`。`.claude` 本身的權限是：

```text
C:\Users\Docker\.claude NT AUTHORITY\SYSTEM:(I)(OI)(CI)(F)
                        BUILTIN\Administrators:(I)(OI)(CI)(F)
                        WINDOWS-V7972LV\Docker:(I)(OI)(CI)(F)
                        Mandatory Label\Medium Mandatory Level:(OI)(CI)(NW)
```

### H. 團隊聊天貼齊

**未驗證**

Team chat 視窗沒有打開。Your team 在還沒有同事時只顯示 Meet your team，沒有 Chat 按鈕。Claude Code 已裝好但未登入，Codex 與 AGY 不在這台。見 `qa/screenshots/0d35d9d-23-after-cancel-login.png`。

另外拖了兩個不是 Team chat 的視窗，只作對照：

- Settings 從 `856x668+84+30` 拖到左緣中段後變成 `856x668+-399+295`，大小不變，沒有貼齊。設定視窗是固定大小，這是正常的。見 `qa/screenshots/0d35d9d-29-settings-before-drag.png`、`qa/screenshots/0d35d9d-30-settings-after-drag.png`。
- Your team 從標題列拖到左緣中段後變成 `1076x728+-432+290`，沒有貼齊左半邊。見 `qa/screenshots/0d35d9d-28-team-after-real-drag.png`。這台工作區寬 1024，左半邊是 512；Your team 的最小寬度是 980，半邊比它能縮到的寬度更窄。這不是指定的 Team chat 測試。

### I. 自動測試

**通過**

```powershell
python -m pytest -p no:cacheprovider
```

5625 passed，459 skipped，814.20s。這次沒有設 `COLLEO_APPRUN`。真鎖那一項依 E 另外跑。

```powershell
cargo test --locked --manifest-path clients/Cargo.toml
```

432 passed，0 failed，1 ignored。結束碼 0。當時未設 `COLLEO_WINDOWS_E2E=1`。

### `--quit`

這次指定清單沒有單列，但上次缺陷要重標，所以補測一次。

```powershell
& "C:\Program Files\Colleo\app\Colleo.exe" --quit
```

8 秒後 Colleo 與 colleo-windows 都消失。見 `qa/screenshots/0d35d9d-31-after-quit.png`。

## 上次缺陷

| 上次缺陷 | 這次 |
|---|---|
| 1. 隔離鎖失敗 | 已修好。D 的第一行是 `lock OK`，刪除與移動會左右自己代理的檔案都是 Access denied。E 的真鎖測試另以新缺陷列出 |
| 2. 視窗畫不出來，點擊會穿透 | 已修好。`--show-in-captures` 看得到精靈、Settings 每一頁與 Colleo 列。列上按鈕 10/10 有反應，列下空白 10/10 點到後面的 Notepad |
| 3. `--quit` 造成主行程例外，程式沒有結束 | 已修好。這次再測一次，8 秒內結束 |
| 4. 重錄快捷鍵時空白鍵沒有記成 Space | 未驗證。Shortcuts 頁看得到 `Ctrl + Alt + Space`，這次沒有重錄 |
| 5. pytest 有 9 項失敗 | 已修好。完整 pytest 為 5625 passed |
| 6. 完整 `e2e_windows` 以 ACCESS_VIOLATION 結束 | 未驗證。這次沒有重跑桌面 e2e |
| 7. 設定精靈超出螢幕上緣 | 已修好。精靈完整出現在 1024×768 畫面內 |
| 上次新缺陷：Settings 拖到左緣不會貼齊 | 這次依指示，設定視窗是固定大小，不貼齊是正常的。實測停在 `-399,295,856x668` |

## 新發現

### 新缺陷 1：真鎖測試裡，鎖住的 PowerShell 沒有在指定的工作資料夾寫檔

- 嚴重度：高
- 重現：設 `COLLEO_APPRUN` 後跑 `tests/test_team_lock_windows.py`。已重現兩次。
- 預期：`test_the_lock_holds_here` 在 `copy` 寫出 `in.txt`，且不能在外面寫出 `out.txt`。
- 實際：測試有執行、沒有略過，但失敗。`copy\in.txt` 不存在。PowerShell 改去寫 `C:\Windows\System32\WindowsPowerShell\v1.0\in.txt`，並得到 Access denied。

D 的探測指令仍印出 `lock OK`。這項失敗出在 E 指定的真鎖測試。

### 新發現 2：`--draw-test` 最後一項的擷取排除沒有寫進 affinity

- 嚴重度：中
- 重現：完全結束 Colleo 後跑 `--draw-test`。
- 預期：名稱寫 `kept out of captures (must be missing)` 的視窗應從擷取裡消失，`affinity` 應為 `WDA_EXCLUDEFROMCAPTURE`。
- 實際：該項為 `SEEN`，`affinity` 仍是 `none`。診斷讀的是螢幕像素，本機畫面上看得到不能單獨當成擷取失敗；`affinity` 沒有設上是這次看得到的結果。

## 未驗證

- WSL 2 與沙盒：這台沒有巢狀虛擬化，`wsl --status` 結束碼 50
- 多螢幕
- 其他縮放比例
- 麥克風：這次沒有重測內建語音辨識的實際聽寫
- 同事與任務委派：Claude Code 未登入，Codex 與 AGY 不在這台
- Team chat 拖到左緣是否貼齊：視窗打不開
- 重錄 Ctrl+Alt+Space
- 桌面 `e2e_windows`
- 圖形介面裡對真實任務連按兩次 Esc
- 真的 Windows 10/11

## 要在真的 Windows 10/11 上補測

這台是 Windows Server 2022，單一 1024×768、100% 縮放，使用虛擬顯示驅動，且沒有巢狀虛擬化。下列項目要在真的 Windows 10/11 補測：

- 不同縮放比例
- 多螢幕與 Screens 頁
- WSL 2 沙盒
- 麥克風與內建語音辨識
- 同事與任務委派（須先登入 Claude Code 或 Codex）
- Team chat 拖到左緣是否貼齊左半邊
- `--draw-test` 最後一項的擷取排除

## 項目總表

| 項目 | 結果 |
|---|---|
| MSI 建置與安裝 | 通過 |
| A 繪圖診斷 | 通過（主畫面用的透明視窗為 SEEN） |
| B `--show-in-captures` 看得到精靈、設定每一頁、Colleo 列 | 通過 |
| C 列上按鈕 | 通過（10/10） |
| C 列下空白點到後面的視窗 | 通過（10/10） |
| D 隔離鎖 `lock OK` | 通過 |
| E `test_the_lock_holds_here` | 失敗（有執行，沒有略過） |
| F 同事 | 未驗證 |
| F 任務委派 | 未驗證 |
| G `--undo` 與 `.claude` 權限 | 通過 |
| H Team chat 貼齊 | 未驗證 |
| I pytest | 通過 |
| I cargo test | 通過 |
| `--quit` | 通過 |
| 沙盒 / WSL 2 | 未驗證 |
| 多螢幕 | 未驗證 |
| 其他縮放 | 未驗證 |
| 麥克風 | 未驗證 |
| 真的 Windows 10/11 | 未驗證 |
