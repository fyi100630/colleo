//! What the user told the desktop's own share dialog to remember. The dialog
//! has a switch for it, off at first; with it the desktop gives a token, good
//! for one more start, that stands for the same choice.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

/// The interface deletes this file when the user wants to choose again.
const FILE: &str = "desktop-share.json";

pub struct Remembered {
    path: Option<PathBuf>,
    /// What the choice was for: another kind of session, or another app, asks anew.
    key: String,
}

impl Remembered {
    pub fn choice(app: Option<&str>, remote: bool) -> Remembered {
        let path = colleo_client_core::consent::default_path().map(|p| p.with_file_name(FILE));
        Remembered::at(path, app, remote)
    }

    fn at(path: Option<PathBuf>, app: Option<&str>, remote: bool) -> Remembered {
        let what = app.map_or("screen".into(), |a| format!("app {a}"));
        let key = if remote { format!("{what}, with input") } else { what };
        Remembered { path, key }
    }

    fn all(path: &Path) -> BTreeMap<String, String> {
        let text = std::fs::read_to_string(path).unwrap_or_default();
        serde_json::from_str(&text).unwrap_or_default()
    }

    pub fn token(&self) -> Option<String> {
        Self::all(self.path.as_ref()?).remove(&self.key)
    }

    /// The next start's token, or None: the user did not want it remembered. Best effort.
    pub fn keep(&self, token: Option<String>) {
        let Some(path) = &self.path else { return };
        let mut all = Self::all(path);
        let before = match &token {
            Some(t) => all.insert(self.key.clone(), t.clone()),
            None => all.remove(&self.key),
        };
        if before != token {
            let _ = write(path, &serde_json::to_string_pretty(&all).unwrap_or_default());
        }
    }
}

/// For this user only, and whole or not at all.
fn write(path: &Path, text: &str) -> std::io::Result<()> {
    use std::io::Write;
    let new = path.with_extension("new");
    let mut options = std::fs::OpenOptions::new();
    options.write(true).create(true).truncate(true);
    #[cfg(unix)] // this file is checked for the other systems too
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    options.open(&new)?.write_all(text.as_bytes())?;
    std::fs::rename(new, path)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_choice_is_remembered_for_what_it_was_made_for() {
        let dir = std::env::temp_dir().join(format!("colleo-remembered-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let of = |app, remote| Remembered::at(Some(dir.join(FILE)), app, remote);
        assert_eq!(of(None, true).token(), None);
        of(None, true).keep(Some("a".into()));
        of(Some("Notes"), false).keep(Some("b".into()));
        assert_eq!(of(None, true).token().as_deref(), Some("a"));
        assert_eq!(of(None, false).token(), None, "a look is no yes to input");
        assert_eq!(of(Some("Notes"), false).token().as_deref(), Some("b"));
        assert_eq!(of(Some("Mail"), false).token(), None);
        of(None, true).keep(None);
        assert_eq!(of(None, true).token(), None, "the switch was off this time");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = std::fs::metadata(dir.join(FILE)).unwrap().permissions().mode();
            assert_eq!(mode & 0o777, 0o600);
        }
        std::fs::remove_dir_all(dir).unwrap();
    }
}
