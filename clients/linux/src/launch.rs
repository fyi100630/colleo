//! `open "name"` for the app: an installed app by its desktop entry, a folder
//! in the user's home, or a web link. Nothing is run through a shell, and a
//! name that matches nothing opens nothing.

use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

#[derive(Debug, Clone, PartialEq)]
pub struct Entry {
    pub path: PathBuf,
    /// `Name` and every `Name[xx]`, the first one untranslated.
    pub names: Vec<String>,
    /// The file name of the program it runs, empty when that is an interpreter.
    pub program: String,
    /// It is started by a message on the session bus.
    pub by_bus: bool,
    /// A web browser, by its categories.
    pub browser: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Target {
    App(Entry),
    Folder(PathBuf),
    Url(String),
}

/// `msgid` in a compiled translation (the GNU .mo format), when it has one.
fn translated(mo: &[u8], msgid: &str) -> Option<String> {
    let number = |at: usize| -> Option<usize> {
        let b: [u8; 4] = mo.get(at..at.checked_add(4)?)?.try_into().ok()?;
        Some(u32::from_le_bytes(b) as usize)
    };
    let text = |table: usize, i: usize| -> Option<&[u8]> {
        let (len, at) = (number(table + 8 * i)?, number(table + 8 * i + 4)?);
        mo.get(at..at.checked_add(len)?)
    };
    if number(0)? != 0x9504_12de {
        return None;
    }
    let (count, from, to) = (number(8)?, number(12)?, number(16)?);
    let i = (0..count.min(100_000)).find(|i| text(from, *i) == Some(msgid.as_bytes()))?;
    let said = String::from_utf8(text(to, i)?.to_vec()).ok()?;
    (!said.is_empty()).then_some(said)
}

/// The user's languages, the first one first: zh_TW.UTF-8 is `zh_TW`, then `zh`.
fn languages(env: &dyn Fn(&str) -> Option<String>) -> Vec<String> {
    let set = |k: &str| env(k).filter(|v| !v.is_empty());
    let locale = ["LC_ALL", "LC_MESSAGES", "LANG"].into_iter().find_map(set);
    let mut out: Vec<String> = Vec::new();
    for one in set("LANGUAGE").iter().chain(&locale).flat_map(|l| l.split(':')) {
        let full = one.split(['.', '@']).next().unwrap_or_default();
        for name in [full, full.split('_').next().unwrap_or_default()] {
            if !name.is_empty() && !out.iter().any(|o| o == name) {
                out.push(name.into());
            }
        }
    }
    out
}

/// Ubuntu takes the translated names out of the entries of its own apps and
/// keeps them in its language packs: the menu says 「文字編輯器」, the file does not.
fn from_language_pack(text: &str, name: &str, languages: &[String], dirs: &[&str]) -> Vec<String> {
    let domain = text
        .lines()
        .find_map(|l| l.trim().strip_prefix("X-Ubuntu-Gettext-Domain="))
        .filter(|d| !d.is_empty() && !d.contains('/'));
    let Some(domain) = domain else { return Vec::new() };
    let mut out = Vec::new();
    for language in languages.iter().filter(|l| !l.contains('/')) {
        for dir in dirs {
            let file = Path::new(dir).join(language).join(format!("LC_MESSAGES/{domain}.mo"));
            out.extend(std::fs::read(file).ok().and_then(|mo| translated(&mo, name)));
        }
    }
    out
}

const PACKS: [&str; 2] = ["/usr/share/locale-langpack", "/usr/share/locale"];

/// The names of a `.desktop` file, or None when it is not an app to offer.
pub fn parse_entry(path: &Path, text: &str) -> Option<Entry> {
    let mut names = Vec::new();
    let mut inside = false;
    let (mut app, mut hidden, mut by_bus, mut browser, mut exec) = (false, false, false, false, "");
    for line in text.lines().map(str::trim) {
        if line.starts_with('[') {
            inside = line == "[Desktop Entry]";
            continue;
        }
        let Some((key, value)) = line.split_once('=').filter(|_| inside) else {
            continue;
        };
        let (key, value) = (key.trim(), value.trim());
        match key {
            "Type" => app = value == "Application",
            "Exec" => exec = value,
            "DBusActivatable" => by_bus = value == "true",
            "Categories" => browser = value.split(';').any(|c| c == "WebBrowser"),
            "NoDisplay" | "Hidden" => hidden |= value == "true",
            "Name" => names.insert(0, value.to_string()),
            _ if key.starts_with("Name[") => names.push(value.to_string()),
            _ => {}
        }
    }
    let program = exec.split_whitespace().next().unwrap_or_default().trim_matches('"');
    let program = program.rsplit('/').next().unwrap_or_default().to_string();
    let runs_others = runs_others(&program);
    (app && !exec.is_empty() && !hidden && !names.is_empty()).then(|| Entry {
        path: path.to_path_buf(),
        names,
        program: if runs_others { String::new() } else { program },
        by_bus,
        browser,
    })
}

/// Programs that run others: their name says nothing about the app.
const RUNS_OTHERS: [&str; 14] = [
    "python", "env", "sh", "bash", "dash", "flatpak", "snap", "gjs", "java", "perl", "ruby", "node", "electron", "wine",
];

pub fn runs_others(program: &str) -> bool {
    RUNS_OTHERS.iter().any(|r| program.starts_with(r))
}

/// What the menu calls a running app, in every language, from the names its
/// process goes by: people say "Text Editor" or 「文字編輯器」, the process
/// "gnome-text-editor". Nothing when two apps of the menu fit.
pub fn menu_names(process: &[String], entries: &[Entry]) -> Vec<String> {
    let known: Vec<String> = process.iter().map(|n| n.to_lowercase()).collect();
    let is = |n: &str| !n.is_empty() && known.contains(&n.to_lowercase());
    let id = |e: &Entry| e.path.file_stem().is_some_and(|s| is(&s.to_string_lossy()));
    let only = |by: &dyn Fn(&Entry) -> bool| {
        let mut fit = entries.iter().filter(|e| by(e));
        fit.next().filter(|_| fit.next().is_none()).map(|e| e.names.clone())
    };
    only(&id).or_else(|| only(&|e| is(&e.program))).unwrap_or_default()
}

/// The apps of this user's menu.
pub fn menu() -> Vec<Entry> {
    entries(&entry_dirs(&|k| std::env::var(k).ok()))
}

/// Where desktop entries live, the user's own first (basedir spec).
pub fn entry_dirs(env: &dyn Fn(&str) -> Option<String>) -> Vec<PathBuf> {
    let set = |k: &str| env(k).filter(|v| !v.is_empty());
    let home = set("XDG_DATA_HOME").or_else(|| set("HOME").map(|h| format!("{h}/.local/share")));
    let shared = set("XDG_DATA_DIRS").unwrap_or_else(|| "/usr/local/share:/usr/share".into());
    home.iter()
        .map(String::as_str)
        .chain(shared.split(':'))
        .chain(["/var/lib/snapd/desktop", "/var/lib/flatpak/exports/share"])
        .filter(|d| d.starts_with('/'))
        .map(|d| Path::new(d).join("applications"))
        .collect()
}

pub fn entries(dirs: &[PathBuf]) -> Vec<Entry> {
    let mut out: Vec<Entry> = Vec::new();
    let languages = languages(&|k| std::env::var(k).ok());
    for dir in dirs {
        let mut files: Vec<PathBuf> = std::fs::read_dir(dir)
            .map(|d| d.flatten().map(|f| f.path()).collect())
            .unwrap_or_default();
        files.sort();
        for path in files {
            if path.extension().is_some_and(|e| e == "desktop")
                && !out.iter().any(|e| e.path.file_name() == path.file_name())
                && let Ok(text) = std::fs::read_to_string(&path)
                && let Some(mut entry) = parse_entry(&path, &text)
            {
                let more = from_language_pack(&text, &entry.names[0], &languages, &PACKS);
                entry.names.extend(more);
                out.push(entry);
            }
        }
    }
    out
}

/// What `name` opens. An exact app name first, then a folder, then an app
/// whose name starts with it when only one does.
pub fn find(name: &str, entries: &[Entry], home: &Path) -> Option<Target> {
    let name = name.trim();
    let lower = name.to_lowercase();
    if lower.starts_with("https://") || lower.starts_with("http://") {
        return Some(Target::Url(name.into()));
    }
    let id = |e: &Entry| {
        e.path
            .file_stem()
            .map(|s| s.to_string_lossy().to_lowercase())
            .unwrap_or_default()
    };
    if let Some(e) = entries
        .iter()
        .find(|e| e.names.iter().any(|n| n.to_lowercase() == lower) || id(e) == lower)
    {
        return Some(Target::App(e.clone()));
    }
    let folder = match name.strip_prefix("~/") {
        Some(rest) => home.join(rest),
        None if name == "~" || lower == "home" => home.to_path_buf(),
        None if name.starts_with('/') => PathBuf::from(name),
        None => home.join(name),
    };
    // Only folders under the user's home, whatever `..` or links say.
    if let (Ok(folder), Ok(home)) = (folder.canonicalize(), home.canonicalize())
        && folder.is_dir()
        && folder.starts_with(&home)
    {
        return Some(Target::Folder(folder));
    }
    let mut starts = entries
        .iter()
        .filter(|e| e.names.iter().any(|n| n.to_lowercase().starts_with(&lower)));
    match (starts.next(), starts.next()) {
        (Some(e), None) if lower.chars().count() >= 3 => Some(Target::App(e.clone())),
        _ => None,
    }
}

type Dress<'a> = &'a dyn Fn(&mut Command);

fn spawn(program: &str, args: &[&std::ffi::OsStr], dress: Dress) -> Result<(), String> {
    let mut command = Command::new(program);
    dress(&mut command);
    let mut child = command
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("bad_command: {program}: {e}"))?;
    std::thread::spawn(move || child.wait()); // reaped whenever it ends
    Ok(())
}

