//! The user's keyring for the apps on Colleo's own screen, only when they
//! turned that on in Settings. The session bus there has no way to theirs, so
//! an app that keeps its sign-in in the keyring finds a second, locked one, and
//! its password dialog is where nobody can type. This passes on what is said
//! to the Secret Service (`org.freedesktop.secrets`), and nothing else. When
//! it has to ask something, the user's own desktop shows it.

use zbus::blocking::{Connection, MessageIterator, connection};
use zbus::message::{Message, Type};
use zbus::names::BusName;
use zbus::zvariant::Structure;

const NAME: &str = "org.freedesktop.secrets";
const PLACE: &str = "/org/freedesktop/secrets";
const REFUSED: &str = "org.freedesktop.DBus.Error.AccessDenied";

/// Whether a call may go to the user's desktop: to the Secret Service's own objects alone.
fn passes(path: &str, interface: Option<&str>) -> bool {
    let place = path == PLACE || path.strip_prefix(PLACE).is_some_and(|rest| rest.starts_with('/'));
    place
        && interface.is_none_or(|i| {
            i.starts_with("org.freedesktop.Secret.")
                || ["org.freedesktop.DBus.Properties", "org.freedesktop.DBus.Introspectable"].contains(&i)
        })
}

/// Passes it on from the bus at `there` until that one ends.
pub fn share(there: &str) -> Result<(), String> {
    let theirs = connection::Builder::session().and_then(|b| b.build()).map_err(e)?;
    between(there, theirs)
}

fn e(err: zbus::Error) -> String {
    format!("the keyring can not be shared with Colleo's own screen: {err}")
}

fn between(there: &str, theirs: Connection) -> Result<(), String> {
    let there = connection::Builder::address(there).and_then(|b| b.build()).map_err(e)?;
    let rule = zbus::MatchRule::builder()
        .msg_type(Type::Signal)
        .sender(NAME)
        .and_then(|r| r.path_namespace(PLACE))
        .map_err(e)?
        .build();
    let news = MessageIterator::for_match_rule(rule, &theirs, Some(64)).map_err(e)?;
    // Before the name is there, so that no call is missed.
    let calls = MessageIterator::from(&there);
    there.request_name(NAME).map_err(e)?;
    let back = there.clone();
    let thread = |name: &str| std::thread::Builder::new().name(name.into());
    thread("colleo-keyring-news")
        .spawn(move || {
            for msg in news.flatten() {
                let _ = signal(&back, &msg);
            }
        })
        .map_err(|err| format!("keyring thread: {err}"))?;
    thread("colleo-keyring")
        .spawn(move || {
            for msg in calls.flatten() {
                if msg.message_type() == Type::MethodCall {
                    let _ = call(&there, &theirs, &msg);
                }
            }
            let _ = theirs.close(); // that ends the other thread, and the sessions made for the apps there
        })
        .map_err(|err| format!("keyring thread: {err}"))?;
    Ok(())
}

/// Hands on what a message carries, whatever that is; None for an empty one.
fn cargo<T>(msg: &Message, on: impl FnOnce(Option<&Structure>) -> zbus::Result<T>) -> zbus::Result<T> {
    let body = msg.body();
    if body.is_empty() {
        return on(None);
    }
    on(Some(&body.deserialize::<Structure>()?))
}

fn call(there: &Connection, theirs: &Connection, msg: &Message) -> zbus::Result<()> {
    let head = msg.header();
    let (Some(path), Some(member)) = (head.path(), head.member()) else {
        return Ok(());
    };
    let interface = head.interface();
    if !passes(path.as_str(), interface.map(|i| i.as_str())) {
        return there.reply_error(&head, REFUSED, &("Only the keyring is shared.",));
    }
    let said = cargo(msg, |body| match body {
        Some(body) => theirs.call_method(Some(NAME), path, interface, member, body),
        None => theirs.call_method(Some(NAME), path, interface, member, &()),
    });
    match said {
        Ok(reply) => cargo(&reply, |body| match body {
            Some(body) => there.reply(&head, body),
            None => there.reply(&head, &()),
        }),
        Err(zbus::Error::MethodError(name, why, _)) => {
            there.reply_error(&head, name.as_str(), &(why.unwrap_or_default(),))
        }
        Err(err) => there.reply_error(&head, "org.freedesktop.DBus.Error.Failed", &(err.to_string(),)),
    }
}

