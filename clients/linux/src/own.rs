//! A screen of Colleo's own for Background: no window of the user's desktop is
//! touched, so here the pointer and the keyboard are real ones. macOS can send
//! a click to one app; on Wayland no program can, and X11 apps ignore it.
//!
//! It is an X server without a monitor (Xvfb) that only this process has the
//! key to, with a session bus, a runtime folder and a clipboard of its own, so
//! an app opened there is a new one and never the user's. It lasts as long as
//! Colleo runs: what is open there is still open for the next task.

use std::io::{BufRead, BufReader, Read, Write};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;

use crate::x11::X11;

pub const SIZE: [u16; 2] = [1440, 900];

pub const MISSING: &str = "Colleo's own screen needs Xvfb. Install it with: sudo apt install xvfb";

/// $1: its folder, $2: WxH. Says the display's number, waits for the end of its
/// input, which also comes when Colleo is killed, and leaves nothing behind.
const KEEPER: &str = r#"umask 077
d=$1
Xvfb -displayfd 3 -screen 0 "$2x24" -auth "$d/key" -nolisten tcp -noreset 3>"$d/number" >/dev/null 2>&1 &
x=$!
for i in $(seq 100); do [ -s "$d/number" ] && break; kill -0 $x 2>/dev/null || exit 1; sleep 0.05; done
read -r n <"$d/number" || exit 1
export DISPLAY=":$n" XAUTHORITY="$d/key"
dbus-daemon --session --nofork --nopidfile --nosyslog --address="unix:path=$d/bus" >/dev/null 2>&1 &
b=$!
for i in $(seq 100); do [ -S "$d/bus" ] && break; kill -0 $b 2>/dev/null || break; sleep 0.05; done
echo "$n"
cat >/dev/null
kill $x $b 2>/dev/null
wait
fusermount3 -uz "$d/run/doc" 2>/dev/null
rm -rf --one-file-system -- "$d""#;

/// Where an app has to be started to show there.
#[derive(Clone)]
pub struct Place {
    pub display: String,
    pub cookie: Vec<u8>,
    pub bus: String,
    pub env: Vec<(String, String)>,
}

/// What an app could follow back to the user's own desktop, or Colleo's own business.
fn stays_out(name: &str) -> bool {
    name.starts_with("COLLEO")
        || [
            "WAYLAND_DISPLAY",
            "WAYLAND_SOCKET",
            "GNOME_SETUP_DISPLAY",
            "XDG_ACTIVATION_TOKEN",
            "DESKTOP_STARTUP_ID",
            "AT_SPI_BUS_ADDRESS",
            "IBUS_ADDRESS",
            "SESSION_MANAGER",
        ]
        .contains(&name)
}

impl Place {
    /// The environment of what runs there, for a program that has the user's.
    pub fn dress(&self, command: &mut Command) {
        for (name, _) in std::env::vars_os() {
            if stays_out(&name.to_string_lossy()) {
                command.env_remove(name);
            }
        }
        command.envs(self.env.iter().map(|(k, v)| (k, v)));
    }
}

struct Own {
    place: Place,
    /// Ends with its input, and that ends with this process.
    keeper: Child,
    /// The apps there may use the user's keyring.
    keyring: bool,
}

static OWN: Mutex<Option<Own>> = Mutex::new(None);

/// The screen, started when it is not there yet. With another choice about the
/// keyring it is a new one: an app that runs keeps what it was given.
pub fn screen(keyring: bool) -> Result<Place, String> {
    let mut own = OWN.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(there) = &mut *own {
        let same = there.keyring == keyring;
        if same && matches!(there.keeper.try_wait(), Ok(None)) && X11::at(&there.place).is_ok() {
            return Ok(there.place.clone());
        }
        drop(there.keeper.stdin.take());
        let _ = there.keeper.wait(); // it takes its folder away, and the new one has the same
    }
    *own = None;
    let new = start(keyring)?;
    let place = new.place.clone();
    *own = Some(new);
    Ok(place)
}