pub fn open(name: &str) -> Result<(&'static str, Option<String>), String> {
    match target(name)? {
        Target::App(e) => {
            spawn("gio", &["launch".as_ref(), e.path.as_os_str()], &|_| ())?;
            Ok(("app", e.names.first().cloned()))
        }
        Target::Folder(p) => spawn("xdg-open", &[p.as_os_str()], &|_| ()).map(|()| ("folder", None)),
        Target::Url(u) => spawn("xdg-open", &[u.as_ref()], &|_| ()).map(|()| ("url", None)),
    }
}

fn target(name: &str) -> Result<Target, String> {
    let home = std::env::var_os("HOME").ok_or("open_not_found")?;
    find(name, &menu(), Path::new(&home)).ok_or_else(|| "open_not_found".into())
}

/// The app `name` opens, when it is one.
pub fn app(name: &str) -> Option<Entry> {
    match find(name, &menu(), Path::new("/nonexistent"))? {
        Target::App(e) => Some(e),
        _ => None,
    }
}

/// Snaps run only in the user's own session. Ubuntu's Firefox is one.
const SNAPS: &str = "/var/lib/snapd/desktop/applications";

fn of_snapd(entry: &Path) -> bool {
    entry.starts_with(SNAPS)
}

/// Opens `name` on Colleo's own screen; `dress` gives what is started the
/// environment of it, `folder` is where browsers there keep their own data.
///
/// The session bus there forgets a message whose sender is gone before the app
/// is up, and `gio` and `xdg-open` do not wait: what is started by a message
/// gets it from `gapplication`, which does.
pub fn open_there(name: &str, dress: Dress, folder: &Path) -> Result<(&'static str, Option<String>), String> {
    match target(name)? {
        Target::App(e) if e.browser => browse(Some(&e), None, dress, folder).map(|()| ("app", None)),
        Target::App(e) if of_snapd(&e.path) => Err(crate::both::A_SNAP.into()),
        // It would hand the start over to the one that runs and end.
        Target::App(e) if runs_already(&e) => Err(crate::both::ONLY_ONCE.into()),
        Target::App(e) if brings_back(&e.program) => {
            // Its tabs, drafts and list of open files are the user's: there it has its own.
            let own = folder.join(&e.program);
            let apart = |command: &mut Command| {
                dress(command);
                command.env("XDG_DATA_HOME", &own);
            };
            // Nor what an earlier task had open.
            let _ = std::fs::remove_file(own.join("org.gnome.TextEditor/session.gvariant"));
            spawn(&e.program, &[], &apart)?;
            Ok(("app", e.names.first().cloned()))
        }
        Target::App(e) => {
            start(&e, None, dress)?;
            Ok(("app", e.names.first().cloned()))
        }
        Target::Folder(p) => {
            let by = asked("xdg-mime", &["query", "default", "inode/directory"]).and_then(|id| by_id(&id));
            match by {
                Some(e) => start(&e, Some(p.as_os_str()), dress)?,
                None => spawn("xdg-open", &[p.as_os_str()], dress)?,
            }
            Ok(("folder", None))
        }
        Target::Url(u) => {
            let by = asked("xdg-settings", &["get", "default-web-browser"]).and_then(|id| by_id(&id));
            browse(by.as_ref(), Some(&u), dress, folder).map(|()| ("url", None))
        }
    }
}

