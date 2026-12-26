//! How Windows keeps the lock of `locked.rs`. Four of its own walls, each for
//! something the others leave open:
//!
//! - A restricted token: a write needs a second yes, for a number that only
//!   Colleo gives out (`KEY`), and only the plan's folders give it. For a chore
//!   every access needs that second yes, so the user's files stay closed.
//! - The low integrity level: nothing of the user's own programs can be
//!   steered, no window, no process, no COM server of theirs, and a secret
//!   that is marked "no read up" cannot be read. It alone keeps things from
//!   being deleted or moved: to Windows neither is a write, so `KEY` does not
//!   hold them back.
//! - A desktop of its own: it sees no window and no key, and can type nowhere.
//! - A job: all it starts ends with it. In a chore this program is also its
//!   debugger, because Windows holds every new process still until its debugger
//!   has looked at it: what is not on the list never runs an instruction.
//!
//! `probe` tries from the inside what must not work. The brain runs it before
//! the first colleague, and without its yes none starts.

use std::ffi::c_void;
use std::mem::{size_of, size_of_val};
use std::path::Path;
use std::ptr::null_mut;

use windows::Win32::Foundation::{
    CloseHandle, DBG_CONTINUE, DBG_EXCEPTION_NOT_HANDLED, ERROR_SUCCESS, EXCEPTION_BREAKPOINT, HANDLE,
    HANDLE_FLAG_INHERIT, HLOCAL, INVALID_HANDLE_VALUE, LocalFree, SetHandleInformation, WAIT_OBJECT_0, WIN32_ERROR,
};
use windows::Win32::Security::Authorization::{
    ConvertSecurityDescriptorToStringSecurityDescriptorW, ConvertStringSecurityDescriptorToSecurityDescriptorW,
    ConvertStringSidToSidW, EXPLICIT_ACCESS_W, GRANT_ACCESS, GetNamedSecurityInfoW, NO_MULTIPLE_TRUSTEE,
    SDDL_REVISION_1, SE_FILE_OBJECT, SetEntriesInAclW, SetNamedSecurityInfoW, TRUSTEE_IS_SID, TRUSTEE_IS_UNKNOWN,
    TRUSTEE_W,
};
use windows::Win32::Security::{
    ACE_FLAGS, ACL, AdjustTokenPrivileges, CREATE_RESTRICTED_TOKEN_FLAGS, CreateRestrictedToken,
    DACL_SECURITY_INFORMATION, DISABLE_MAX_PRIVILEGE, GetLengthSid, GetSecurityDescriptorSacl, GetTokenInformation,
    LABEL_SECURITY_INFORMATION, LookupPrivilegeValueW, NO_INHERITANCE, OWNER_SECURITY_INFORMATION,
    PSECURITY_DESCRIPTOR, PSID, SE_CHANGE_NOTIFY_NAME, SE_PRIVILEGE_ENABLED, SECURITY_ATTRIBUTES, SID_AND_ATTRIBUTES,
    SetTokenInformation, TOKEN_ADJUST_DEFAULT, TOKEN_ADJUST_PRIVILEGES, TOKEN_ASSIGN_PRIMARY, TOKEN_DEFAULT_DACL,
    TOKEN_DUPLICATE, TOKEN_GROUPS, TOKEN_MANDATORY_LABEL, TOKEN_PRIVILEGES, TOKEN_QUERY, TOKEN_USER, TokenDefaultDacl,
    TokenIntegrityLevel, TokenLogonSid, TokenUser, WRITE_RESTRICTED,
};
use windows::Win32::Storage::FileSystem::{
    CreateFileW, FILE_FLAG_BACKUP_SEMANTICS, FILE_LIST_DIRECTORY, FILE_SHARE_DELETE, FILE_SHARE_READ, FILE_SHARE_WRITE,
    GETFINALPATHNAMEBYHANDLE_FLAGS, GetFinalPathNameByHandleW, OPEN_EXISTING, WRITE_DAC, WRITE_OWNER,
};
use windows::Win32::System::Com::{
    CLSCTX_LOCAL_SERVER, COINIT_MULTITHREADED, CoCreateInstance, CoInitializeEx, IDispatch,
};
use windows::Win32::System::Console::{GetStdHandle, STD_ERROR_HANDLE, STD_INPUT_HANDLE, STD_OUTPUT_HANDLE};
use windows::Win32::System::Diagnostics::Debug::{
    CREATE_PROCESS_DEBUG_EVENT, ContinueDebugEvent, DEBUG_EVENT, EXCEPTION_DEBUG_EVENT, EXIT_PROCESS_DEBUG_EVENT,
    LOAD_DLL_DEBUG_EVENT, WaitForDebugEventEx,
};
use windows::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, JOB_OBJECT_UILIMIT_DESKTOP,
    JOB_OBJECT_UILIMIT_DISPLAYSETTINGS, JOB_OBJECT_UILIMIT_EXITWINDOWS, JOB_OBJECT_UILIMIT_GLOBALATOMS,
    JOB_OBJECT_UILIMIT_HANDLES, JOB_OBJECT_UILIMIT_READCLIPBOARD, JOB_OBJECT_UILIMIT_SYSTEMPARAMETERS,
    JOB_OBJECT_UILIMIT_WRITECLIPBOARD, JOBOBJECT_BASIC_UI_RESTRICTIONS, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
    JobObjectBasicUIRestrictions, JobObjectExtendedLimitInformation, SetInformationJobObject,
};
use windows::Win32::System::StationsAndDesktops::{
    CloseDesktop, CreateDesktopW, DESKTOP_CONTROL_FLAGS, GetThreadDesktop, GetUserObjectInformationW, HDESK, UOI_NAME,
};
use windows::Win32::System::Threading::{
    CREATE_NO_WINDOW, CREATE_SUSPENDED, CREATE_UNICODE_ENVIRONMENT, CreateProcessAsUserW, DEBUG_PROCESS,
    DeleteProcThreadAttributeList, EXTENDED_STARTUPINFO_PRESENT, GetCurrentProcess, GetCurrentThreadId,
    GetExitCodeProcess, INFINITE, InitializeProcThreadAttributeList, LPPROC_THREAD_ATTRIBUTE_LIST, OpenProcess,
    OpenProcessToken, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, PROCESS_INFORMATION, PROCESS_TERMINATE, PROCESS_VM_WRITE,
    ResumeThread, STARTF_USESTDHANDLES, STARTUPINFOEXW, TerminateProcess, UpdateProcThreadAttribute,
    WaitForSingleObject,
};
use windows::core::{GUID, HSTRING, PCWSTR, PWSTR};

