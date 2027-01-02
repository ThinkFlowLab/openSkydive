#[macro_use]
pub mod said;
pub mod agent;
mod app;
pub mod alarm_window;
pub mod backend;
pub mod bar_spot;
pub mod brain;
pub mod callers;
pub mod chatgpt;
pub mod dev_home;
pub mod doctor;
pub mod esc_esc;
pub mod focus;
#[cfg(windows)]
mod glass;
pub mod hands;
pub mod history;
pub mod install;
#[cfg(windows)]
mod job;
pub mod key_hold;
pub mod keys;
pub mod language;
pub mod layout;
pub mod live_task;
pub mod login_env;
mod login_item;
pub mod mcp_mode;
pub mod native_text;
pub mod notes;
pub mod one_copy;
mod overlay_window;
mod page_zoom;
#[cfg(target_os = "macos")]
mod pointer;
pub mod model_ref;
pub mod permissions;
pub mod programs;
pub mod providers;
pub mod remembered;
pub mod remote;
pub mod ring;
pub mod running_apps;
pub mod settings;
pub mod shortcuts;
pub mod timers;
pub mod tracker;
pub mod update;
pub mod voice;
pub mod voice_chat;
pub mod voice_setup;

pub use app::run;
