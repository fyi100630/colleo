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
    /// What in there steers later runs outside the lock: read only.
    pub keep: Vec<String>,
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
        secret: list(&v, "secret")?,
        chore: v.get("chore").and_then(Value::as_bool).unwrap_or(false),
        read: list(&v, "read")?,
        programs: list(&v, "programs")?,
    };
    if out.write.is_empty() {
        return Err("the plan names no folder to work in".into());
    }
    Ok(out)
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