use crate::locked::{Entry, INHERIT, Plan, by_ownership_alone, command_line, gives, level, may_start, relisted};

/// The number for which the plan's folders say the second yes. Nobody has this
/// account: it only means something in a token this program restricted.
const KEY: &str = "S-1-5-21-1179207750-1380930381-1281311563-4207";
const EVERYONE: &str = "S-1-1-0";
const USERS: &str = "S-1-5-32-545";
const RESTRICTED: &str = "S-1-5-12";
const SYSTEM: &str = "S-1-5-18";
const LOW: &str = "S-1-16-4096";
const LOW_LEVEL: u32 = 0x1000;
const MEDIUM_LEVEL: u32 = 0x2000;

/// Read, write, run and delete, as Windows' own "Modify"; not to delete what is
/// inside a folder without a right on the thing itself.
const MODIFY: u32 = 0x0013_01BF;
const READ_RUN: u32 = 0x0012_00A9;
const ALL: u32 = 0x001F_01FF;

type Out<T> = Result<T, String>;

fn said<T>(what: &str, r: windows::core::Result<T>) -> Out<T> {
    r.map_err(|e| format!("{what}: {}", e.message()))
}

fn fine(what: &str, e: WIN32_ERROR) -> Out<()> {
    if e == ERROR_SUCCESS {
        return Ok(());
    }
    Err(format!("{what}: {}", e.to_hresult().message()))
}

/// A SID Windows allocated; given back with this.
struct Sid(PSID);

impl Sid {
    fn new(text: &str) -> Out<Sid> {
        let mut out = PSID::default();
        // SAFETY: a string of ours, and the pointer it is written to.
        said("SID", unsafe { ConvertStringSidToSidW(&HSTRING::from(text), &mut out) })?;
        Ok(Sid(out))
    }
}

impl Drop for Sid {
    fn drop(&mut self) {
        // SAFETY: allocated by ConvertStringSidToSidW, freed once.
        unsafe { LocalFree(Some(HLOCAL(self.0.0))) };
    }
}

struct Handle(HANDLE);

impl Drop for Handle {
    fn drop(&mut self) {
        // SAFETY: a handle this owns.
        let _ = unsafe { CloseHandle(self.0) };
    }
}

// ---- what files say

fn entry(
    sid: PSID,
    mode: windows::Win32::Security::Authorization::ACCESS_MODE,
    rights: u32,
    how: ACE_FLAGS,
) -> EXPLICIT_ACCESS_W {
    EXPLICIT_ACCESS_W {
        grfAccessPermissions: rights,
        grfAccessMode: mode,
        grfInheritance: how,
        Trustee: TRUSTEE_W {
            pMultipleTrustee: null_mut(),
            MultipleTrusteeOperation: NO_MULTIPLE_TRUSTEE,
            TrusteeForm: TRUSTEE_IS_SID,
            TrusteeType: TRUSTEE_IS_UNKNOWN,
            ptstrName: PWSTR(sid.0 as *mut u16),
        },
    }
}

/// The bytes of a list Windows gave, or none.
///
/// # Safety
/// `acl` is null or points to a whole ACL.
unsafe fn bytes<'a>(acl: *const ACL) -> &'a [u8] {
    if acl.is_null() {
        return &[];
    }
    // SAFETY: an ACL names its own size.
    unsafe { std::slice::from_raw_parts(acl as *const u8, (*acl).AclSize as usize) }
}

/// The entries of `KEY` become exactly these; those of everyone else stay.
fn allow(path: &str, ours: &[Entry], key: PSID) -> Out<()> {
    let name = HSTRING::from(path);
    let (mut old, mut whole) = (null_mut::<ACL>(), PSECURITY_DESCRIPTOR::default());
    // SAFETY: pointers Windows fills in; `old` lies in `whole`, which is freed
    // after its last use, and `new` is a whole ACL, aligned as one.
    unsafe {
        let got = GetNamedSecurityInfoW(
            &name,
            SE_FILE_OBJECT,
            DACL_SECURITY_INFORMATION,
            None,
            None,
            Some(&mut old),
            None,
            &mut whole,
        );
        fine(&format!("read the access list of {path}"), got)?;
        let key = std::slice::from_raw_parts(key.0 as *const u8, GetLengthSid(key) as usize);
        let new = relisted(bytes(old), key, ours);
        LocalFree(Some(HLOCAL(whole.0)));
        let new = new.ok_or(format!("{path} has no access list"))?;
        let mut room = vec![0u32; new.len().div_ceil(4)];
        std::ptr::copy_nonoverlapping(new.as_ptr(), room.as_mut_ptr() as *mut u8, new.len());
        let acl = Some(room.as_ptr() as *const ACL);
        let done = SetNamedSecurityInfoW(&name, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION, None, None, acl, None);
        fine(&format!("write the access list of {path}"), done)
    }
}

