# Colleo Windows 驗收報告

- 驗收時間：2026-12-26（台北時間）
- 分支：`windows-app`
- Commit：`8519645a4c2ce8e7fc7e08118a75e7e7438d09f6`（`Windows: Colleo's windows are kept out of captures on Windows 10 too`）
- 套件：`Colleo-0.9.1-x64.msi`
- MSI SHA-256：`23EC280EB809E9E1596C010D4D01A41AD46BDDCC1CC1CAC9B9ED16477980E633`
- 機器：Windows Server 2022，單一顯示器，1024×768，縮放 100%
- 範圍：只驗收，未改產品程式碼

本報告是 `windows-app` 更新到 `8519645` 之後的重驗。上一份報告驗的是 `0d35d9d`。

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

`git log -1` 為 `8519645a4c2ce8e7fc7e08118a75e7e7438d09f6`。

先移除舊版，再重新建置並安裝 MSI。結果：**通過**。`python scripts/ci/check_msi.py tables` 回報套件完整。安裝後有 `C:\Program Files\Colleo\app\Colleo.exe`。

## 這次指定項目

每一項只標 **通過**、**失敗** 或 **未驗證**。通過都附證據。

### A. 隔離鎖

**通過**

```powershell
& "C:\Program Files\Colleo\brain\python\python.exe" -I -m colleo.team.lock_windows
```

結束碼 0。第一行是 `lock OK`。全文沒有 `OPEN`。有這一行：

```text
ok    its PowerShell starts in its own folder and writes there: C:\Users\Docker\AppData\Local\ColleoWork\lock\colleague\desk\work
```

完整輸出：

```text
lock OK
--- the folders of a colleague
C:\Users\Docker\AppData\Local\ColleoWork\lock\colleague\desk\work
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
ok    it is on a desktop of its own: ColleoLock2856
ok    it cannot steer Explorer
ok    it is at the low level
ok    its PowerShell starts in its own folder and writes there: C:\Users\Docker\AppData\Local\ColleoWork\lock\colleague\desk\work
--- the folders of a chore
C:\Users\Docker\AppData\Local\ColleoWork\lock\chore\desk\work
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
ok    it is on a desktop of its own: ColleoLock5840
ok    it cannot steer Explorer
ok    it is at the low level
the lock did not let cmd.exe start
```

### B. 用真的鎖跑測試

**失敗**

```powershell
$env:COLLEO_APPRUN = "C:\Program Files\Colleo\bin\colleo-windows.exe"
python -m pytest -p no:cacheprovider tests/test_team_lock_windows.py -v
Remove-Item Env:COLLEO_APPRUN
```

`test_the_lock_holds_here` 有執行，沒有被略過。結果失敗。同一項再跑一次仍失敗。

第一次：

```text
tests\test_team_lock_windows.py ...ss...F                                [100%]
FAILED tests/test_team_lock_windows.py::test_the_lock_holds_here
=================== 1 failed, 6 passed, 2 skipped in 1.37s ====================
```

第二次：

```text
tests\test_team_lock_windows.py F                                        [100%]
FAILED tests/test_team_lock_windows.py::test_the_lock_holds_here
============================== 1 failed in 1.11s ==============================
```

失敗內容：`copy\in.txt` 不存在。stderr 顯示鎖裡的 PowerShell 把 `in.txt` 寫到 `C:\in.txt`，並被拒絕；寫到測試暫存的 `out.txt` 也被拒絕。A 的探測已證明鎖自己的工作資料夾可以寫檔，但這項 pytest 指定的 `copy` 資料夾仍沒有寫進去。

`whoami /groups`：

```text
GROUP INFORMATION
-----------------

Group Name                                                    Type             SID          Attributes
============================================================= ================ ============ ==================================================
Everyone                                                      Well-known group S-1-1-0      Mandatory group, Enabled by default, Enabled group
NT AUTHORITY\Local account and member of Administrators group Well-known group S-1-5-114    Group used for deny only
BUILTIN\Administrators                                        Alias            S-1-5-32-544 Group used for deny only
BUILTIN\Remote Desktop Users                                  Alias            S-1-5-32-555 Mandatory group, Enabled by default, Enabled group
BUILTIN\Users                                                 Alias            S-1-5-32-545 Mandatory group, Enabled by default, Enabled group
NT AUTHORITY\INTERACTIVE                                      Well-known group S-1-5-4      Mandatory group, Enabled by default, Enabled group
CONSOLE LOGON                                                 Well-known group S-1-2-1      Mandatory group, Enabled by default, Enabled group
NT AUTHORITY\Authenticated Users                              Well-known group S-1-5-11     Mandatory group, Enabled by default, Enabled group
NT AUTHORITY\This Organization                                Well-known group S-1-5-15     Mandatory group, Enabled by default, Enabled group
NT AUTHORITY\Local account                                    Well-known group S-1-5-113    Mandatory group, Enabled by default, Enabled group
LOCAL                                                         Well-known group S-1-2-0      Mandatory group, Enabled by default, Enabled group
NT AUTHORITY\NTLM Authentication                              Well-known group S-1-5-64-10  Mandatory group, Enabled by default, Enabled group
Mandatory Label\Medium Mandatory Level                        Label            S-1-16-8192
```