fn start(keyring: bool) -> Result<Own, String> {
    let e = |what: &str, err: std::io::Error| format!("Colleo's own screen: {what}: {err}");
    let base = std::env::var_os("XDG_RUNTIME_DIR")
        .filter(|d| !d.is_empty())
        .ok_or("Colleo's own screen needs XDG_RUNTIME_DIR")?;
    let folder = PathBuf::from(base).join(format!("colleo-screen-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&folder); // of one that ended a moment ago
    for d in [folder.clone(), folder.join("run")] {
        use std::os::unix::fs::DirBuilderExt;
        std::fs::DirBuilder::new()
            .mode(0o700)
            .create(d)
            .map_err(|err| e("its folder", err))?;
    }
    let mut cookie = vec![0; 16];
    std::fs::File::open("/dev/urandom")
        .and_then(|mut f| f.read_exact(&mut cookie))
        .map_err(|err| e("its key", err))?;
    {
        use std::os::unix::fs::OpenOptionsExt;
        std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(folder.join("key"))
            .and_then(|mut f| f.write_all(&key_file(&cookie)))
            .map_err(|err| e("its key", err))?;
    }
    let path = |name: &str| folder.join(name).to_string_lossy().into_owned();
    let bus = format!("unix:path={}", path("bus"));
    let mut place = Place {
        display: String::new(),
        cookie,
        env: [
            ("XAUTHORITY", path("key").as_str()),
            ("DBUS_SESSION_BUS_ADDRESS", &bus),
            ("XDG_RUNTIME_DIR", &path("run")),
            ("XDG_SESSION_TYPE", "x11"),
            ("GDK_BACKEND", "x11"),
            ("QT_QPA_PLATFORM", "xcb"),
            ("MOZ_ENABLE_WAYLAND", "0"),
            ("ELECTRON_OZONE_PLATFORM_HINT", "x11"),
            // Text is typed as it is meant: an input method would take the keys for its own.
            ("GTK_IM_MODULE", "gtk-im-context-simple"),
            ("QT_IM_MODULE", "none"),
            ("XMODIFIERS", "@im=none"),
            ("NO_AT_BRIDGE", "0"),
            // dbus-broker has the user's systemd start what is asked for, and does not find
            // it from here: no registry, and then no app tells where its password fields are.
            ("ATSPI_DBUS_IMPLEMENTATION", "dbus-daemon"),
            ("GVFS_DISABLE_FUSE", "1"),
            // It has no graphics card: a driver that expects one shows no window, or a black one.
            ("LIBGL_ALWAYS_SOFTWARE", "1"),
            ("__GLX_VENDOR_LIBRARY_NAME", "mesa"),
            ("GSK_RENDERER", "cairo"),
            ("QT_QUICK_BACKEND", "software"),
            ("QT_XCB_GL_INTEGRATION", "none"),
            ("WEBKIT_DISABLE_DMABUF_RENDERER", "1"),
            ("WEBKIT_DISABLE_COMPOSITING_MODE", "1"),
        ]
        .map(|(k, v)| (k.to_string(), v.to_string()))
        .to_vec(),
        bus,
    };
    let mut command = Command::new("/bin/sh");
    place.dress(&mut command);
    command.args(["-c", KEEPER, "sh", &folder.to_string_lossy()]);
    command.arg(format!("{}x{}", SIZE[0], SIZE[1]));
    command
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    // A Ctrl+C in the user's terminal is not for it: it ends after Colleo did.
    std::os::unix::process::CommandExt::process_group(&mut command, 0);
    let mut keeper = command.spawn().map_err(|err| e("it does not start", err))?;
    let mut number = String::new();
    if let Some(out) = keeper.stdout.take() {
        let _ = BufReader::new(out).read_line(&mut number);
    }
    let number = number.trim();
    if number.is_empty() || !number.bytes().all(|b| b.is_ascii_digit()) {
        drop(keeper.stdin.take());
        let _ = keeper.wait();
        let _ = std::fs::remove_dir_all(&folder);
        return Err(MISSING.into());
    }
    place.display = format!(":{number}");
    place.env.push(("DISPLAY".into(), place.display.clone()));
    let x = X11::at(&place)?;
    crate::own_windows::keep(x)?;
    if keyring {
        crate::keyring::share(&place.bus)?; // before an app there asks, and a second keyring starts
    }
    Ok(Own { place, keeper, keyring })
}

/// The Xauthority format: any host, any display, this cookie.
fn key_file(cookie: &[u8]) -> Vec<u8> {
    let mut out = vec![0xff, 0xff];
    for field in [b"".as_slice(), b"", b"MIT-MAGIC-COOKIE-1", cookie] {
        out.extend((field.len() as u16).to_be_bytes());
        out.extend(field);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nothing_there_leads_back_to_the_users_desktop() {
        for name in ["WAYLAND_DISPLAY", "COLLEO_OWNER_TOKEN", "AT_SPI_BUS_ADDRESS"] {
            assert!(stays_out(name), "{name}");
        }
        assert!(!stays_out("HOME") && !stays_out("LANG"));
    }

    #[test]
    fn the_key_is_for_every_display_of_this_computer() {
        let file = key_file(&[7; 16]);
        assert_eq!(&file[..8], [0xff, 0xff, 0, 0, 0, 0, 0, 18]);
        assert_eq!(&file[8..26], b"MIT-MAGIC-COOKIE-1");
        assert_eq!(&file[26..], [&[0, 16][..], &[7; 16]].concat());
    }
}