/// GNOME's Text Editor opens again what the user had open last, files and all, and what is
/// typed next would go into one of them.
fn brings_back(program: &str) -> bool {
    program == "gnome-text-editor"
}

/// An app that runs only once for each user, and does: one made with Electron
/// (Discord, Slack, VS Code), or another that is known for it.
fn runs_already(e: &Entry) -> bool {
    let all = std::fs::read_dir("/proc").into_iter().flatten().flatten();
    all.filter_map(|p| p.file_name().to_str()?.parse::<u32>().ok())
        .any(|pid| {
            let told = std::fs::read(format!("/proc/{pid}/cmdline")).unwrap_or_default();
            only_once(e, &crate::proc::names(pid), &String::from_utf8_lossy(&told))
        })
}

/// By the names of a process and its command line. Chromium starts helpers of
/// the same program with `--type=`, which no other kind of app has. Some write
/// their command line anew, with spaces.
fn only_once(e: &Entry, process: &[String], told: &str) -> bool {
    runs_it(e, process) && (is_helper(told) || known_for_it(e))
}

pub fn is_helper(told: &str) -> bool {
    told.split(['\0', ' ']).any(|a| a.starts_with("--type="))
}

/// It runs only once for each user, and is not made with Electron.
pub fn known_for_it(e: &Entry) -> bool {
    const KNOWN: [&str; 5] = ["soffice", "thunderbird", "steam", "spotify", "telegram"];
    let program = plain_program(e);
    KNOWN.iter().any(|k| program.starts_with(k))
}

