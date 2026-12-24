//! `open "name"` for the app: an installed app by its name in the Start menu,
//! a folder in the user's home, or a web link. Nothing is run through a shell
//! command line, and a name that matches nothing opens nothing.

use std::path::{Path, PathBuf};

/// An app of the Start menu.
#[derive(Debug, Clone, PartialEq)]
pub struct Entry {
    /// Its AppUserModelID: what `shell:AppsFolder\` opens.
    pub id: String,
    /// What the menu calls it, in the user's language.
    pub name: String,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Target {
    App(Entry),
    Folder(PathBuf),
    Url(String),
}

impl Entry {
    /// What people call it besides the menu's name, which is translated:
    /// "notepad" from `...\notepad.exe` or `Microsoft.WindowsNotepad_8wek...!App`.
    fn also(&self) -> Vec<String> {
        let id = self.id.to_lowercase();
        if let Some(stem) = id.strip_suffix(".exe") {
            return vec![stem.rsplit(['\\', '/']).next().unwrap_or(stem).to_string()];
        }
        let Some((package, _)) = id.split_once('!') else {
            return Vec::new();
        };
        let name = package.split('_').next().unwrap_or(package);
        let last = name.rsplit('.').next().unwrap_or(name);
        let mut out = vec![last.to_string()];
        out.extend(last.strip_prefix("windows").map(str::to_string));
        out.retain(|n| !n.is_empty());
        out
    }
}

/// What `name` opens. An exact app name first, then a folder, then an app
/// whose name starts with it when only one does.
pub fn find(name: &str, entries: &[Entry], home: &Path) -> Option<Target> {
    let name = name.trim();
    let lower = name.to_lowercase();
    if lower.starts_with("https://") || lower.starts_with("http://") {
        return Some(Target::Url(name.into()));
    }
    if lower.is_empty() {
        return None;
    }
    let app = lower.strip_suffix(".exe").unwrap_or(&lower);
    if let Some(e) = entries
        .iter()
        .find(|e| e.name.to_lowercase() == app)
        .or_else(|| entries.iter().find(|e| e.also().iter().any(|n| n == app)))
    {
        return Some(Target::App(e.clone()));
    }
    let folder = match name.strip_prefix("~/").or_else(|| name.strip_prefix("~\\")) {
        Some(rest) => home.join(rest),
        None if name == "~" || lower == "home" => home.to_path_buf(),
        None => home.join(name), // an absolute path replaces `home` here
    };
    // Only folders under the user's home, whatever `..` or links say. A share
    // (`\\server\x`) is never asked for: that alone would sign in there.
    if !(name.starts_with("\\\\") || name.starts_with("//"))
        && let (Ok(folder), Ok(home)) = (folder.canonicalize(), home.canonicalize())
        && folder.is_dir()
        && folder.starts_with(&home)
    {
        return Some(Target::Folder(folder));
    }
    let mut starts = entries.iter().filter(|e| e.name.to_lowercase().starts_with(app));
    match (starts.next(), starts.next()) {
        (Some(e), None) if app.chars().count() >= 3 => Some(Target::App(e.clone())),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entry(id: &str, name: &str) -> Entry {
        Entry {
            id: id.into(),
            name: name.into(),
        }
    }

    #[test]
    fn a_name_opens_one_known_thing_or_nothing() {
        let list = [
            entry("Microsoft.WindowsNotepad_8wekyb3d8bbwe!App", "記事本"),
            entry("{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\mspaint.exe", "小畫家"),
            entry("Chrome", "Google Chrome"),
            entry("t1", "Terminal"),
            entry("t2", "Terminator"),
        ];
        let base = std::env::temp_dir().join(format!("colleo-launch-{}", std::process::id()));
        let home = base.join("home");
        std::fs::create_dir_all(home.join("Documents")).unwrap();
        std::fs::create_dir_all(base.join("other")).unwrap();
        let at = |n: &str| find(n, &list, &home);
        assert_eq!(at("記事本"), Some(Target::App(list[0].clone())));
        assert_eq!(at("Notepad"), Some(Target::App(list[0].clone())), "in English too");
        assert_eq!(at("notepad.exe"), Some(Target::App(list[0].clone())));
        assert_eq!(at("mspaint"), Some(Target::App(list[1].clone())));
        assert_eq!(at("google"), Some(Target::App(list[2].clone())));
        assert_eq!(at("Term"), None, "two apps start with it");
        assert_eq!(at(""), None);
        assert!(matches!(at("Documents"), Some(Target::Folder(_))));
        assert!(matches!(at("~/Documents"), Some(Target::Folder(_))));
        assert_eq!(at("../other"), None, "outside the home folder");
        assert_eq!(at("\\\\server\\share"), None);
        assert_eq!(at("file:///c:/windows"), None);
        assert_eq!(
            at("https://example.com"),
            Some(Target::Url("https://example.com".into()))
        );
        std::fs::remove_dir_all(base).unwrap();
    }
}
