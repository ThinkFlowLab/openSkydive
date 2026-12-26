//! A Windows job object: a program and every program it starts, which end together.

use std::io;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::process::Child;

use windows_sys::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation, SetInformationJobObject, TerminateJobObject,
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
};

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Ends {
    /// The programs end when the job is dropped, which Windows also does when this process ends in any way.
    WithUs,
    /// The programs end only through `end`.
    WhenTold,
}

pub struct Job(OwnedHandle);

impl Job {
    /// A job with `child` in it.
    // ponytail: what `child` starts before this call stays outside; start it suspended if a program is ever that quick.
    pub fn of(child: &Child, ends: Ends) -> io::Result<Self> {
        // SAFETY: both pointers may be null; the handle is owned here once it is known to be valid.
        let job = unsafe {
            let handle = CreateJobObjectW(std::ptr::null(), std::ptr::null());
            if handle.is_null() {
                return Err(io::Error::last_os_error());
            }
            Self(OwnedHandle::from_raw_handle(handle))
        };
        if ends == Ends::WithUs {
            let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
            limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let size = std::mem::size_of_val(&limits) as u32;
            // SAFETY: a live job, and a struct of the kind and size named.
            let set = unsafe {
                SetInformationJobObject(job.0.as_raw_handle(), JobObjectExtendedLimitInformation, (&raw const limits).cast(), size)
            };
            if set == 0 {
                return Err(io::Error::last_os_error());
            }
        }
        // SAFETY: two live handles.
        match unsafe { AssignProcessToJobObject(job.0.as_raw_handle(), child.as_raw_handle()) } {
            0 => Err(io::Error::last_os_error()),
            _ => Ok(job),
        }
    }

    /// Ends every program in the job.
    pub fn end(&self) {
        // SAFETY: a live job.
        if unsafe { TerminateJobObject(self.0.as_raw_handle(), 1) } == 0 {
            eprintln!("openSkydive: could not end a helper's programs: {}", io::Error::last_os_error());
        }
    }
}
