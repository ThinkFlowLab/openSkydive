//! One copy of the app runs on a settings folder: a later start asks that copy to open its bar, and ends.
//! The running copy has a file lock, which the system releases when its process ends, however it ends.

use std::fs::{self, File, OpenOptions, TryLockError};
use std::io::{self, BufRead, BufReader, Read, Seek, Write};
use std::net::{Ipv4Addr, TcpListener, TcpStream};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc};
use std::thread;
use std::time::Duration;

use serde::{Deserialize, Serialize};

use crate::dev_home;
use crate::remote::{authenticates, new_token};

/// Locked by the running copy until it ends.
const RUNNING: &str = "running.lock";
/// Says where the running copy listens. Locked only while a start looks for that copy.
const CONTACT: &str = "running.json";
const OPENED: &str = "opened";
/// The longest line read from the other side.
const MAX_LINE: u64 = 4096;
const ASK_TIMEOUT: Duration = Duration::from_secs(1);
const ANSWER_TIMEOUT: Duration = Duration::from_secs(3);

/// What a start of the app finds in the settings folder.
pub enum Start {
    /// No other copy runs: this one goes on, and gets a message for each later start.
    First(Running, mpsc::Receiver<()>),
    /// Another copy runs and opens its bar.
    Second,
}

/// The running copy's claim on the settings folder. The process ending releases it too.
pub struct Running {
    lock: File,
    ending: Arc<AtomicBool>,
}

impl Running {
    /// The app is ending, perhaps to start again at once: the next start is the first one.
    pub fn end(&self) -> io::Result<()> {
        self.ending.store(true, Ordering::SeqCst);
        self.lock.unlock()
    }
}

#[derive(Serialize, Deserialize)]
struct Contact {
    port: u16,
    token: String,
}

/// Claims `folder` for this copy, or has the copy that runs there open its bar. A copy that does not answer gets
/// `patience` to end. The error is why neither happened.
pub fn start(folder: &Path, patience: Duration) -> io::Result<Start> {
    fs::create_dir_all(folder)?;
    let mut contact = open(&folder.join(CONTACT))?;
    // One start at a time, so that what is read below is what the running copy wrote.
    contact.lock()?;
    let running = open(&folder.join(RUNNING))?;
    match running.try_lock() {
        Ok(()) => listen(&mut contact, running),
        Err(TryLockError::Error(error)) => Err(error),
        Err(TryLockError::WouldBlock) if opened_by(&mut contact).unwrap_or(false) => Ok(Start::Second),
        Err(TryLockError::WouldBlock) => listen(&mut contact, once_free(running, patience)?),
    }
}

/// Says on stderr why a second start ends, and returns the exit code it ends with.
pub fn say_it_runs(folder: &Path) -> i32 {
    eprintln!(
        "openSkydive already runs with the settings in {}, and opens its bar. To run another copy beside it, set {} to \
         another folder.",
        folder.display(),
        dev_home::VARIABLE,
    );
    0
}

/// A file that only this user can read, where the system has such modes.
fn open(path: &Path) -> io::Result<File> {
    let mut options = OpenOptions::new();
    options.read(true).write(true).create(true).truncate(false);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    options.open(path)
}

/// Asks the running copy to open its bar, and says whether it does.
fn opened_by(contact: &mut File) -> io::Result<bool> {
    let mut text = String::new();
    contact.read_to_string(&mut text)?;
    let Contact { port, token } = serde_json::from_str(&text)?;
    let mut stream = TcpStream::connect_timeout(&(Ipv4Addr::LOCALHOST, port).into(), ANSWER_TIMEOUT)?;
    writeln!(stream, "{}", serde_json::json!({ "token": token }))?;
    Ok(line_from(&stream, ANSWER_TIMEOUT)? == OPENED)
}

fn line_from(stream: &TcpStream, timeout: Duration) -> io::Result<String> {
    stream.set_read_timeout(Some(timeout))?;
    let mut line = String::new();
    BufReader::new(stream).take(MAX_LINE).read_line(&mut line)?;
    Ok(line.trim_end().to_string())
}

/// The lock once the copy that has it has ended.
fn once_free(running: File, patience: Duration) -> io::Result<File> {
    let (free, freed) = mpsc::channel();
    thread::spawn(move || free.send(running.lock().map(|()| running)));
    freed.recv_timeout(patience).map_err(|_| io::Error::other("the copy that runs does not answer"))?
}

fn listen(contact: &mut File, lock: File) -> io::Result<Start> {
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?;
    let here = Contact { port: listener.local_addr()?.port(), token: new_token() };
    let text = serde_json::to_string(&here)?;
    contact.rewind()?;
    contact.write_all(text.as_bytes())?;
    contact.set_len(text.len() as u64)?;
    let (ask, asks) = mpsc::channel();
    let ending = Arc::new(AtomicBool::new(false));
    let running = Running { lock, ending: ending.clone() };
    thread::spawn(move || {
        for stream in listener.incoming().map_while(Result::ok) {
            answer(stream, &here.token, &ending, &ask);
        }
    });
    Ok(Start::First(running, asks))
}

/// Passes a later start's wish on, and tells that start so.
fn answer(mut stream: TcpStream, token: &str, ending: &AtomicBool, ask: &mpsc::Sender<()>) {
    let asked = line_from(&stream, ASK_TIMEOUT).is_ok_and(|line| authenticates(&line, token));
    if asked && !ending.load(Ordering::SeqCst) && ask.send(()).is_ok() {
        // A start that has gone by now has still been heard.
        let _ = writeln!(stream, "{OPENED}");
    }
}