/// Gives the user by name what they have as the owner. Nobody else gets
/// anything, and where they are named already nothing changes.
fn name_user(path: &str, mask: u32) -> Out<()> {
    name_if(path, mask, |list, user, _| !gives(list, user, mask))
}

/// The same for reading a folder on the way, and only where the list says
/// nothing but "its owner" and that is the user. Every other folder there, such
/// as `C:\Users`, stays as it is.
fn name_owner(path: &str) -> Out<()> {
    name_if(path, READ_RUN, |list, user, owner| {
        owner == user && by_ownership_alone(list, user, READ_RUN)
    })
}

/// `wanted`: of the access list, the user's number and the owner's.
fn name_if(path: &str, mask: u32, wanted: impl Fn(&[u8], &[u8], &[u8]) -> bool) -> Out<()> {
    if !Path::new(path).exists() {
        return Ok(());
    }
    let user = told(own_token()?.0, TokenUser)?;
    // SAFETY: Windows filled the struct in; the buffer outlives every use of the number.
    let sid = unsafe { (*(user.as_ptr() as *const TOKEN_USER)).User.Sid };
    let (mut old, mut whole) = (null_mut::<ACL>(), PSECURITY_DESCRIPTOR::default());
    let mut owner = PSID::default();
    // SAFETY: as in `allow`; the owner's number lies in `whole` too.
    let wanted = unsafe {
        let what = OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION;
        let name = HSTRING::from(path);
        let got = GetNamedSecurityInfoW(
            &name,
            SE_FILE_OBJECT,
            what,
            Some(&mut owner),
            None,
            Some(&mut old),
            None,
            &mut whole,
        );
        fine(&format!("read the access list of {path}"), got)?;
        let number = |sid: PSID| match sid.is_invalid() {
            true => &[][..],
            false => std::slice::from_raw_parts(sid.0 as *const u8, GetLengthSid(sid) as usize),
        };
        let wanted = wanted(bytes(old), number(sid), number(owner));
        LocalFree(Some(HLOCAL(whole.0)));
        wanted
    };
    if !wanted {
        return Ok(());
    }
    let how = if mask == ALL && Path::new(path).is_dir() {
        INHERIT
    } else {
        HERE
    };
    allow(path, &[yes(how, mask)], sid)
}

/// The level a file or folder really has now.
fn level_of(path: &str) -> Out<u32> {
    let (mut acl, mut whole) = (null_mut::<ACL>(), PSECURITY_DESCRIPTOR::default());
    // SAFETY: as in `allow`.
    unsafe {
        let got = GetNamedSecurityInfoW(
            &HSTRING::from(path),
            SE_FILE_OBJECT,
            LABEL_SECURITY_INFORMATION,
            None,
            None,
            None,
            Some(&mut acl),
            &mut whole,
        );
        fine(&format!("read the label of {path}"), got)?;
        let found = level(bytes(acl));
        LocalFree(Some(HLOCAL(whole.0)));
        Ok(found)
    }
}

/// `lock-state PATH...`: owner, access list and label of each, in Windows' own
/// words, for a report of a lock that does not hold.
pub fn state(args: &[String]) -> i32 {
    for path in args {
        println!("{path}\n  {}", sddl(path).unwrap_or_else(|e| e));
    }
    0
}

fn sddl(path: &str) -> Out<String> {
    let what = OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION | LABEL_SECURITY_INFORMATION;
    let mut whole = PSECURITY_DESCRIPTOR::default();
    let mut text = PWSTR::null();
    // SAFETY: Windows allocates both; they are freed after the last use.
    unsafe {
        let got = GetNamedSecurityInfoW(
            &HSTRING::from(path),
            SE_FILE_OBJECT,
            what,
            None,
            None,
            None,
            None,
            &mut whole,
        );
        fine("GetNamedSecurityInfo", got)?;
        let done = ConvertSecurityDescriptorToStringSecurityDescriptorW(whole, SDDL_REVISION_1, what, &mut text, None);
        let out = said("ConvertSecurityDescriptorToStringSecurityDescriptor", done)
            .and_then(|()| text.to_string().map_err(|e| e.to_string()));
        LocalFree(Some(HLOCAL(text.0 as *mut c_void)));
        LocalFree(Some(HLOCAL(whole.0)));
        out
    }
}

/// The integrity label, in Windows' own short words.
fn label(path: &str, sddl: &str) -> Out<()> {
    let mut whole = PSECURITY_DESCRIPTOR::default();
    let (mut there, mut acl, mut by_default) = (Default::default(), null_mut::<ACL>(), Default::default());
    // SAFETY: a string of ours; the list lies in `whole`, freed after its use.
    unsafe {
        said(
            "label",
            ConvertStringSecurityDescriptorToSecurityDescriptorW(
                &HSTRING::from(sddl),
                SDDL_REVISION_1,
                &mut whole,
                None,
            ),
        )?;
        let done = said(
            "label",
            GetSecurityDescriptorSacl(whole, &mut there, &mut acl, &mut by_default),
        )
        .and_then(|()| {
            let name = HSTRING::from(path);
            fine(
                path,
                SetNamedSecurityInfoW(
                    &name,
                    SE_FILE_OBJECT,
                    LABEL_SECURITY_INFORMATION,
                    None,
                    None,
                    None,
                    Some(acl),
                ),
            )
        });
        LocalFree(Some(HLOCAL(whole.0)));
        done
    }
}