fn plain(s: &str) -> String {
    let letters = s.chars().filter(|c| c.is_alphanumeric());
    letters.flat_map(char::to_lowercase).collect()
}

fn plain_program(e: &Entry) -> String {
    match plain(&e.program) {
        p if p.starts_with("libreoffice") => "soffice".to_string(),
        p => p,
    }
}

/// Whether a process with these names is that app.
pub fn runs_it(e: &Entry, process: &[String]) -> bool {
    let program = plain_program(e);
    let id = e
        .path
        .file_stem()
        .map(|s| plain(&s.to_string_lossy()))
        .unwrap_or_default();
    let is = |n: &String| {
        let n = plain(n.trim_end_matches(".bin"));
        // The kernel cuts a name after 15 letters.
        !n.is_empty() && (n == program || n == id || n.len() > 11 && program.starts_with(&n))
    };
    process.iter().any(is)
}

fn start(e: &Entry, what: Option<&std::ffi::OsStr>, dress: Dress) -> Result<(), String> {
    let (program, first) = match e.path.file_stem() {
        Some(id) if e.by_bus => ("gapplication", id),
        _ => ("gio", e.path.as_os_str()),
    };
    let mut args = vec!["launch".as_ref(), first];
    args.extend(what);
    spawn(program, &args, dress)
}

