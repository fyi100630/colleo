//! The real Windows backends. Compiled on Windows only; every decision they
//! make lives in the OS-neutral modules next to this one, tested on any OS.

pub mod ax;
pub mod capture;
pub mod input;
pub mod job;
pub mod jpeg;
pub mod lock;
pub mod monitor;
pub mod pdf;
pub mod probe;
pub mod secure;
pub mod shell;

use colleo_client_core::backend::Backends;
use colleo_client_core::privacy::TargetBinding;
use colleo_client_core::protocol::Mode;
use windows::Win32::System::Com::{COINIT_MULTITHREADED, CoInitializeEx};
use windows::Win32::UI::HiDpi::{DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, SetProcessDpiAwarenessContext};

use crate::winlist;

/// Once per process, on the thread that runs the session: per-monitor DPI
/// awareness (every coordinate is a physical pixel) and a COM apartment.
pub fn init() -> Result<(), String> {
    // SAFETY: process-wide settings, called before any window or COM object.
    unsafe {
        // Fails when already set (by a manifest): fine either way.
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        let hr = CoInitializeEx(None, COINIT_MULTITHREADED);
        if hr.is_err() {
            return Err(format!("COM: {}", windows::core::Error::from(hr)));
        }
    }
    Ok(())
}

/// The app instance for `--private NAME`: the process of the topmost visible
/// window whose executable is NAME.exe (a Store app's through its frame).
/// When none matches, the error lists the windows that were considered.
pub fn find_target(name: &str) -> Result<TargetBinding, String> {
    winlist::find_target_in(
        &probe::raw_windows(),
        name,
        &probe::memo_start_time(),
        &probe::image_path,
        &probe::title,
    )
}

/// Capture, UI Automation, input and the process probe. `target` is the
/// bound instance in Private mode; None for full screen.
pub fn backends(target: Option<TargetBinding>, background: bool) -> Result<Backends, String> {
    Ok(Backends {
        capture: Box::new(capture::WinCapture::new(target)?),
        ax: Box::new(ax::WinAx::new(background)?),
        input: Box::new(input::WinInput::default()),
        probe: Box::new(probe::WinProbe),
    })
}

/// The OS side of one app session.
pub fn app_parts(hello: &colleo_client_core::app::Hello) -> Result<colleo_client_core::app::Parts, String> {
    use colleo_client_core::hands::HandsBackend;

    if hello.own_screen {
        return Err("Colleo has no screen of its own on Windows.".into()); // it would act on the user's
    }
    let target = match hello.private.as_deref() {
        Some(name) => Some(crate::app::pick(&probe::running(), name, &probe::start_time)?),
        None => None,
    };
    let mut capture = capture::WinCapture::new(target)?;
    capture.mask = Some(secure::Mask::new());
    let monitor = monitor::Monitor::start()?;
    Ok(colleo_client_core::app::Parts {
        backends: Backends {
            capture: Box::new(capture),
            ax: Box::new(ax::WinAx::new(hello.mode == Mode::Background)?),
            input: Box::new(input::WinInput::settling()),
            probe: Box::new(probe::WinProbe),
        },
        target,
        monitor: Box::new(move || monitor.drain()),
        opener: Some(Box::new(shell::open)),
        desktop: Some(Box::new(shell::desktop)),
        takeover: true,
        kept: None,
        hands: Some(Box::new(|| {
            Ok(HandsBackend {
                input: Box::new(input::WinInput::users()),
                locked: Box::new(shell::locked_now_and_then()),
                // SendInput's Unicode characters pass by an input method.
                plain: Box::new(|_| {}),
            })
        })),
    })
}