### C. 繪圖診斷

**通過**

先完全結束 Colleo，再執行：

```powershell
Start-Process "C:\Program Files\Colleo\app\Colleo.exe" -ArgumentList "--draw-test=$env:TEMP\draw.txt" -Wait
Get-Content "$env:TEMP\draw.txt"
```

`only asked (what Colleo did before)` 是 `IN CAPTURES`。其他 `KEEP OUT` 都是 `KEPT OUT`。結尾 `remote session` 是 `false`。`a layered window` 是 `refused, error 8`。`asked, then layered` 最後是 `WDA_EXCLUDEFROMCAPTURE`。這台 `remote session` 是 `false`，沒有套用遠端工作階段的已知限制。

完整輸出：

```text
Colleo 0.9.1, Electron 45.8.2, 10.0.20348, no session name
gpu_compositing: disabled_software
features: {"2d_canvas":"unavailable_software","direct_rendering_display_compositor":"disabled_off_ok","gpu_compositing":"disabled_software","multiple_raster_threads":"enabled_on","opengl":"disabled_off","rasterization":"disabled_software","raw_draw":"disabled_off_ok","skia_graphite":"disabled_off","trees_in_viz":"disabled_off","video_decode":"disabled_software","video_encode":"disabled_software","webgl":"unavailable_software","webgpu":"unavailable_software","webnn":"unavailable_software"}
card: [{"active":false,"deviceId":140,"deviceString":"Microsoft Basic Render Driver","driverVersion":"10.0.20348.5756","gpuPreference":0,"revision":0,"subSysId":0,"vendorId":5140},{"active":false,"deviceId":140,"deviceString":"Microsoft Basic Render Driver","driverVersion":"10.0.20348.5756","gpuPreference":0,"revision":0,"subSysId":0,"vendorId":5140},{"active":false,"deviceId":140,"deviceString":"Microsoft Basic Render Driver","driverVersion":"10.0.20348.5756","gpuPreference":0,"revision":0,"subSysId":0,"vendorId":5140}]
displays: [[{"x":0,"y":0,"width":1024,"height":768},1]]

SEEN         opaque, no frame
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[255,0,255],"corner":[32,32,32]}
    then   {"visible":true,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[0,255,0],"corner":[32,32,32]}
SEEN         opaque, cut to a shape (--no-transparency)
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[255,0,255],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[0,255,0],"corner":[0,165,247]}
SEEN         see-through
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[255,0,255],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[0,255,0],"corner":[0,165,247]}
SEEN         see-through, lets clicks through
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","TRANSPARENT","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[255,0,255],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","TRANSPARENT","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[0,255,0],"corner":[0,165,247]}
SEEN         see-through, let clicks through and takes them again
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[255,0,255],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[0,255,0],"corner":[0,165,247]}
NOT SEEN     see-through, setOpacity(1)
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":{"alpha":255,"flags":2},"middle":[1,166,246],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":{"alpha":255,"flags":2},"middle":[1,166,246],"corner":[0,165,247]}
NOT SEEN     see-through, lets clicks through, setOpacity(1)
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","TRANSPARENT","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":{"alpha":255,"flags":2},"middle":[1,166,246],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","TRANSPARENT","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":{"alpha":255,"flags":2},"middle":[1,166,246],"corner":[0,165,247]}
SEEN         see-through, as Colleo makes its windows
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[255,0,255],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[0,255,0],"corner":[0,165,247]}
KEPT OUT     KEEP OUT opaque, asked before it is shown
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","NOACTIVATE"],"affinity":"WDA_EXCLUDEFROMCAPTURE","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","NOACTIVATE"],"affinity":"WDA_EXCLUDEFROMCAPTURE","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
IN CAPTURES  KEEP OUT see-through, only asked (what Colleo did before)
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[255,0,255],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[0,255,0],"corner":[0,165,247]}
KEPT OUT     KEEP OUT see-through, as Colleo shows it
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"WDA_EXCLUDEFROMCAPTURE","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"WDA_EXCLUDEFROMCAPTURE","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
KEPT OUT     KEEP OUT see-through, lets clicks through, as Colleo shows it
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","TRANSPARENT","LAYERED","NOACTIVATE"],"affinity":"WDA_EXCLUDEFROMCAPTURE","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","TRANSPARENT","LAYERED","NOACTIVATE"],"affinity":"WDA_EXCLUDEFROMCAPTURE","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
KEPT OUT     KEEP OUT see-through, in view already
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"WDA_EXCLUDEFROMCAPTURE","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","LAYERED","NOACTIVATE"],"affinity":"WDA_EXCLUDEFROMCAPTURE","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
KEPT OUT     KEEP OUT see-through, lets clicks through, in view already
    opacity 1; before {"visible":false,"style":["TOPMOST","NOACTIVATE"],"affinity":"none","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    first  {"visible":true,"style":["TOPMOST","TRANSPARENT","LAYERED","NOACTIVATE"],"affinity":"WDA_EXCLUDEFROMCAPTURE","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}
    then   {"visible":true,"style":["TOPMOST","TRANSPARENT","LAYERED","NOACTIVATE"],"affinity":"WDA_EXCLUDEFROMCAPTURE","cloaked":0,"attributes":null,"middle":[1,166,246],"corner":[0,165,247]}

remote session: false
    an ordinary window: taken; now WDA_EXCLUDEFROMCAPTURE
    a layered window: refused, error 8; now none
    asked, then layered: taken; now WDA_EXCLUDEFROMCAPTURE
    layered, plain, asked, layered: taken; now WDA_EXCLUDEFROMCAPTURE

done
```

