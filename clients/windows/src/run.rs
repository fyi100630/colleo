//! One program for the app to start everything with, as AppRun is on Linux:
//!
//! ```text
//!     colleo-windows brain [flags]    the bundled brain, on loopback
//!     colleo-windows client ARGS      this program itself
//!     colleo-windows script FILE ...  one of the app's helpers, in the brain's Python
//!     colleo-windows TOOL ...         one of the brain's own commands
//! ```
//!
//! What it starts ends with it: Windows closes the job when this program goes,
//! however it goes, and the brain also ends when its stdin does.

use std::path::{Path, PathBuf};
use std::process::Command;

/// The brain's commands the app uses.
const TOOLS: [&str; 4] = ["speech-model", "update", "browser", "rooms"];
/// A checkout's Python with the brain installed, for development.
const PYTHON_ENV: &str = "COLLEO_BRAIN_PYTHON";

/// The Python arguments for `args`, or None when it is none of these.
pub fn python_args(args: &[String]) -> Option<Vec<String>> {
    let first = args.first()?.as_str();
    let head: &[&str] = match first {
        "brain" => &[
            "-I",
            "-B",
            "-X",
            "utf8",
            "-m",
            "colleo.cli",
            "serve",
            "--host",
            "127.0.0.1",
        ],
        "script" => &["-I", "-B", "-X", "utf8"],
        _ if TOOLS.contains(&first) => &["-I", "-B", "-X", "utf8", "-m", "colleo.cli"],
        _ => return None,
    };
    let rest = if TOOLS.contains(&first) { args } else { &args[1..] };
    Some(head.iter().map(|s| s.to_string()).chain(rest.iter().cloned()).collect())
}

pub fn python(exe: &Path) -> Option<PathBuf> {
    crate::brain::bundled_python(exe).or_else(|| std::env::var_os(PYTHON_ENV).map(PathBuf::from))
}

/// Runs it and gives its exit code. None: `args` is something else.
pub fn main(args: &[String]) -> Option<i32> {
    let wanted = python_args(args)?;
    let exe = std::env::current_exe().unwrap_or_default();
    let Some(python) = python(&exe) else {
        eprintln!("Colleo's built-in brain is missing. Install Colleo again.");
        return Some(1);
    };
    #[cfg(windows)]
    let _job = crate::win::job::keep_together();
    match Command::new(python).args(wanted).status() {
        Ok(status) => Some(status.code().unwrap_or(1)),
        Err(e) => {
            eprintln!("could not start the brain's Python: {e}");
            Some(1)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn py(v: &[&str]) -> Option<Vec<String>> {
        python_args(&v.iter().map(|s| s.to_string()).collect::<Vec<_>>())
    }

    #[test]
    fn only_known_commands_reach_python_and_always_isolated() {
        let brain = py(&["brain", "--port", "8799"]).unwrap();
        assert_eq!(brain[..4], ["-I", "-B", "-X", "utf8"]);
        assert_eq!(brain[6..], ["serve", "--host", "127.0.0.1", "--port", "8799"]);
        assert_eq!(
            py(&["script", "hear.py", "m"]).unwrap(),
            ["-I", "-B", "-X", "utf8", "hear.py", "m"]
        );
        assert_eq!(
            py(&["update", "check"]).unwrap()[5..],
            ["colleo.cli", "update", "check"]
        );
        for other in [&["--text", "hi"][..], &["app"], &["serve"], &["-c", "x"], &[]] {
            assert_eq!(py(other), None, "{other:?}");
        }
    }
}