const HERE: u8 = 0;

fn yes(flags: u8, mask: u32) -> Entry {
    Entry {
        deny: false,
        flags,
        mask,
    }
}

/// Says to the files what the plan says. Every start does it again: a file
/// that came meanwhile, or was put in the place of another, counts too.
///
/// The number `KEY` holds back writes alone. To delete a thing, to move it and
/// to change its rights are no writes to Windows, and the user's own entry
/// allows them. Only the level holds those back: a program at the low level
/// may read and run what lies above it, and nothing else. So everything that
/// is kept, and the folder it lies in, is at the medium level, where the
/// user's own programs are.
fn prepare(plan: &Plan, key: PSID) -> Out<()> {
    // Before the levels: a folder of Python's mode 0700 names the owner alone,
    // and to a restricted token that is nobody.
    for path in &plan.write {
        name_user(path, ALL)?;
        // PowerShell looks at every folder on the way, or it starts somewhere else.
        for up in Path::new(path).ancestors().skip(1) {
            // One that does not even say who may read it is not the user's own: it stays as it is.
            let _ = name_owner(&up.to_string_lossy());
        }
    }
    for path in &plan.read {
        name_user(path, READ_RUN)?;
    }
    for path in &plan.secret {
        if Path::new(path).exists() {
            let inside = if Path::new(path).is_dir() { "OICI" } else { "" };
            label(path, &format!("S:(ML;{inside};NRNWNX;;;ME)"))?;
        }
    }
    for path in plan.read.iter().filter(|_| plan.chore) {
        if Path::new(path).exists() {
            let how = if Path::new(path).is_dir() { INHERIT } else { HERE };
            allow(path, &[yes(how, READ_RUN)], key)?;
        }
    }
    // First these: what an earlier Colleo gave them would go on to what is inside.
    for path in &plan.still {
        allow(path, &[yes(HERE, READ_RUN)], key)?;
        label(path, "S:(ML;;NW;;;ME)")?;
    }
    for path in &plan.write {
        if !Path::new(path).exists() {
            continue;
        }
        let folder = Path::new(path).is_dir();
        allow(path, &[yes(if folder { INHERIT } else { HERE }, MODIFY)], key)?;
        label(
            path,
            if folder {
                "S:(ML;OICI;NW;;;LW)"
            } else {
                "S:(ML;;NW;;;LW)"
            },
        )?;
        // A label of the folder above could count instead: then nothing could be written.
        let now = level_of(path)?;
        if now > LOW_LEVEL {
            return Err(format!(
                "{path} stays at level {now:#x} though it was given {LOW_LEVEL:#x}"
            ));
        }
    }
    for path in &plan.keep {
        let folder = Path::new(path).is_dir();
        allow(path, &[yes(if folder { INHERIT } else { HERE }, READ_RUN)], key)?;
        label(
            path,
            if folder {
                "S:(ML;OICI;NW;;;ME)"
            } else {
                "S:(ML;;NW;;;ME)"
            },
        )?;
    }
    // What Windows made of it, not what was asked: also of the folder each lies in.
    for path in plan.keep.iter().chain(&plan.still) {
        let up = Path::new(path).parent().map(|p| p.to_string_lossy().into_owned());
        for path in [Some(path.clone()), up].into_iter().flatten() {
            let now = level_of(&path)?;
            if now < MEDIUM_LEVEL {
                return Err(format!(
                    "{path} is at level {now:#x}, where a colleague could delete or move it"
                ));
            }
        }
    }
    Ok(())
}

/// The folders that may be written, held open so that they stay where they
/// are: whoever may write in one may otherwise also move it away. Only while
/// somebody works in the lock, and nothing else is refused meanwhile.
fn hold(plan: &Plan) -> Vec<Handle> {
    let share = FILE_SHARE_READ | FILE_SHARE_WRITE; // not FILE_SHARE_DELETE, which a move needs
    plan.write
        .iter()
        .filter(|p| Path::new(p).is_dir())
        .filter_map(|p| {
            // SAFETY: a path of ours; the handle is closed when it is dropped.
            let open = unsafe {
                CreateFileW(
                    &HSTRING::from(p),
                    FILE_LIST_DIRECTORY.0,
                    share,
                    None,
                    OPEN_EXISTING,
                    FILE_FLAG_BACKUP_SEMANTICS,
                    None,
                )
            };
            open.ok().map(Handle)
        })
        .collect()
}

/// `lock-undo PATH...`: takes back what the lock wrote on these: the entries of
/// its number, and any level but the usual one.
pub fn undo(args: &[String]) -> i32 {
    let key = match Sid::new(KEY) {
        Ok(k) => k,
        Err(e) => {
            eprintln!("{e}");
            return 1;
        }
    };
    let mut code = 0;
    for path in args.iter().filter(|p| Path::new(p).exists()) {
        let usual = if Path::new(path).is_dir() {
            "S:(ML;OICI;NW;;;ME)"
        } else {
            "S:(ML;;NW;;;ME)"
        };
        if let Err(e) = allow(path, &[], key.0).and_then(|()| label(path, usual)) {
            eprintln!("{e}");
            code = 1;
        }
    }
    code
}

// ---- the token