fn signal(there: &Connection, msg: &Message) -> zbus::Result<()> {
    let head = msg.header();
    let (Some(path), Some(interface), Some(member)) = (head.path(), head.interface(), head.member()) else {
        return Ok(());
    };
    cargo(msg, |body| match body {
        Some(body) => there.emit_signal(None::<BusName>, path, interface, member, body),
        None => there.emit_signal(None::<BusName>, path, interface, member, &()),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;
    use std::process::{Child, Command, Stdio};
    use std::time::{Duration, Instant};
    use zbus::zvariant::{ObjectPath, OwnedObjectPath, OwnedValue, Value};

    struct Bus(Child, String, std::path::PathBuf);
    impl Bus {
        fn new(name: &str) -> Option<Bus> {
            let at = std::env::temp_dir().join(format!("colleo-{name}-{}", std::process::id()));
            let _ = std::fs::remove_file(&at);
            let address = format!("unix:path={}", at.display());
            let child = Command::new("dbus-daemon")
                .args(["--session", "--nofork", "--nopidfile", "--nosyslog"])
                .arg(format!("--address={address}"))
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn()
                .ok()?;
            let end = Instant::now() + Duration::from_secs(5);
            while !at.exists() && Instant::now() < end {
                std::thread::sleep(Duration::from_millis(20));
            }
            Some(Bus(child, address, at))
        }
        fn join(&self) -> Connection {
            connection::Builder::address(self.1.as_str()).unwrap().build().unwrap()
        }
    }
    impl Drop for Bus {
        fn drop(&mut self) {
            let _ = self.0.kill();
            let _ = self.0.wait();
            let _ = std::fs::remove_file(&self.2);
        }
    }

    struct Keyring;
    #[zbus::interface(name = "org.freedesktop.Secret.Service")]
    impl Keyring {
        fn open_session(&self, kind: &str, _input: Value<'_>) -> (OwnedValue, OwnedObjectPath) {
            let path = ObjectPath::try_from("/org/freedesktop/secrets/session/s1").unwrap();
            (Value::from(kind).try_to_owned().unwrap(), path.into())
        }
        fn search_items(&self, about: HashMap<String, String>) -> zbus::fdo::Result<Vec<String>> {
            about
                .get("app")
                .map(|a| vec![a.clone()])
                .ok_or(zbus::fdo::Error::InvalidArgs("no app".into()))
        }
    }

    #[test]
    fn only_the_keyring_is_passed_on() {
        let service = Some("org.freedesktop.Secret.Service");
        assert!(passes(PLACE, service) && passes("/org/freedesktop/secrets/collection/login", service));
        assert!(passes(PLACE, Some("org.freedesktop.DBus.Properties")) && passes(PLACE, None));
        for (path, interface) in [
            ("/", service),
            ("/org/freedesktop/secretsX", service),
            ("/org/freedesktop/portal/desktop", service),
            (PLACE, Some("org.gnome.keyring.InternalUnsupportedGuiltRiddenInterface")),
        ] {
            assert!(!passes(path, interface), "{path}");
        }
    }

    #[test]
    fn an_app_there_reaches_the_users_keyring_and_hears_from_it() {
        let (Some(user), Some(own)) = (Bus::new("keyring-user"), Bus::new("keyring-own")) else {
            return; // no dbus-daemon here
        };
        let service = user.join();
        service.object_server().at(PLACE, Keyring).unwrap();
        service.request_name(NAME).unwrap();
        between(&own.1, user.join()).unwrap();

        let app = own.join();
        let secret = Some("org.freedesktop.Secret.Service");
        let opened = app
            .call_method(Some(NAME), PLACE, secret, "OpenSession", &("plain", Value::from("")))
            .unwrap();
        let (kind, session): (OwnedValue, OwnedObjectPath) = opened.body().deserialize().unwrap();
        assert_eq!(<&str>::try_from(&kind).unwrap(), "plain");
        assert_eq!(session.as_str(), "/org/freedesktop/secrets/session/s1");

        let search = |about: HashMap<&str, &str>| app.call_method(Some(NAME), PLACE, secret, "SearchItems", &(about,));
        let found: Vec<String> = search(HashMap::from([("app", "chat")]))
            .unwrap()
            .body()
            .deserialize()
            .unwrap();
        assert_eq!(found, ["chat"]);
        let Err(zbus::Error::MethodError(name, why, _)) = search(HashMap::new()) else {
            panic!("its own error comes back");
        };
        assert_eq!(name.as_str(), "org.freedesktop.DBus.Error.InvalidArgs");
        assert_eq!(why.as_deref(), Some("no app"));
        let elsewhere = app.call_method(Some(NAME), "/org/other", secret, "OpenSession", &());
        assert!(matches!(elsewhere, Err(zbus::Error::MethodError(n, ..)) if n.as_str() == REFUSED));

        let rule = zbus::MatchRule::builder()
            .msg_type(Type::Signal)
            .member("Completed")
            .unwrap()
            .build();
        let mut heard = MessageIterator::for_match_rule(rule, &app, None).unwrap();
        let prompt = "/org/freedesktop/secrets/prompt/p1";
        service
            .emit_signal(
                None::<BusName>,
                prompt,
                "org.freedesktop.Secret.Prompt",
                "Completed",
                &(false, Value::from("ok")),
            )
            .unwrap();
        let msg = heard.next().unwrap().unwrap();
        assert_eq!(msg.header().path().unwrap().as_str(), prompt);
        let (dismissed, _): (bool, OwnedValue) = msg.body().deserialize().unwrap();
        assert!(!dismissed);
    }
}