fn asked(program: &str, args: &[&str]) -> Option<String> {
    let out = Command::new(program).args(args).stderr(Stdio::null()).output().ok()?;
    let said = String::from_utf8(out.stdout).ok()?.trim().to_string();
    (!said.is_empty()).then_some(said)
}

fn by_id(id: &str) -> Option<Entry> {
    menu().into_iter().find(|e| e.path.file_name().is_some_and(|n| n == id))
}

/// A browser with a folder of its own: with the user's it would hand the page
/// to the window they have open. One that can not run there, or takes no such
/// folder, is stood in for by a plain window (`own_browser.py`).
fn browse(by: Option<&Entry>, url: Option<&str>, dress: Dress, folder: &Path) -> Result<(), String> {
    let program = by.filter(|e| !of_snapd(&e.path)).map_or("", |e| e.program.as_str());
    let mut args = own_profile(program, &folder.join("browsers").join(program));
    args.extend(url.map(Into::into));
    if !program.is_empty() && args.len() > usize::from(url.is_some()) {
        let _ = std::fs::create_dir_all(folder.join("browsers").join(program));
        return spawn(program, &args.iter().map(AsRef::as_ref).collect::<Vec<_>>(), dress);
    }
    let plain = std::env::current_exe().ok();
    let plain = plain.as_deref().and_then(|p| p.ancestors().nth(3));
    let plain = plain.map(|p| p.join("app/own_browser.py")).filter(|p| p.is_file());
    let mut all: Vec<std::ffi::OsString> = vec!["-I".into(), plain.ok_or(crate::both::A_SNAP)?.into()];
    all.push(folder.join("browsers/plain").into());
    all.extend(url.map(Into::into));
    let all: Vec<_> = all.iter().map(AsRef::as_ref).collect();
    spawn("/usr/bin/python3", &all, dress)
}

