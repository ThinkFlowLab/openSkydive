// Hides the console window on Windows release builds.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    #[cfg(all(windows, not(debug_assertions)))]
    attach_parent_console();
    openskydive_lib::run()
}

/// GUI builds have no console. Preserve redirected pipes, in particular the MCP transport.
#[cfg(all(windows, not(debug_assertions)))]
fn attach_parent_console() {
    use windows_sys::Win32::System::Console::{
        AttachConsole, GetStdHandle, ATTACH_PARENT_PROCESS, STD_ERROR_HANDLE, STD_INPUT_HANDLE, STD_OUTPUT_HANDLE,
    };
    // SAFETY: these calls take only predefined numeric constants and allocate no console.
    unsafe {
        if [STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE].iter().all(|&id| GetStdHandle(id).is_null()) {
            AttachConsole(ATTACH_PARENT_PROCESS);
        }
    }
}