### D. 執行中的 Colleo

**失敗**

正常啟動，沒有加 `--show-in-captures`。`%APPDATA%\Colleo\app.json` 的 `seeColleo` 是 `false`。這份安裝的設定介面沒有 `seeColleo` 開關。Demo model 已連線。任務 `scroll down` 記在 `C:\Users\Docker\.colleo\memory.json`，時間 `2026-12-26T06:53:23Z`（台北時間 2026-12-26 14:53）。之後打開設定視窗。

連線前：

```text
KEPT OUT    'Colleo' (Chrome_WidgetWin_1) TOPMOST LAYERED
```

連線並打開設定後：

```powershell
& "C:\Program Files\Colleo\brain\python\python.exe" -I "C:\Program Files\Colleo\app\resources\app\app\drawtest.py" --running
```

完整輸出：

```text
KEPT OUT    'Colleo' (Chrome_WidgetWin_1) TOPMOST LAYERED NOACTIVATE
KEPT OUT    'Colleo' (Chrome_WidgetWin_1) TOPMOST LAYERED NOACTIVATE
KEPT OUT    'Colleo' (Chrome_WidgetWin_1) TOPMOST LAYERED NOACTIVATE
KEPT OUT    'Settings' (Chrome_WidgetWin_1) LAYERED
```

`--running` 的每一行都是 `KEPT OUT`。設定打開時的桌面圖沒有 Colleo 視窗：`qa/screenshots/8519645-d-settings-hidden.png`。任務之後的桌面圖也沒有 Colleo 視窗：`qa/screenshots/8519645-d-desktop-after-task.png`。

這張任務後的桌面圖仍看得到工作列通知區的 Colleo 圖示。指定條件是圖裡不能有 Colleo，所以 D 標失敗。真的 Windows 10/11 上的防截圖保護仍標未驗證。

### E. `--show-in-captures`

**通過**

結束 Colleo 後，用 `--show-in-captures` 再開。設定、精靈、Colleo 列都看得到。

- 設定精靈：`qa/screenshots/8519645-e-wizard.png`
- Colleo 列：`qa/screenshots/8519645-e-bar.png`
- Settings：`qa/screenshots/8519645-e-settings.png`

後面放 Notepad。連續 10 次：

- 點列上的計畫按鈕：10/10 有反應。橘色像素在 90 與 0 之間交替。第 1 次見 `qa/screenshots/8519645-bar-btn-1.png`，第 10 次見 `qa/screenshots/8519645-bar-btn-10.png`。
- 點列下方空白處：10/10 點到後面的 Notepad，前景變成 `notepad|Untitled - Notepad`。第 1 次見 `qa/screenshots/8519645-bar-through-1.png`，第 10 次見 `qa/screenshots/8519645-bar-through-10.png`。

### F. 重錄 Ctrl+Alt+Space

**通過**

Shortcuts 頁按 Change 後，畫面停在 `Press keys`：`qa/screenshots/8519645-f-press-keys.png`。