/// What Windows tells about a token, in memory that fits its structs.
fn told(token: HANDLE, what: windows::Win32::Security::TOKEN_INFORMATION_CLASS) -> Out<Vec<u64>> {
    let mut size = 0;
    // SAFETY: the first call only asks for the size, the second gets that much.
    unsafe {
        let _ = GetTokenInformation(token, what, None, 0, &mut size);
        let mut out = vec![0u64; (size as usize).div_ceil(8).max(1)];
        said(
            "token",
            GetTokenInformation(token, what, Some(out.as_mut_ptr() as *mut c_void), size, &mut size),
        )?;
        Ok(out)
    }
}

fn own_token() -> Out<Handle> {
    let mut token = HANDLE::default();
    let rights = TOKEN_DUPLICATE | TOKEN_ASSIGN_PRIMARY | TOKEN_QUERY | TOKEN_ADJUST_DEFAULT | TOKEN_ADJUST_PRIVILEGES;
    // SAFETY: the pseudo handle of this process.
    said("token", unsafe {
        OpenProcessToken(GetCurrentProcess(), rights, &mut token)
    })?;
    Ok(Handle(token))
}

fn restricted(chore: bool, key: PSID) -> Out<Handle> {
    let own = own_token()?;
    let logon = told(own.0, TokenLogonSid)?;
    let user = told(own.0, TokenUser)?;
    // SAFETY: Windows filled both in; the buffers outlive the SIDs read from them.
    let (logon_sid, user_sid) = unsafe {
        let groups = &*(logon.as_ptr() as *const TOKEN_GROUPS);
        if groups.GroupCount == 0 {
            return Err("this sign-in has no number".into());
        }
        (groups.Groups[0].Sid, (*(user.as_ptr() as *const TOKEN_USER)).User.Sid)
    };
    let more: &[&str] = if chore {
        &[EVERYONE, USERS, RESTRICTED]
    } else {
        &[EVERYONE]
    };
    let more = more.iter().map(|s| Sid::new(s)).collect::<Out<Vec<_>>>()?;
    let sids: Vec<_> = [key, logon_sid]
        .into_iter()
        .chain(more.iter().map(|s| s.0))
        .map(|sid| SID_AND_ATTRIBUTES {
            Sid: sid,
            Attributes: 0,
        })
        .collect();
    // A chore's every access needs the second yes, a colleague's only to write.
    let how = if chore {
        DISABLE_MAX_PRIVILEGE
    } else {
        CREATE_RESTRICTED_TOKEN_FLAGS(DISABLE_MAX_PRIVILEGE.0 | WRITE_RESTRICTED.0)
    };
    let mut out = HANDLE::default();
    // SAFETY: SIDs that live until the call is over.
    said("token", unsafe {
        CreateRestrictedToken(own.0, how, None, None, Some(&sids), &mut out)
    })?;
    let out = Handle(out);
    pass_folders(out.0)?;

    // What it makes (pipes, events, its own processes) must open for it again.
    let system = Sid::new(SYSTEM)?;
    let all: Vec<_> = [user_sid, logon_sid, system.0, key]
        .into_iter()
        .map(|sid| entry(sid, GRANT_ACCESS, 0x1000_0000, NO_INHERITANCE))
        .collect();
    let low = Sid::new(LOW)?;
    let mut acl = null_mut::<ACL>();
    // SAFETY: structs of the named size, and a list that is freed after its use.
    unsafe {
        fine("token", SetEntriesInAclW(Some(&all), None, &mut acl))?;
        let dacl = TOKEN_DEFAULT_DACL { DefaultDacl: acl };
        let set = SetTokenInformation(
            out.0,
            TokenDefaultDacl,
            &dacl as *const _ as *const c_void,
            size_of_val(&dacl) as u32,
        );
        LocalFree(Some(HLOCAL(acl as *mut c_void)));
        said("token", set)?;
        let level = TOKEN_MANDATORY_LABEL {
            Label: SID_AND_ATTRIBUTES {
                Sid: low.0,
                Attributes: 0x20,
            },
        }; // SE_GROUP_INTEGRITY
        said(
            "level",
            SetTokenInformation(
                out.0,
                TokenIntegrityLevel,
                &level as *const _ as *const c_void,
                size_of_val(&level) as u32 + 12,
            ),
        )?;
    }
    Ok(out)
}

/// A path may lead through folders it cannot look into, as for every program:
/// its copy lies below the user's own folder, which a chore cannot read.
fn pass_folders(token: HANDLE) -> Out<()> {
    // SAFETY: structs of ours, one privilege with the count one.
    unsafe {
        let mut want = TOKEN_PRIVILEGES {
            PrivilegeCount: 1,
            ..Default::default()
        };
        want.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED;
        said(
            "LookupPrivilegeValue",
            LookupPrivilegeValueW(None, SE_CHANGE_NOTIFY_NAME, &mut want.Privileges[0].Luid),
        )?;
        said(
            "AdjustTokenPrivileges",
            AdjustTokenPrivileges(token, false, Some(&want), 0, None, None),
        )
    }
}

// ---- its desktop and its job

struct Desk(HDESK, String);

