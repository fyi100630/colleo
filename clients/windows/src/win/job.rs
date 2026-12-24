//! This program and what it starts end together.

use windows::Win32::Foundation::{CloseHandle, HANDLE};
use windows::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, JOB_OBJECT_LIMIT_BREAKAWAY_OK, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JobObjectExtendedLimitInformation, SetInformationJobObject,
};
use windows::Win32::System::Threading::GetCurrentProcess;

pub struct Job(HANDLE);

/// The last handle of the job closes when this process ends, and Windows then
/// ends every process in it. None where the job cannot be made: then only the
/// closed stdin ends the brain.
pub fn keep_together() -> Option<Job> {
    // SAFETY: a job of our own, a struct of the size that is named with it, and
    // the pseudo handle of this process.
    unsafe {
        let job = CreateJobObjectW(None, None).ok()?;
        let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK;
        let set = SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            &limits as *const _ as *const _,
            size_of_val(&limits) as u32,
        )
        .and_then(|()| AssignProcessToJobObject(job, GetCurrentProcess()));
        if set.is_err() {
            let _ = CloseHandle(job);
            return None;
        }
        Some(Job(job))
    }
}

// Not closed on drop: that would end this process before it gave its exit code.
impl Job {
    pub fn handle(&self) -> HANDLE {
        self.0
    }
}