/// What gives this browser a profile in `folder`; nothing for one that is not known.
fn own_profile(program: &str, folder: &Path) -> Vec<std::ffi::OsString> {
    const CHROMIUM: [&str; 6] = [
        "google-chrome",
        "chromium",
        "microsoft-edge",
        "brave",
        "vivaldi",
        "chrome",
    ];
    if CHROMIUM.iter().any(|c| program.starts_with(c)) {
        let mut data = std::ffi::OsString::from("--user-data-dir=");
        data.push(folder);
        let more = [
            "--no-first-run",
            "--no-default-browser-check",
            "--ozone-platform=x11",
            "--disable-gpu",
            "--password-store=basic", // the keyring would ask for the user\'s password there
        ];
        return std::iter::once(data).chain(more.map(Into::into)).collect();
    }
    if program.starts_with("firefox") {
        return vec!["--no-remote".into(), "--profile".into(), folder.into()];
    }
    Vec::new()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entry(file: &str, body: &str) -> Option<Entry> {
        parse_entry(Path::new(file), &format!("[Desktop Entry]\n{body}"))
    }

    #[test]
    fn only_apps_that_show_in_the_menu_are_offered() {
        let e = entry("/a/firefox.desktop", "Type=Application\nName[zh_TW]=火狐\nName=Firefox\nExec=firefox %u\n[Desktop Action new]\nName=New Window\n").unwrap();
        assert_eq!(e.names, ["Firefox", "火狐"], "an action's name is not the app's");
        assert!(entry("/a/x.desktop", "Type=Application\nName=X\nExec=x\nNoDisplay=true").is_none());
        assert!(entry("/a/x.desktop", "Type=Link\nName=X\nURL=https://x").is_none());
        assert!(
            entry("/a/x.desktop", "Type=Application\nName=X").is_none(),
            "nothing to run"
        );
    }

    #[test]
    fn a_running_app_answers_to_its_name_in_the_menu() {
        let app = |f: &str, body: &str| entry(f, &format!("Type=Application\n{body}")).unwrap();
        let list = [
            app(
                "/a/org.gnome.TextEditor.desktop",
                "Name=Text Editor\nName[zh_TW]=文字編輯器\nExec=gnome-text-editor %U",
            ),
            app("/a/notes.desktop", "Name=Notes\nExec=/usr/bin/python3 /opt/notes.py"),
            app("/a/writer.desktop", "Name=Writer\nExec=office --writer"),
            app("/a/calc.desktop", "Name=Calc\nExec=office --calc"),
        ];
        let names = |n: &[&str]| menu_names(&n.iter().map(|n| n.to_string()).collect::<Vec<_>>(), &list);
        assert_eq!(
            names(&["gnome-text-edit", "gnome-text-editor"]),
            ["Text Editor", "文字編輯器"]
        );
        assert_eq!(names(&["x", "org.gnome.TextEditor"])[0], "Text Editor");
        assert!(names(&["python3"]).is_empty(), "any script would be Notes");
        assert!(names(&["office"]).is_empty(), "one of two");
        assert_eq!(names(&["office", "calc"]), ["Calc"]);
    }

    #[test]
    fn a_name_that_only_the_language_pack_has_is_known() {
        // Two entries: "" (the header) and "Text Editor".
        let texts = [["", "Language: zh_TW\n"], ["Text Editor", "文字編輯器"]];
        let (mut mo, mut data) = (Vec::new(), Vec::new());
        let start = 28 + 32;
        let mut tables = [Vec::new(), Vec::new()];
        for (side, table) in tables.iter_mut().enumerate() {
            for t in texts.map(|t| t[side]) {
                table.extend([t.len() as u32, (start + data.len()) as u32]);
                data.extend(t.as_bytes());
                data.push(0);
            }
        }
        for n in [0x9504_12de, 0, 2, 28, 44, 0, 0].into_iter().chain(tables.concat()) {
            mo.extend(u32::to_le_bytes(n));
        }
        mo.extend(data);
        assert_eq!(translated(&mo, "Text Editor").as_deref(), Some("文字編輯器"));
        assert_eq!(translated(&mo, "Calculator"), None);
        assert_eq!(translated(&mo[..40], "Text Editor"), None, "a file cut short");
        assert_eq!(translated(b"no", ""), None);

        let env = |k: &str| (k == "LANG").then(|| "zh_TW.UTF-8".to_string());
        assert_eq!(languages(&env), ["zh_TW", "zh"]);
        let base = std::env::temp_dir().join(format!("colleo-pack-{}", std::process::id()));
        std::fs::create_dir_all(base.join("zh_TW/LC_MESSAGES")).unwrap();
        std::fs::write(base.join("zh_TW/LC_MESSAGES/gnome-text-editor.mo"), mo).unwrap();
        let entry = "[Desktop Entry]\nName=Text Editor\nX-Ubuntu-Gettext-Domain=gnome-text-editor\n";
        let dirs = [base.to_str().unwrap()];
        let found = from_language_pack(entry, "Text Editor", &languages(&env), &dirs);
        assert_eq!(found, ["文字編輯器"]);
        std::fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn a_snap_is_known_by_where_its_entry_is() {
        assert!(of_snapd(Path::new(
            "/var/lib/snapd/desktop/applications/firefox_firefox.desktop"
        )));
        assert!(!of_snapd(Path::new("/usr/share/applications/firefox.desktop")));
    }

    #[test]
    fn an_app_that_runs_only_once_is_known_by_its_helpers() {
        let body = "Type=Application\nName=Discord Canary\nExec=/usr/bin/discord-canary --url -- %u";
        let discord = entry("/a/discord-canary.desktop", body).unwrap();
        let names = |n: &[&str]| n.iter().map(|n| n.to_string()).collect::<Vec<_>>();
        let helper = "/x/DiscordCanary\0--type=zygote\0";
        assert!(only_once(&discord, &names(&["DiscordCanary"]), helper));
        assert!(!only_once(&discord, &names(&["DiscordCanary"]), "/x/DiscordCanary\0"));
        assert!(
            !only_once(&discord, &names(&["Discord"]), helper),
            "another edition of it"
        );
        let writer = "Type=Application\nName=LibreOffice Writer\nExec=libreoffice --writer %U";
        let writer = entry("/a/libreoffice-writer.desktop", writer).unwrap();
        assert!(only_once(&writer, &names(&["soffice.bin"]), "soffice.bin\0"));
        let editor = entry("/a/e.desktop", "Type=Application\nName=E\nExec=gedit").unwrap();
        assert!(!only_once(&editor, &names(&["gedit"]), "gedit\0"));
    }

    #[test]
    fn only_the_editor_that_opens_the_users_files_again_is_kept_apart() {
        let editor = entry(
            "e.desktop",
            "Type=Application\nName=Text Editor\nExec=gnome-text-editor %U",
        )
        .unwrap();
        assert!(brings_back(&editor.program));
        assert!(!brings_back("gnome-calculator") && !brings_back(""));
    }

    #[test]
    fn a_browser_gets_a_profile_of_its_own_or_is_stood_in_for() {
        let chrome = own_profile("google-chrome-stable", Path::new("/p"));
        assert_eq!(chrome[0], "--user-data-dir=/p");
        assert_eq!(own_profile("firefox", Path::new("/p"))[1..], ["--profile", "/p"]);
        assert!(own_profile("epiphany", Path::new("/p")).is_empty() && own_profile("", Path::new("/p")).is_empty());
        let e = entry(
            "/a/x.desktop",
            "Type=Application\nName=X\nExec=x\nCategories=Network;WebBrowser;",
        );
        assert!(e.unwrap().browser);
    }

    #[test]
    fn a_name_opens_one_known_thing_or_nothing() {
        let app = |f: &str, n: &str| Entry {
            path: format!("/a/{f}.desktop").into(),
            names: vec![n.into()],
            program: String::new(),
            by_bus: false,
            browser: false,
        };
        let list = [
            app("firefox", "Firefox"),
            app("org.gnome.TextEditor", "Text Editor"),
            app("org.gnome.Terminal", "Terminal"),
            app("term2", "Terminator"),
        ];
        let base = std::env::temp_dir().join(format!("colleo-launch-{}", std::process::id()));
        let home = base.join("home");
        std::fs::create_dir_all(home.join("Documents")).unwrap();
        std::fs::create_dir_all(base.join("other")).unwrap();
        let at = |n: &str| find(n, &list, &home);
        assert_eq!(at("firefox"), Some(Target::App(list[0].clone())));
        assert_eq!(at("ORG.GNOME.TEXTEDITOR"), Some(Target::App(list[1].clone())));
        assert_eq!(at("Text"), Some(Target::App(list[1].clone())));
        assert_eq!(at("Term"), None, "two apps start with it");
        assert!(matches!(at("Documents"), Some(Target::Folder(_))));
        assert!(matches!(at("~/Documents"), Some(Target::Folder(_))));
        assert_eq!(at("../other"), None, "outside the home folder");
        assert_eq!(at("/etc"), None);
        assert_eq!(at("file:///etc/passwd"), None);
        assert_eq!(
            at("https://example.com"),
            Some(Target::Url("https://example.com".into()))
        );
        std::fs::remove_dir_all(base).unwrap();
    }
}