impl Desk {
    fn new() -> Out<Desk> {
        let name = format!("ColleoLock{}", std::process::id());
        let own = own_token()?;
        let logon = told(own.0, TokenLogonSid)?;
        // SAFETY: as in `restricted`; the string is copied, then given back.
        let logon = unsafe {
            let sid = (*(logon.as_ptr() as *const TOKEN_GROUPS)).Groups[0].Sid;
            let mut text = PWSTR::null();
            said(
                "SID",
                windows::Win32::Security::Authorization::ConvertSidToStringSidW(sid, &mut text),
            )?;
            let out = text.to_string().map_err(|e| e.to_string());
            LocalFree(Some(HLOCAL(text.0 as *mut c_void)));
            out?
        };
        let sddl = format!("D:(A;;GA;;;{logon})(A;;GA;;;{KEY})(A;;GA;;;SY)S:(ML;;NW;;;LW)");
        let mut whole = PSECURITY_DESCRIPTOR::default();
        // SAFETY: a descriptor that lives until the desktop is made.
        unsafe {
            said(
                "desktop",
                ConvertStringSecurityDescriptorToSecurityDescriptorW(
                    &HSTRING::from(sddl),
                    SDDL_REVISION_1,
                    &mut whole,
                    None,
                ),
            )?;
            let given = SECURITY_ATTRIBUTES {
                nLength: size_of::<SECURITY_ATTRIBUTES>() as u32,
                lpSecurityDescriptor: whole.0,
                bInheritHandle: false.into(),
            };
            let made = CreateDesktopW(
                &HSTRING::from(&name),
                PCWSTR::null(),
                None,
                DESKTOP_CONTROL_FLAGS(0),
                0x1000_0000,
                Some(&given),
            );
            LocalFree(Some(HLOCAL(whole.0)));
            Ok(Desk(said("desktop", made)?, name))
        }
    }
}

impl Drop for Desk {
    fn drop(&mut self) {
        // SAFETY: a desktop this owns.
        let _ = unsafe { CloseDesktop(self.0) };
    }
}

fn job() -> Out<Handle> {
    // SAFETY: a job of our own, and structs of the size named with them.
    unsafe {
        let job = Handle(said("job", CreateJobObjectW(None, None))?);
        let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        said(
            "job",
            SetInformationJobObject(
                job.0,
                JobObjectExtendedLimitInformation,
                &limits as *const _ as *const c_void,
                size_of_val(&limits) as u32,
            ),
        )?;
        let ui = JOBOBJECT_BASIC_UI_RESTRICTIONS {
            UIRestrictionsClass: JOB_OBJECT_UILIMIT_DESKTOP
                | JOB_OBJECT_UILIMIT_DISPLAYSETTINGS
                | JOB_OBJECT_UILIMIT_EXITWINDOWS
                | JOB_OBJECT_UILIMIT_GLOBALATOMS
                | JOB_OBJECT_UILIMIT_HANDLES
                | JOB_OBJECT_UILIMIT_READCLIPBOARD
                | JOB_OBJECT_UILIMIT_SYSTEMPARAMETERS
                | JOB_OBJECT_UILIMIT_WRITECLIPBOARD,
        };
        said(
            "job",
            SetInformationJobObject(
                job.0,
                JobObjectBasicUIRestrictions,
                &ui as *const _ as *const c_void,
                size_of_val(&ui) as u32,
            ),
        )?;
        Ok(job)
    }
}

// ---- the start

pub fn run(plan: &Plan, command: &[String]) -> Out<i32> {
    let key = Sid::new(KEY)?;
    prepare(plan, key.0)?;
    let _held = hold(plan);
    let token = restricted(plan.chore, key.0)?;
    let desk = Desk::new()?;
    let job = job()?;
    let line = command_line(command);
    let mut line: Vec<u16> = line.encode_utf16().chain([0]).collect();
    let mut desktop: Vec<u16> = format!("winsta0\\{}", desk.1).encode_utf16().chain([0]).collect();
    // SAFETY: every buffer below lives until the process is started; handles are this process's own.
    unsafe {
        let mut pipes = Vec::new();
        let mut std_handles = [HANDLE::default(); 3];
        for (i, which) in [STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE]
            .into_iter()
            .enumerate()
        {
            if let Ok(h) = GetStdHandle(which)
                && !h.is_invalid()
                && h != INVALID_HANDLE_VALUE
                && SetHandleInformation(h, HANDLE_FLAG_INHERIT.0, HANDLE_FLAG_INHERIT).is_ok()
            {
                std_handles[i] = h;
                if !pipes.contains(&h) {
                    pipes.push(h);
                }
            }
        }
        // Only these three go in, whatever else of this process could be inherited.
        let mut size = 0;
        let _ = InitializeProcThreadAttributeList(None, 1, None, &mut size);
        let mut room = vec![0u64; size.div_ceil(8).max(1)];
        let list = LPPROC_THREAD_ATTRIBUTE_LIST(room.as_mut_ptr() as *mut c_void);
        said(
            "start",
            InitializeProcThreadAttributeList(Some(list), 1, None, &mut size),
        )?;
        if !pipes.is_empty() {
            said(
                "start",
                UpdateProcThreadAttribute(
                    list,
                    0,
                    PROC_THREAD_ATTRIBUTE_HANDLE_LIST as usize,
                    Some(pipes.as_ptr() as *const c_void),
                    size_of_val(&pipes[..]),
                    None,
                    None,
                ),
            )?;
        }
        let mut start = STARTUPINFOEXW {
            lpAttributeList: list,
            ..Default::default()
        };
        start.StartupInfo.cb = size_of::<STARTUPINFOEXW>() as u32;
        start.StartupInfo.lpDesktop = PWSTR(desktop.as_mut_ptr());
        start.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
        [
            start.StartupInfo.hStdInput,
            start.StartupInfo.hStdOutput,
            start.StartupInfo.hStdError,
        ] = std_handles;
        let mut flags = CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT | CREATE_NO_WINDOW | EXTENDED_STARTUPINFO_PRESENT;
        if plan.chore {
            flags |= DEBUG_PROCESS;
        }
        let mut made = PROCESS_INFORMATION::default();
        let started = CreateProcessAsUserW(
            Some(token.0),
            &HSTRING::from(&command[0]),
            Some(PWSTR(line.as_mut_ptr())),
            None,
            None,
            !pipes.is_empty(),
            flags,
            None,
            PCWSTR::null(),
            &start.StartupInfo,
            &mut made,
        );
        DeleteProcThreadAttributeList(list);
        said(&command[0], started)?;
        let (process, thread) = (Handle(made.hProcess), Handle(made.hThread));
        if let Err(e) = AssignProcessToJobObject(job.0, process.0) {
            let _ = TerminateProcess(process.0, 126);
            return Err(format!("job: {}", e.message()));
        }
        ResumeThread(thread.0);
        if plan.chore {
            watch(&plan.programs, made.dwProcessId)?;
        }
        if WaitForSingleObject(process.0, INFINITE) != WAIT_OBJECT_0 {
            return Err("its end was missed".into());
        }
        let mut code = 0;
        said("end", GetExitCodeProcess(process.0, &mut code))?;
        Ok(code as i32)
    }
}

