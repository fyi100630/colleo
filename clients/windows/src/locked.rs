//! `colleo-windows locked PLAN -- PROGRAM ARGS...`: a colleague's agent, or
//! the one that does a chore, inside the lock. The same promise as the macOS
//! profile in src/colleo/team/lock.py: everything can be read but the
//! secrets, and written only in the colleague's own copy, its temporary
//! folder and the tools' own state, never what steers the user's own agents.
//! For a chore it also starts no program but its own and cannot read the
//! user's files.
//!
//! `win/lock.rs` says how Windows keeps it. What is decided is here.

use serde_json::Value;

/// What src/colleo/team/lock_windows.py asks for.
#[derive(Debug, Default, PartialEq)]
pub struct Plan {
    /// Folders and files that may be written: the copy, the temporary folder, the tools' state.
    pub write: Vec<String>,
    /// What steers later runs outside the lock: read only.
    pub keep: Vec<String>,
    /// The folders those lie in: nothing in them may be made, deleted or moved.
    pub still: Vec<String>,
    /// Never to be read.
    pub secret: Vec<String>,
    /// A chore: only `programs` may start, and of the user's files only `read` can be read.
    pub chore: bool,
    pub read: Vec<String>,
    pub programs: Vec<String>,
}

fn list(v: &Value, key: &str) -> Result<Vec<String>, String> {
    match v.get(key) {
        None => Ok(Vec::new()),
        Some(Value::Array(a)) => a
            .iter()
            .map(|x| x.as_str().map(str::to_string).filter(|s| absolute(s)))
            .collect::<Option<_>>()
            .ok_or(format!("{key} holds something that is no full path")),
        Some(_) => Err(format!("{key} is no list")),
    }
}

/// `C:\...` without a step back: such a path means one place only.
fn absolute(path: &str) -> bool {
    let b = path.as_bytes();
    b.len() > 3
        && b[0].is_ascii_alphabetic()
        && b[1] == b':'
        && b[2] == b'\\'
        && !path.chars().any(char::is_control)
        && !path.split(['\\', '/']).any(|p| p == "..")
}

pub fn plan(text: &str) -> Result<Plan, String> {
    let v: Value = serde_json::from_str(text).map_err(|e| format!("the plan is no JSON: {e}"))?;
    let out = Plan {
        write: list(&v, "write")?,
        keep: list(&v, "keep")?,
        still: list(&v, "still")?,
        secret: list(&v, "secret")?,
        chore: v.get("chore").and_then(Value::as_bool).unwrap_or(false),
        read: list(&v, "read")?,
        programs: list(&v, "programs")?,
    };
    if out.write.is_empty() {
        return Err("the plan names no folder to work in".into());
    }
    if let Some(path) = exposed(&out) {
        return Err(format!(
            "{path} lies in a folder that may be written, so it could be deleted there"
        ));
    }
    Ok(out)
}

/// Something that is to be kept, below a folder that may be written. Who may
/// write in a folder may also delete and move what is in it, whatever that
/// says itself: such a plan promises what Windows does not hold.
fn exposed(plan: &Plan) -> Option<&String> {
    let below = |p: &str, top: &str| plain(p) == plain(top) || plain(p).starts_with(&format!("{}\\", plain(top)));
    let mut kept = plan.keep.iter().chain(&plan.still);
    kept.find(|k| plan.write.iter().any(|w| below(k, w)))
}

/// PLAN -- PROGRAM ARGS
pub fn split(args: &[String]) -> Option<(&str, &[String])> {
    match args {
        [plan, dashes, command @ ..] if dashes == "--" && !command.is_empty() => Some((plan, command)),
        _ => None,
    }
}

