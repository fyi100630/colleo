//! Password fields of the app in front, for blacking them out of a frame
//! before it is encoded (SecureFieldMask.swift). Their places only, never
//! their text.
//!
//! A thread of its own asks UI Automation; a frame takes an answer that was
//! asked for after the frame began, or for a slow app the last one, and waits
//! for the first. An app that does not answer in time holds the frame:
//! nothing is sent.

use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED, CoCreateInstance, CoInitializeEx};
use windows::Win32::System::Variant::VARIANT;
use windows::Win32::UI::Accessibility::{
    CUIAutomation8, IUIAutomation, IUIAutomation2, IUIAutomationCacheRequest, IUIAutomationCondition,
    TreeScope_Element, TreeScope_Subtree, UIA_BoundingRectanglePropertyId, UIA_IsPasswordPropertyId,
};
use windows::core::Interface;

use super::probe;

/// How long a frame waits for an answer of its own while there is an earlier one.
const FRESH: Duration = Duration::from_millis(300);
/// How long it waits for the first, and how old an earlier one may be.
const WAIT: Duration = Duration::from_millis(1500);
/// How long an app may take to answer Windows.
const ASK_MS: u32 = 1200;

pub const HELD: &str = "Colleo can't check the focused field for a password. Click into the app to continue.";

type Answer = Result<Vec<[f64; 4]>, String>;

#[derive(Default)]
struct Shared {
    want: Option<u32>,
    seen: Option<(u32, Instant, Answer)>,
    over: bool,
}

pub struct Mask(Arc<(Mutex<Shared>, Condvar)>);

struct Finder {
    uia: IUIAutomation,
    passwords: IUIAutomationCondition,
    places: IUIAutomationCacheRequest,
}

impl Finder {
    fn new() -> windows::core::Result<Finder> {
        // SAFETY: on the mask's own thread, which has a COM apartment.
        unsafe {
            let uia: IUIAutomation = CoCreateInstance(&CUIAutomation8, None, CLSCTX_INPROC_SERVER)?;
            if let Ok(more) = uia.cast::<IUIAutomation2>() {
                let _ = more.SetConnectionTimeout(ASK_MS);
                let _ = more.SetTransactionTimeout(ASK_MS);
            }
            let passwords = uia.CreatePropertyCondition(UIA_IsPasswordPropertyId, &VARIANT::from(true))?;
            let places = uia.CreateCacheRequest()?;
            places.AddProperty(UIA_BoundingRectanglePropertyId)?;
            places.SetTreeScope(TreeScope_Element)?;
            Ok(Finder { uia, passwords, places })
        }
    }

    /// The places of the password fields in every window of `pid` on the screen.
    fn fields(&self, pid: u32) -> Answer {
        let mut out = Vec::new();
        for (raw, w) in probe::windows() {
            if w.owner.pid != pid || !w.on_screen {
                continue;
            }
            let (_, root) = probe::owner_of(probe::hwnd(raw));
            // SAFETY: a window handle that may be stale: then the call fails.
            let root = match unsafe { self.uia.ElementFromHandle(probe::hwnd(root)) } {
                Ok(r) => r,
                Err(_) if probe::pid_of(probe::hwnd(raw)) == 0 => continue, // it closed meanwhile
                Err(_) => return Err(HELD.into()),
            };
            // SAFETY: a search by the app itself, with cached places only.
            unsafe {
                let found = match root.FindAllBuildCache(TreeScope_Subtree, &self.passwords, &self.places) {
                    Ok(f) => f,
                    // Nothing found is no error code but an empty pointer.
                    Err(e) if e.code().is_ok() => continue,
                    Err(_) => return Err(HELD.into()),
                };
                for i in 0..found.Length().unwrap_or(0) {
                    let r = found
                        .GetElement(i)
                        .and_then(|e| e.CachedBoundingRectangle())
                        .map_err(|_| HELD)?;
                    let [w, h] = [r.right - r.left, r.bottom - r.top];
                    if w > 0 && h > 0 {
                        out.push([r.left as f64, r.top as f64, w as f64, h as f64]);
                    }
                }
            }
        }
        Ok(out)
    }
}

impl Mask {
    pub fn new() -> Mask {
        let shared = Arc::new((Mutex::new(Shared::default()), Condvar::new()));
        let mine = shared.clone();
        std::thread::spawn(move || {
            // SAFETY: this thread's own apartment, for as long as it runs.
            let _ = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) };
            let finder = Finder::new();
            let (state, changed) = &*mine;
            let mut s = state.lock().unwrap_or_else(|e| e.into_inner());
            loop {
                if s.over {
                    return;
                }
                let Some(pid) = s.want.take() else {
                    s = changed.wait(s).unwrap_or_else(|e| e.into_inner());
                    continue;
                };
                drop(s);
                let asked = Instant::now();
                let answer = match &finder {
                    Ok(f) => f.fields(pid),
                    Err(_) => Err(HELD.into()),
                };
                s = state.lock().unwrap_or_else(|e| e.into_inner());
                s.seen = Some((pid, asked, answer));
                changed.notify_all();
            }
        });
        Mask(shared)
    }

    /// `[x, y, w, h]` in global pixels, as it is now; from an app that is slow
    /// to say, as it was a moment ago.
    pub fn fields(&self, pid: u32) -> Answer {
        let (state, changed) = &*self.0;
        let called = Instant::now();
        let mut s = state.lock().unwrap_or_else(|e| e.into_inner());
        s.want = Some(pid);
        changed.notify_all();
        loop {
            if let Some((of, asked, answer)) = &s.seen
                && *of == pid
                && (*asked >= called || called.elapsed() > FRESH && asked.elapsed() < WAIT)
            {
                return answer.clone();
            }
            if called.elapsed() > WAIT {
                return Err(HELD.into());
            }
            s = changed
                .wait_timeout(s, Duration::from_millis(50))
                .unwrap_or_else(|e| e.into_inner())
                .0;
        }
    }
}

impl Default for Mask {
    fn default() -> Self {
        Mask::new()
    }
}

impl Drop for Mask {
    fn drop(&mut self) {
        self.0.0.lock().unwrap_or_else(|e| e.into_inner()).over = true;
        self.0.1.notify_all();
    }
}