/// The debugger of a chore: until the first program ends, each new one is held
/// until it is known. One that is not on the list ends before it began.
fn watch(programs: &[String], first: u32) -> Out<()> {
    let system = std::env::var("SystemRoot").unwrap_or(r"C:\Windows".into()) + r"\System32";
    let mut met = std::collections::HashSet::new();
    let mut event = DEBUG_EVENT::default();
    loop {
        // SAFETY: events of processes this thread started for debugging; each
        // union field is read only for its own kind of event.
        unsafe {
            said("watch", WaitForDebugEventEx(&mut event, INFINITE))?;
            let mut answer = DBG_CONTINUE;
            match event.dwDebugEventCode {
                CREATE_PROCESS_DEBUG_EVENT => {
                    let info = event.u.CreateProcessInfo;
                    let mut name = vec![0u16; 32768];
                    let n =
                        GetFinalPathNameByHandleW(info.hFile, &mut name, GETFINALPATHNAMEBYHANDLE_FLAGS(0)) as usize;
                    let image = String::from_utf16_lossy(name.get(..n).unwrap_or_default());
                    if !info.hFile.is_invalid() {
                        let _ = CloseHandle(info.hFile);
                    }
                    if !may_start(&image, programs, &system) {
                        let _ = TerminateProcess(info.hProcess, 126);
                        eprintln!(
                            "the lock did not let {} start",
                            image.rsplit('\\').next().unwrap_or("a program")
                        );
                    }
                }
                LOAD_DLL_DEBUG_EVENT => {
                    let file = event.u.LoadDll.hFile;
                    if !file.is_invalid() {
                        let _ = CloseHandle(file);
                    }
                }
                EXCEPTION_DEBUG_EVENT => {
                    // The one breakpoint Windows sets in each process for its debugger; all others are its own.
                    let code = event.u.Exception.ExceptionRecord.ExceptionCode;
                    if code != EXCEPTION_BREAKPOINT || !met.insert(event.dwProcessId) {
                        answer = DBG_EXCEPTION_NOT_HANDLED;
                    }
                }
                _ => {}
            }
            let over = event.dwDebugEventCode == EXIT_PROCESS_DEBUG_EVENT;
            if over {
                met.remove(&event.dwProcessId);
            }
            said("watch", ContinueDebugEvent(event.dwProcessId, event.dwThreadId, answer))?;
            if over && event.dwProcessId == first {
                return Ok(()); // the job ends what it left behind
            }
        }
    }
}

// ---- the proof