/// One path, however Windows wrote it.
pub fn plain(path: &str) -> String {
    let p = path.replace('/', "\\");
    let p = p.strip_prefix(r"\\?\").unwrap_or(&p);
    p.trim_end_matches('\\').to_lowercase()
}

/// Whether a chore may start `image`. The console host is Windows' own part of
/// every program without a window, and runs nothing it is told.
pub fn may_start(image: &str, programs: &[String], system: &str) -> bool {
    let image = plain(image);
    image == plain(&format!(r"{system}\conhost.exe")) || programs.iter().any(|p| plain(p) == image)
}

/// Arguments as every program on Windows splits them again
/// (CommandLineToArgvW): in quotes, with backslashes doubled before a quote.
pub fn command_line(command: &[String]) -> String {
    let mut out = String::new();
    for arg in command {
        if !out.is_empty() {
            out.push(' ');
        }
        if !arg.is_empty() && !arg.contains([' ', '\t', '\n', '\u{b}', '"']) {
            out.push_str(arg);
            continue;
        }
        out.push('"');
        let mut slashes = 0;
        for c in arg.chars() {
            match c {
                '\\' => slashes += 1,
                '"' => {
                    out.extend(std::iter::repeat_n('\\', slashes * 2 + 1));
                    slashes = 0;
                }
                _ => {
                    out.extend(std::iter::repeat_n('\\', slashes));
                    slashes = 0;
                }
            }
            if c != '\\' {
                out.push(c);
            }
        }
        out.extend(std::iter::repeat_n('\\', slashes * 2));
        out.push('"');
    }
    out
}

// ---- access lists, as bytes

/// One entry of ours: what a folder or file says about the lock's own number.
#[derive(Clone, Copy, Debug)]
pub struct Entry {
    pub deny: bool,
    pub flags: u8,
    pub mask: u32,
}

pub const INHERIT: u8 = 0x3; // files and folders inside get it too
pub const ONLY_INSIDE: u8 = 0x8; // it does not count for the folder itself
const INHERITED: u8 = 0x10;

/// The entries of an ACL: kind, flags and the whole entry. None when it is no ACL.
pub fn entries(acl: &[u8]) -> Option<Vec<(u8, u8, &[u8])>> {
    let count = u16::from_le_bytes(acl.get(4..6)?.try_into().ok()?);
    let (mut at, mut out) = (8, Vec::new());
    for _ in 0..count {
        let size = u16::from_le_bytes(acl.get(at + 2..at + 4)?.try_into().ok()?) as usize;
        if size < 8 {
            return None;
        }
        out.push((acl[at], acl[at + 1], acl.get(at..at + size)?));
        at += size;
    }
    Some(out)
}

/// Whether the user gets that much only as the owner, as in what Python makes
/// with mode 0700.
pub fn by_ownership_alone(list: &[u8], user: &[u8], mask: u32) -> bool {
    const OWNER_RIGHTS: [u8; 12] = [1, 1, 0, 0, 0, 0, 0, 3, 4, 0, 0, 0]; // S-1-3-4
    gives(list, &OWNER_RIGHTS, mask) && !gives(list, user, mask)
}

/// Whether the list gives this one that much there itself, by its own number.
/// OWNER RIGHTS does not count: what Python makes with mode 0700 gives the user
/// nothing else, and a restricted token gets nothing from it.
pub fn gives(list: &[u8], who: &[u8], mask: u32) -> bool {
    entries(list).is_some_and(|all| {
        all.iter().any(|(kind, flags, e)| {
            let has = e.get(4..8).map_or(0, |m| u32::from_le_bytes([m[0], m[1], m[2], m[3]]));
            *kind == 0 && flags & ONLY_INSIDE == 0 && e.get(8..) == Some(who) && has & mask == mask
        })
    })
}

/// `old` with exactly `ours` for the number `key`, in the order Windows wants:
/// what is denied first. Built here entry by entry: SetEntriesInAcl puts a
/// second entry for the same number in the place of the first, so a folder
/// that got one for itself and one for what is inside kept only the last and
/// could not be written to. What came from the folder above is left out,
/// because Windows adds it again.
pub fn relisted(old: &[u8], key: &[u8], ours: &[Entry]) -> Option<Vec<u8>> {
    let kept: Vec<_> = entries(old)?
        .into_iter()
        .filter(|(_, flags, e)| flags & INHERITED == 0 && e.get(8..) != Some(key))
        .collect();
    let make = |e: &Entry| {
        let size = (8 + key.len()) as u16;
        let mut out = vec![u8::from(e.deny), e.flags];
        out.extend(size.to_le_bytes());
        out.extend(e.mask.to_le_bytes());
        out.extend(key);
        out
    };
    let mut all: Vec<Vec<u8>> = ours.iter().filter(|e| e.deny).map(make).collect();
    all.extend(kept.iter().filter(|(kind, ..)| *kind == 1).map(|(.., e)| e.to_vec()));
    all.extend(kept.iter().filter(|(kind, ..)| *kind != 1).map(|(.., e)| e.to_vec()));
    all.extend(ours.iter().filter(|e| !e.deny).map(make));
    let size: usize = 8 + all.iter().map(Vec::len).sum::<usize>();
    let mut out = vec![old[0].max(2), 0];
    out.extend(u16::try_from(size).ok()?.to_le_bytes());
    out.extend((all.len() as u16).to_le_bytes());
    out.extend([0, 0]);
    out.extend(all.concat());
    Some(out)
}

/// The integrity level a list of labels gives the thing itself: the first one
/// that counts for it, as Windows reads it. Without any it is medium.
pub fn level(labels: &[u8]) -> u32 {
    entries(labels)
        .into_iter()
        .flatten()
        .find(|(kind, flags, _)| *kind == 0x11 && flags & ONLY_INSIDE == 0)
        .and_then(|(.., e)| e.get(e.len() - 4..)?.try_into().ok())
        .map_or(0x2000, u32::from_le_bytes)
}

pub fn main(args: &[String]) -> i32 {
    let Some((text, command)) = split(args) else {
        eprintln!("usage: colleo-windows locked PLAN -- PROGRAM [ARGS]");
        return 2;
    };
    match plan(text).and_then(|p| run(&p, command)) {
        Ok(code) => code,
        Err(e) => {
            eprintln!("the lock could not be closed, so nothing was started: {e}");
            126
        }
    }
}

#[cfg(windows)]
fn run(plan: &Plan, command: &[String]) -> Result<i32, String> {
    crate::win::lock::run(plan, command)
}

#[cfg(not(windows))]
fn run(_: &Plan, _: &[String]) -> Result<i32, String> {
    Err("this lock is for Windows".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn words(v: &[&str]) -> Vec<String> {
        v.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn a_plan_names_full_paths_and_a_place_to_work() {
        let p =
            plan(r#"{"write": ["C:\\c"], "secret": ["C:\\Users\\a\\.ssh"], "chore": true, "programs": ["C:\\x.exe"]}"#);
        let p = p.unwrap();
        assert!(p.chore && p.write == ["C:\\c"] && p.keep.is_empty() && p.programs == ["C:\\x.exe"]);
        for bad in [
            "",
            "{}",
            r#"{"write": []}"#,
            r#"{"write": ["c"]}"#,
            r#"{"write": ["C:\\a\\..\\b"]}"#,
            r#"{"write": ["C:\\"]}"#,
            r#"{"write": ["\\\\server\\share"]}"#,
            r#"{"write": ["C:\\c"], "secret": "C:\\x"}"#,
            r#"{"write": ["C:\\c"], "keep": [1]}"#,
        ] {
            assert!(plan(bad).is_err(), "{bad}");
        }
    }

    /// On the first Windows with a working copy it could still delete and move
    /// the user's settings: they lay in a folder it could write.
    #[test]
    fn what_is_kept_never_lies_in_a_folder_that_may_be_written() {
        let ask = |write: &str, keep: &str, still: &str| {
            let v = serde_json::json!({"write": [write], "keep": [keep], "still": [still]});
            plan(&v.to_string()).map(|_| ())
        };
        let home = r"C:\Users\a\.claude";
        assert!(ask(&format!(r"{home}\projects"), &format!(r"{home}\settings.json"), home).is_ok());
        assert!(ask(home, &format!(r"{home}\settings.json"), r"C:\Users\b").is_err());
        assert!(ask(r"C:\Users\A\.CLAUDE", &format!(r"{home}\hooks"), r"C:\Users\b").is_err());
        assert!(ask(home, r"C:\x\y", home).is_err());
        assert!(ask(r"C:\Users\a\.cla", &format!(r"{home}\hooks"), home).is_ok());
    }

    #[test]
    fn nothing_starts_without_a_plan_and_a_program() {
        assert_eq!(
            split(&words(&["{}", "--", "a", "--", "b"])),
            Some(("{}", &words(&["a", "--", "b"])[..]))
        );
        assert_eq!(split(&words(&["{}", "--"])), None);
        assert_eq!(split(&words(&["{}", "a"])), None);
        assert_eq!(main(&words(&["{}", "--", "a"])), 126);
    }

    #[test]
    fn a_chore_starts_only_what_is_named() {
        let programs = words(&[
            r"C:\Users\a\.local\bin\claude.exe",
            r"C:\Program Files\Colleo\brain\python\python.exe",
        ]);
        let may = |p: &str| may_start(p, &programs, r"C:\Windows\System32");
        assert!(may(r"\\?\C:\Users\A\.local\bin\CLAUDE.exe"));
        assert!(may(r"\\?\C:\Windows\System32\conhost.exe"));
        for no in [
            r"\\?\C:\Windows\System32\cmd.exe",
            r"\\?\C:\Users\a\.local\bin\claude.exe.exe",
            r"\\?\C:\Users\a\conhost.exe",
            r"\\?\UNC\server\claude.exe",
            "",
        ] {
            assert!(!may(no), "{no}");
        }
    }

    const KEY: [u8; 12] = [1, 1, 0, 0, 0, 0, 0, 5, 42, 0, 0, 0];
    const USER: [u8; 12] = [1, 1, 0, 0, 0, 0, 0, 5, 18, 0, 0, 0];

    fn acl(all: &[(u8, u8, u32, [u8; 12])]) -> Vec<u8> {
        let mut out = vec![2, 0];
        out.extend(((8 + 20 * all.len()) as u16).to_le_bytes());
        out.extend((all.len() as u16).to_le_bytes());
        out.extend([0, 0]);
        for (kind, flags, mask, sid) in all {
            out.extend([*kind, *flags, 20, 0]);
            out.extend(mask.to_le_bytes());
            out.extend(sid);
        }
        out
    }

    /// What `key` may do with the thing itself, or (`inside`) with what is made in it.
    fn may(acl: &[u8], inside: bool) -> u32 {
        let (mut yes, mut no) = (0, 0);
        for (kind, flags, e) in entries(acl).unwrap() {
            let counts = if inside {
                flags & INHERIT != 0
            } else {
                flags & ONLY_INSIDE == 0
            };
            if !counts || e[8..] != KEY {
                continue;
            }
            let mask = u32::from_le_bytes(e[4..8].try_into().unwrap());
            if kind == 1 {
                no |= mask & !yes
            } else {
                yes |= mask & !no
            }
        }
        yes
    }

    /// The first Windows it ran on said "its own folder does not work": of the
    /// two entries for one number only the one for what is inside was left.
    #[test]
    fn a_folder_can_be_written_itself_and_inside() {
        let old = acl(&[(0, 0x13, 0x1F01FF, USER), (0, 0x3, 0x1F01FF, USER)]);
        let own = Entry {
            deny: false,
            flags: 0,
            mask: 0x1201BF,
        };
        let within = Entry {
            deny: false,
            flags: INHERIT | ONLY_INSIDE,
            mask: 0x1301BF,
        };
        let new = relisted(&old, &KEY, &[own, within]).unwrap();
        assert_eq!((may(&new, false), may(&new, true)), (0x1201BF, 0x1301BF));
        // The user's own entry stays; the one from above comes again from Windows.
        assert_eq!(entries(&new).unwrap().len(), 3);
        assert_eq!(relisted(&new, &KEY, &[own, within]).unwrap(), new, "it does not grow");
        assert_eq!(u16::from_le_bytes([new[2], new[3]]) as usize, new.len());
    }

    /// In a folder made with Python's mode 0700 a locked PowerShell did not find
    /// its own folder, and worked in that of Windows instead.
    #[test]
    fn a_folder_of_its_owner_alone_does_not_name_the_user() {
        const OWNER_RIGHTS: [u8; 12] = [1, 1, 0, 0, 0, 0, 0, 3, 4, 0, 0, 0];
        let mut only = acl(&[(0, 0x3, 0x1F01FF, USER)]);
        assert!(gives(&only, &USER, 0x1F01FF) && gives(&only, &USER, 0x1200A9));
        only.splice(16.., OWNER_RIGHTS);
        let size = only.len() as u16;
        only[2..4].copy_from_slice(&size.to_le_bytes());
        only[10..12].copy_from_slice(&(size - 8).to_le_bytes());
        assert!(!gives(&only, &USER, 0x1200A9) && by_ownership_alone(&only, &USER, 0x1200A9));
        let all = Entry {
            deny: false,
            flags: INHERIT,
            mask: 0x1F01FF,
        };
        let new = relisted(&only, &USER, &[all]).unwrap();
        assert!(gives(&new, &USER, 0x1F01FF) && entries(&new).unwrap().len() == 2);
        assert!(!by_ownership_alone(&new, &USER, 0x1200A9), "once is enough");
        // A folder such as C:\Users names neither: it is left alone.
        assert!(!by_ownership_alone(&acl(&[(0, 0, 0x1200A9, KEY)]), &USER, 0x1200A9));
        // Only for what is inside, too little, or a "no": not given here.
        for (kind, flags, mask) in [(0, 0xB, 0x1F01FF), (0, 0, 0x1200A9), (1, 0, 0x1F01FF)] {
            assert!(!gives(&acl(&[(kind, flags, mask, USER)]), &USER, 0x1F01FF));
        }
    }

    #[test]
    fn what_is_denied_comes_first() {
        let old = acl(&[(0, 0, 0x1F01FF, USER), (1, 0, 0x2, USER)]);
        let no = Entry {
            deny: true,
            flags: 0,
            mask: 0x10000,
        };
        let yes = Entry {
            deny: false,
            flags: 0,
            mask: 0x1301BF,
        };
        let new = relisted(&old, &KEY, &[yes, no]).unwrap();
        let kinds: Vec<_> = entries(&new).unwrap().iter().map(|(k, ..)| *k).collect();
        assert_eq!(kinds, [1, 1, 0, 0]);
        assert_eq!(may(&new, false) & 0x10000, 0);
        assert_eq!(relisted(&old[..20], &KEY, &[yes]), None);
    }

    #[test]
    fn the_first_label_that_counts_is_the_level() {
        let sid = |level: u32| {
            let mut s = [1, 1, 0, 0, 0, 0, 0, 16, 0, 0, 0, 0];
            s[8..].copy_from_slice(&level.to_le_bytes());
            s
        };
        assert_eq!(
            level(&acl(&[(0x11, 3, 1, sid(0x1000)), (0x11, 0x13, 7, sid(0x2000))])),
            0x1000
        );
        assert_eq!(
            level(&acl(&[(0x11, 0x13, 7, sid(0x2000)), (0x11, 3, 1, sid(0x1000))])),
            0x2000
        );
        assert_eq!(level(&acl(&[(0x11, 0xB, 1, sid(0x1000))])), 0x2000);
        assert_eq!(level(&[]), 0x2000);
    }

    #[test]
    fn arguments_arrive_as_they_were() {
        assert_eq!(command_line(&words(&["a.exe", "b"])), "a.exe b");
        assert_eq!(command_line(&words(&["a b", ""])), "\"a b\" \"\"");
        assert_eq!(command_line(&words(&["{\"k\": 1}"])), r#""{\"k\": 1}""#);
        assert_eq!(command_line(&words(&[r"C:\a b\"])), r#""C:\a b\\""#);
        assert_eq!(command_line(&words(&["x\\\"y"])), r#""x\\\"y""#);
        assert_eq!(command_line(&words(&[r"C:\a\b"])), r"C:\a\b");
    }
}
