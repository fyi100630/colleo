//! An input method for Chinese or Japanese takes typed keys for its own. While
//! Colleo types finished characters it rests; then it comes back.
//!
//! It is one switch for the whole desktop. So a small shell of its own waits
//! for the end of the typing and turns it back on: also when Colleo is killed
//! half way, else the user could only write English from then on.

use std::process::{Child, Command, Stdio};

const PLAIN: &str = "xkb:us::eng";
/// $1: the engine, $2: `CHOSEN` before. Another engine now, or another choice, is the user's own.
/// It looks twice, because GNOME may set an engine at the same moment.
const IBUS_BACK: &str = r#"cat >/dev/null
for i in 1 2 3 4 5; do
  [ "$(gsettings get org.gnome.desktop.input-sources mru-sources 2>/dev/null)" = "$2" ] || exit 0
  case "$(timeout 2 ibus engine 2>/dev/null)" in
    xkb:us::eng | "") timeout 2 ibus engine "$1" >/dev/null 2>&1 ;;
    *) exit 0 ;;
  esac
done"#;
const FCITX_BACK: &str = r#"cat >/dev/null
for i in 1 2 3 4 5; do
  [ "$(timeout 2 fcitx5-remote 2>/dev/null)" = 2 ] && exit 0
  timeout 2 fcitx5-remote -o >/dev/null 2>&1
done"#;
/// GNOME puts what the user chose last in front of this list.
const CHOSEN: [&str; 3] = ["get", "org.gnome.desktop.input-sources", "mru-sources"];

#[derive(Debug, Default)]
pub struct InputMethod {
    /// Waits for the end of its input, which also comes when this process ends.
    back: Option<Child>,
    /// Where the programs are, in a test.
    path: Option<String>,
}

impl InputMethod {
    fn command(&self, program: &str) -> Command {
        let mut c = Command::new(program);
        if let Some(path) = &self.path {
            c.env("PATH", path);
        }
        c.stderr(Stdio::null());
        c
    }

    fn run(&self, program: &str, args: &[&str]) -> Option<String> {
        let out = self.command(program).args(args).stdin(Stdio::null()).output().ok()?;
        let said = String::from_utf8(out.stdout).ok()?;
        out.status.success().then(|| said.trim().to_string())
    }

    /// Starts what turns it back on. Without that nothing is turned off.
    fn promise(&mut self, script: &str, args: &[&str]) -> bool {
        let mut c = self.command("/bin/sh");
        c.args(["-c", script, "sh"]).args(args);
        c.stdin(Stdio::piped()).stdout(Stdio::null());
        #[cfg(unix)] // this file is checked for the other systems too
        std::os::unix::process::CommandExt::process_group(&mut c, 0);
        self.back = c.spawn().ok();
        self.back.is_some()
    }

    pub fn rest(&mut self, on: bool) {
        if !on {
            if let Some(mut back) = self.back.take() {
                drop(back.stdin.take());
                let _ = back.wait(); // else the next text could begin before it is back
            }
            return;
        }
        if self.back.is_some() {
            return;
        }
        // 2: an input method is active, 1: the plain keyboard.
        if self.run("fcitx5-remote", &[]).as_deref() == Some("2") {
            if !self.promise(FCITX_BACK, &[]) {
                return;
            }
            self.run("fcitx5-remote", &["-c"]);
        } else if let Some(engine) = self.run("ibus", &["engine"])
            && !engine.is_empty()
            && !engine.starts_with("xkb:")
        {
            let chosen = self.run("gsettings", &CHOSEN).unwrap_or_default();
            if !self.promise(IBUS_BACK, &[&engine, &chosen]) {
                return;
            }
            self.run("ibus", &["engine", PLAIN]);
        } else {
            return;
        }
        // The app in front hears of it a moment later.
        std::thread::sleep(std::time::Duration::from_millis(60));
    }
}

#[cfg(all(test, target_os = "linux"))]
mod tests {
    use super::*;
    use std::fs;
    use std::path::{Path, PathBuf};

