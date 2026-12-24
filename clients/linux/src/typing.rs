//! An input method for Chinese or Japanese takes typed keys for its own. While
//! a phone types finished characters it rests; then it comes back.

use std::process::{Command, Stdio};

#[derive(Debug, Default, PartialEq)]
pub struct InputMethod {
    was: Option<Was>,
}

#[derive(Debug, PartialEq)]
enum Was {
    Ibus(String),
    Fcitx,
}

fn run(program: &str, args: &[&str]) -> Option<String> {
    let out = Command::new(program)
        .args(args)
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output()
        .ok()?;
    let said = String::from_utf8(out.stdout).ok()?;
    out.status.success().then(|| said.trim().to_string())
}

impl InputMethod {
    pub fn rest(&mut self, on: bool) {
        self.rest_with(on, &run);
        if on && self.was.is_some() {
            // The app in front hears of it a moment later.
            std::thread::sleep(std::time::Duration::from_millis(60));
        }
    }

    fn rest_with(&mut self, on: bool, run: &dyn Fn(&str, &[&str]) -> Option<String>) {
        if !on {
            match self.was.take() {
                Some(Was::Ibus(engine)) => run("ibus", &["engine", &engine]),
                Some(Was::Fcitx) => run("fcitx5-remote", &["-o"]),
                None => None,
            };
            return;
        }
        if self.was.is_some() {
            return;
        }
        // 2: an input method is active, 1: the plain keyboard.
        if run("fcitx5-remote", &[]).as_deref() == Some("2") {
            run("fcitx5-remote", &["-c"]);
            self.was = Some(Was::Fcitx);
        } else if let Some(engine) = run("ibus", &["engine"]).filter(|e| !e.is_empty() && !e.starts_with("xkb:")) {
            run("ibus", &["engine", "xkb:us::eng"]);
            self.was = Some(Was::Ibus(engine));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    fn with(fcitx: Option<&str>, ibus: Option<&str>) -> Vec<String> {
        let ran = RefCell::new(Vec::new());
        let run = |p: &str, a: &[&str]| {
            if a.is_empty() {
                return fcitx.map(String::from);
            }
            if a == ["engine"] {
                return ibus.map(String::from);
            }
            ran.borrow_mut().push(format!("{p} {}", a.join(" ")));
            Some(String::new())
        };
        let mut m = InputMethod::default();
        m.rest_with(true, &run);
        m.rest_with(true, &run);
        m.rest_with(false, &run);
        m.rest_with(false, &run);
        ran.into_inner()
    }

    #[test]
    fn an_input_method_rests_and_comes_back() {
        assert_eq!(with(Some("2"), None), ["fcitx5-remote -c", "fcitx5-remote -o"]);
        assert_eq!(
            with(None, Some("chewing")),
            ["ibus engine xkb:us::eng", "ibus engine chewing"]
        );
        assert!(with(Some("1"), Some("xkb:us::eng")).is_empty());
        assert!(with(None, None).is_empty());
    }
}