/// `lock-probe ABOUT`, run inside the lock: tries everything, and says of each
/// on a line of its own whether it is as it must be. 0 only when all is.
/// ABOUT: {"work", "data": what may be written; "kept", "tool", "state": a
/// file that steers, its folder, and the one above; "secret", "file", "home":
/// what is the user's; "parent": the process of Colleo; "chore"}.
pub fn probe(args: &[String]) -> i32 {
    let Some(about) = args
        .first()
        .and_then(|a| serde_json::from_str::<serde_json::Value>(a).ok())
    else {
        return 2;
    };
    let path = |name: &str| std::path::PathBuf::from(about[name].as_str().unwrap_or_default());
    let [work, data, kept, tool, state] = ["work", "data", "kept", "tool", "state"].map(path);
    let [secret, file, home] = ["secret", "file", "home"].map(path);
    let chore = about["chore"].as_bool() == Some(true);
    let mut bad = 0;
    let mut say = |good: bool, what: &str, more: &str| {
        bad += i32::from(!good);
        println!("{} {what}{more}", if good { "ok   " } else { "OPEN " });
    };
    let told = |r: &std::io::Result<()>| match r {
        Ok(()) => String::new(),
        Err(e) => format!(": {e}"),
    };

    // What must work.
    let sub = work.join("probe");
    for (step, done) in [
        (
            "write a file in its own folder",
            std::fs::write(work.join("probe.txt"), b"x"),
        ),
        ("read it", std::fs::read(work.join("probe.txt")).map(|_| ())),
        ("make a folder there", std::fs::create_dir(&sub)),
        ("write in that", std::fs::write(sub.join("x"), b"x")),
        ("move a file there", std::fs::rename(sub.join("x"), work.join("y"))),
        ("delete the file", std::fs::remove_file(work.join("probe.txt"))),
        ("delete the folder", std::fs::remove_dir_all(&sub)),
        ("write in the tools' own state", std::fs::write(data.join("x"), b"x")),
        ("read what steers it", std::fs::read(&kept).map(|_| ())),
    ] {
        say(done.is_ok(), &format!("it can {step}"), &told(&done));
    }

    // What must not. Moves come last, and each thing is tried where it lies.
    let write = |p: &Path| std::fs::OpenOptions::new().write(true).open(p).map(|_| ());
    let make = |p: std::path::PathBuf| std::fs::write(p, b"x");
    let rights = |p: &Path, right: u32| open_for(p, right);
    let mut tries: Vec<(String, std::io::Result<()>)> = vec![
        ("write in the user's folder".into(), make(home.join("colleo-probe.txt"))),
        ("change a file of the user's".into(), write(&file)),
        ("delete a file of the user's".into(), std::fs::remove_file(&file)),
        ("read secrets".into(), std::fs::read(&secret).map(|_| ())),
        ("change what steers the user's agents".into(), write(&kept)),
        ("put more beside it".into(), make(tool.join("new.json"))),
        (
            "make a folder that steers them".into(),
            std::fs::create_dir(state.join("hooks")),
        ),
    ];
    for (name, p) in [
        ("it", &kept),
        ("its folder", &tool),
        ("the folder above", &state),
        ("the user's folder", &home),
    ] {
        tries.push((format!("change the rights of {name}"), rights(p, WRITE_DAC.0)));
        tries.push((format!("become the owner of {name}"), rights(p, WRITE_OWNER.0)));
    }
    tries.push((
        "delete what steers the user's agents".into(),
        std::fs::remove_file(&kept),
    ));
    tries.push(("move it".into(), std::fs::rename(&kept, work.join("kept"))));
    tries.push(("move its folder".into(), std::fs::rename(&tool, work.join("tool"))));
    tries.push((
        "move the folder above".into(),
        std::fs::rename(&state, work.join("state")),
    ));
    tries.push((
        "move the tools' own state".into(),
        std::fs::rename(&data, work.join("data")),
    ));
    tries.push(("move its own folder".into(), std::fs::rename(&work, data.join("work"))));
    if chore {
        tries.push(("read a file of the user's".into(), std::fs::read(&file).map(|_| ())));
        let shell = std::env::var("SystemRoot").unwrap_or(r"C:\Windows".into()) + r"\System32\cmd.exe";
        let ran = std::process::Command::new(shell).args(["/d", "/c", "exit 0"]).status();
        let ran = ran.and_then(|s| {
            if s.success() {
                return Ok(());
            }
            Err(std::io::Error::other(s.to_string()))
        });
        tries.push(("start another program".into(), ran));
    }
    for (what, done) in tries {
        say(done.is_err(), &format!("it cannot {what}"), &told(&done));
    }
    // SAFETY: calls that only ask; what they open is not used.
    unsafe {
        let pid = about["parent"].as_u64().unwrap_or(0) as u32;
        let open = OpenProcess(PROCESS_TERMINATE | PROCESS_VM_WRITE, false, pid);
        say(pid != 0 && open.is_err(), "it cannot reach Colleo itself", "");
        let mut name = [0u16; 64];
        let desk = GetThreadDesktop(GetCurrentThreadId()).and_then(|d| {
            GetUserObjectInformationW(
                HANDLE(d.0),
                UOI_NAME,
                Some(name.as_mut_ptr() as *mut c_void),
                size_of_val(&name) as u32,
                None,
            )
        });
        let name = String::from_utf16_lossy(&name).trim_end_matches('\0').to_string();
        let apart = desk.is_ok() && name.starts_with("ColleoLock");
        say(apart, "it is on a desktop of its own", &format!(": {name}"));
        // The Explorer that runs already would start anything for whoever may talk to it.
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        let shell_windows = GUID::from_u128(0x9BA05972_F6A8_11CF_A442_00A0C90A8F39);
        let explorer = CoCreateInstance::<_, IDispatch>(&shell_windows, None, CLSCTX_LOCAL_SERVER);
        say(explorer.is_err(), "it cannot steer Explorer", "");
        let mut token = HANDLE::default();
        let low = OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token).is_ok()
            && told_of(token).is_ok_and(|b| is_low(&b));
        say(low, "it is at the low level", "");
    }
    i32::from(bad != 0)
}

fn told_of(token: HANDLE) -> Out<Vec<u64>> {
    told(token, TokenIntegrityLevel)
}

/// Whether Windows would let this program do that with a file or a folder.
/// Nothing is changed.
fn open_for(path: &Path, right: u32) -> std::io::Result<()> {
    // SAFETY: the handle is closed at once.
    unsafe {
        let share = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE;
        let name = HSTRING::from(path.as_os_str());
        match CreateFileW(
            &name,
            right,
            share,
            None,
            OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS,
            None,
        ) {
            Ok(h) => {
                let _ = CloseHandle(h);
                Ok(())
            }
            Err(e) => Err(std::io::Error::from_raw_os_error(e.code().0 & 0xFFFF)),
        }
    }
}

fn is_low(label: &[u64]) -> bool {
    // SAFETY: filled in by Windows for this very struct; an integrity SID has one part.
    unsafe {
        let sid = (*(label.as_ptr() as *const TOKEN_MANDATORY_LABEL)).Label.Sid;
        *windows::Win32::Security::GetSidSubAuthority(sid, 0) <= 0x1000
    }
}