    /// Programs that keep their state in files of a folder of the test.
    struct Desk(PathBuf);

    impl Desk {
        fn new(name: &str, ibus: Option<&str>, fcitx: Option<&str>) -> Desk {
            let d = std::env::temp_dir().join(format!("colleo-typing-{name}-{}", std::process::id()));
            fs::create_dir_all(&d).unwrap();
            let program = |name: &str, body: String| {
                use std::os::unix::fs::PermissionsExt;
                fs::write(d.join(name), format!("#!/bin/sh\n{body}")).unwrap();
                fs::set_permissions(d.join(name), fs::Permissions::from_mode(0o755)).unwrap();
            };
            // The ones of whoever runs the test are not asked.
            program("ibus", "exit 1\n".into());
            program("fcitx5-remote", "exit 1\n".into());
            let at = d.display();
            if let Some(engine) = ibus {
                fs::write(d.join("engine"), engine).unwrap();
                program(
                    "ibus",
                    format!("if [ $# = 2 ]; then printf %s \"$2\" >{at}/engine; else cat {at}/engine; fi\n"),
                );
            }
            if let Some(state) = fcitx {
                fs::write(d.join("state"), state).unwrap();
                program(
                    "fcitx5-remote",
                    format!(
                        "case \"$1\" in -c) printf 1 >{at}/state;; -o) printf 2 >{at}/state;; *) cat {at}/state;; esac\n"
                    ),
                );
            }
            fs::write(d.join("mru"), "[('ibus', 'chewing'), ('xkb', 'us')]").unwrap();
            program("gsettings", format!("cat {at}/mru\n"));
            Desk(d)
        }
        fn method(&self) -> InputMethod {
            InputMethod {
                back: None,
                path: Some(format!("{}:/usr/bin:/bin", self.0.display())),
            }
        }
        fn is(&self, file: &str) -> String {
            fs::read_to_string(Path::new(&self.0).join(file)).unwrap()
        }
    }

    impl Drop for Desk {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn an_input_method_rests_and_comes_back() {
        let d = Desk::new("ibus", Some("chewing"), None);
        let mut m = d.method();
        for _ in 0..2 {
            m.rest(true);
            m.rest(true);
            assert_eq!(d.is("engine"), PLAIN);
            m.rest(false);
            m.rest(false);
            assert_eq!(d.is("engine"), "chewing");
        }
        let d = Desk::new("fcitx", None, Some("2"));
        let mut m = d.method();
        m.rest(true);
        assert_eq!(d.is("state"), "1");
        m.rest(false);
        assert_eq!(d.is("state"), "2");
    }

    #[test]
    fn it_comes_back_when_colleo_ends_half_way() {
        let d = Desk::new("ends", Some("chewing"), None);
        let mut m = d.method();
        m.rest(true);
        assert_eq!(d.is("engine"), PLAIN);
        drop(m); // the pipe closes, as it does when the process is killed
        for _ in 0..200 {
            if d.is("engine") == "chewing" {
                return;
            }
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        panic!("still {}", d.is("engine"));
    }

    #[test]
    fn what_the_user_chooses_meanwhile_stays() {
        let d = Desk::new("other", Some("chewing"), None);
        let mut m = d.method();
        m.rest(true);
        fs::write(d.0.join("engine"), "libpinyin").unwrap();
        m.rest(false);
        assert_eq!(d.is("engine"), "libpinyin");
        let d = Desk::new("plain", Some("chewing"), None);
        let mut m = d.method();
        m.rest(true);
        fs::write(d.0.join("mru"), "[('xkb', 'us'), ('ibus', 'chewing')]").unwrap();
        m.rest(false);
        assert_eq!(d.is("engine"), PLAIN);
    }

    #[test]
    fn a_plain_keyboard_is_left_alone() {
        for (ibus, fcitx) in [(Some(PLAIN), Some("1")), (Some(""), None), (None, None)] {
            let d = Desk::new("none", ibus, fcitx);
            let mut m = d.method();
            m.rest(true);
            assert!(m.back.is_none());
        }
    }
}
