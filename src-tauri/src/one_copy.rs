//! One copy of the app runs on a settings folder: a later start asks that copy to open its bar, and ends.
//! The running copy has a file lock, which the system releases when its process ends, however it ends.

use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Seek, Write};
use std::net::{Ipv4Addr, TcpListener, TcpStream};
use std::path::Path;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{mpsc, Arc};
use std::thread;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

use crate::dev_home;
use crate::remote::{authenticates, new_token};

/// Locked by the running copy until it ends.
const RUNNING: &str = "running.lock";
/// Says where the running copy listens. Locked only while a start looks for that copy.
const CONTACT: &str = "running.json";
const OPENED: &str = "opened";
/// The longest line read from the other side.
const MAX_LINE: usize = 4096;
/// How many connections are read at once. Any program on the computer can make some.
const MAX_SERVED: usize = 16;
const ASK_TIMEOUT: Duration = Duration::from_secs(1);
const ANSWER_TIMEOUT: Duration = Duration::from_secs(5);
const AFTER_A_FAILURE: Duration = Duration::from_millis(100);

/// What a start of the app finds in the settings folder.
pub enum Start {
    /// No other copy runs: this one goes on, and hears of each later start.
    First(Running, Asks),
    /// Another copy runs and opens its bar.
    Second,
}

/// The running copy's claim on the settings folder. The process ending releases it too.
pub struct Running {
    lock: File,
    door: Arc<Door>,
}

/// The later starts, which want the bar.
pub struct Asks {
    pub waiting: mpsc::Receiver<Ask>,
    door: Arc<Door>,
}

/// One later start. It ends only once it hears that its wish was taken up.
pub struct Ask(mpsc::Sender<()>);

/// Where later starts ask.
struct Door {
    token: String,
    ask: mpsc::Sender<Ask>,
    /// The app has started and takes wishes up.
    takes: AtomicBool,
    ending: AtomicBool,
    served: AtomicUsize,
}

impl Ask {
    pub fn taken_up(self) {
        // A start that gave up waiting has gone on by itself.
        let _ = self.0.send(());
    }
}

impl Asks {
    /// Hands over each later start for as long as the app runs.
    pub fn each(self, take_up: impl Fn(Ask)) {
        self.door.takes.store(true, Ordering::SeqCst);
        self.waiting.iter().for_each(take_up);
    }
}

impl Running {
    /// The app is ending, perhaps to start again at once: the next start is the first one.
    pub fn end(&self) -> io::Result<()> {
        self.door.ending.store(true, Ordering::SeqCst);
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
        Err(_) if opened_by(&mut contact).unwrap_or(false) => Ok(Start::Second),
        Err(_) => listen(&mut contact, once_free(running, patience)?),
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

/// The other side's line, when all of it comes within `timeout`.
fn line_from(mut stream: &TcpStream, timeout: Duration) -> io::Result<String> {
    let until = Instant::now() + timeout;
    let (mut line, mut byte) = (Vec::new(), [0]);
    while line.len() < MAX_LINE && !line.ends_with(b"\n") {
        // With no time left this is an error: a limit of zero is refused.
        stream.set_read_timeout(Some(until.saturating_duration_since(Instant::now())))?;
        if stream.read(&mut byte)? == 0 {
            break;
        }
        line.extend(byte);
    }
    Ok(String::from_utf8_lossy(&line).trim_end().to_string())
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
    let (ask, waiting) = mpsc::channel();
    let door = Arc::new(Door { token: here.token, ask, takes: false.into(), ending: false.into(), served: 0.into() });
    let (running, asks) = (Running { lock, door: door.clone() }, Asks { waiting, door: door.clone() });
    thread::spawn(move || door.answer_all(&listener));
    Ok(Start::First(running, asks))
}

impl Door {
    fn answer_all(self: Arc<Self>, listener: &TcpListener) {
        for stream in listener.incoming() {
            let door = self.clone();
            match stream {
                Ok(_) if self.served.load(Ordering::SeqCst) >= MAX_SERVED => {} // closed
                Ok(stream) => {
                    self.served.fetch_add(1, Ordering::SeqCst);
                    thread::spawn(move || {
                        door.answer(stream);
                        door.served.fetch_sub(1, Ordering::SeqCst);
                    });
                }
                // The next one may come through, as once the process has files to spare again.
                Err(_) => thread::sleep(AFTER_A_FAILURE),
            }
        }
    }

    fn answer(&self, mut stream: TcpStream) {
        let asked = line_from(&stream, ASK_TIMEOUT).is_ok_and(|line| authenticates(&line, &self.token));
        if asked && !self.ending.load(Ordering::SeqCst) && self.is_taken_up() {
            // A start that has gone by now has still been heard.
            let _ = writeln!(stream, "{OPENED}");
        }
    }

    /// Passes the wish on. An app that is still starting gets to it; later one that hangs does not.
    fn is_taken_up(&self) -> bool {
        let (taken, heard) = mpsc::channel();
        let passed_on = self.ask.send(Ask(taken)).is_ok();
        passed_on && (!self.takes.load(Ordering::SeqCst) || heard.recv_timeout(ANSWER_TIMEOUT).is_ok())
    }
}