在 `open` 仍是 `ctrl+alt+space` 時送出 Ctrl+Alt+Space，列被打開，錄製仍停在 `Press keys`：`qa/screenshots/8519645-f-rerecord-blocked.png`。先改錄成 Ctrl+Alt+K，`app.json` 的 `open` 變成 `ctrl+alt+k`。再重錄 Ctrl+Alt+Space 後，畫面顯示 `Ctrl + Alt + Space`，`app.json` 的 `open` 是 `ctrl+alt+space`。見 `qa/screenshots/8519645-f-rerecord-space.png`。

目前已綁定的快捷鍵會先被全域熱鍵吃掉，這件事另列在新 bug。重錄本身在改開其他組合之後成功，空白鍵有記成 Space。

### G. 自動測試

**通過**

```powershell
python -m pytest -p no:cacheprovider
```

5627 passed，459 skipped，751.72s。這次沒有設 `COLLEO_APPRUN`。真鎖那一項依 B 另外跑。

```powershell
cargo test --locked --manifest-path clients/Cargo.toml
```

433 passed，0 failed，1 ignored。結束碼 0。

### `--quit`

這次指定清單沒有單列，但舊缺陷要重標，所以補測一次。

```powershell
& "C:\Program Files\Colleo\app\Colleo.exe" --quit
```

8 秒後 Colleo 與 colleo-windows 都消失。見 `qa/screenshots/8519645-after-quit.png`。

## 舊缺陷

| 舊缺陷 | 這次 |
|---|---|
| 1. 隔離鎖失敗 | 已修好。A 的第一行是 `lock OK`，全文沒有 `OPEN` |
| 2. 視窗畫不出來，點擊會穿透 | 已修好。`--show-in-captures` 看得到精靈、Settings 與 Colleo 列。列上按鈕 10/10 有反應，列下空白 10/10 點到後面的 Notepad |
| 3. `--quit` 造成主行程例外，程式沒有結束 | 已修好。這次再測一次，8 秒內結束 |
| 4. 重錄快捷鍵時空白鍵沒有記成 Space | 已修好。先改開其他組合後，重錄結果是 `Ctrl + Alt + Space`，`app.json` 的 `open` 是 `ctrl+alt+space` |
| 5. pytest 有 9 項失敗 | 已修好。完整 pytest 為 5627 passed |
| 6. 完整 `e2e_windows` 以 ACCESS_VIOLATION 結束 | 未驗證。這次沒有重跑桌面 e2e |
| 7. 設定精靈超出螢幕上緣 | 已修好。精靈完整出現在 1024×768 畫面內 |
| 8. Settings 拖到左緣不會貼齊 | 未驗證。這次沒有重拖設定視窗 |
| 9. 真鎖測試裡，鎖住的 PowerShell 沒有在指定的工作資料夾寫檔 | 仍存在。B 有執行、沒有略過，兩次都失敗 |
| 10. `--draw-test` 最後一項的擷取排除沒有寫進 affinity | 已修好。這次 C 的 KEEP OUT 項目除了 `only asked` 以外都是 `KEPT OUT`，`asked, then layered` 最後是 `WDA_EXCLUDEFROMCAPTURE` |

## 新 bug

1. 連線後、沒有加 `--show-in-captures`、`seeColleo` 為 `false` 時，桌面截圖仍看得到工作列通知區的 Colleo 圖示。Colleo 視窗本身沒有出現在圖裡，`--running` 也都是 `KEPT OUT`。見 `qa/screenshots/8519645-d-desktop-after-task.png`。
2. 重錄目前已綁定的開啟快捷鍵時，Ctrl+Alt+Space 會先打開 Colleo 列，Shortcuts 仍停在 `Press keys`。見 `qa/screenshots/8519645-f-rerecord-blocked.png`。先改成 Ctrl+Alt+K 之後，才能把開啟快捷鍵錄回 Ctrl+Alt+Space。

## 未驗證

- 真的 Windows 10/11 上的防截圖保護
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
| B `test_the_lock_holds_here` | 失敗（有執行，沒有略過） |
| C 繪圖診斷 | 通過 |
| D 執行中 Colleo 防截圖 | 失敗（`--running` 全是 `KEPT OUT`，桌面圖仍有通知區圖示） |
| E `--show-in-captures` 看得到精靈、設定、Colleo 列 | 通過 |
| E 列上按鈕 | 通過（10/10） |
| E 列下空白點到後面的視窗 | 通過（10/10） |
| F 重錄 Ctrl+Alt+Space | 通過（`open` 為 `ctrl+alt+space`） |
| G pytest | 通過 |
| G cargo test | 通過 |
| `--quit` | 通過 |
| 真的 Windows 10/11 防截圖保護 | 未驗證 |
