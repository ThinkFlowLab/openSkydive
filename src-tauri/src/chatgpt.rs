//! The ChatGPT sign-in: kept in the system keychain, renewed shortly before its token ends, and handed to the bridge as a
//! token that lasts an hour at most. The bridge's Python asks OpenAI (`openskydive_bridge.chatgpt_account`), one run a request.

use std::fs::{self, File};
use std::io::{self, BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, ChildStdout, Stdio};
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::backend::Invocation;
use crate::keys::{self, SystemVault};
use crate::said::Said;

/// Its id among the providers (`model_config.CHATGPT`).
pub const PROVIDER: &str = "chatgpt";
/// The variable that has a token for the setup check's one request (`doctor.py`). A task's bridge never gets it.
pub const TOKEN_VARIABLE: &str = "OPENSKYDIVE_CHATGPT_TOKEN";
/// The entries' names. `keys::store_key` knows none of them, so no page can write one.
const ACCOUNT: &str = "OPENSKYDIVE_CHATGPT_ACCOUNT";
const REFRESH: &str = "OPENSKYDIVE_CHATGPT_REFRESH";
const ACCESS: &str = "OPENSKYDIVE_CHATGPT_ACCESS";
/// How much of the access token one entry gets: Windows takes 1280 characters.
const PART: usize = 1000;
/// OpenAI allows a renewal only near a token's end (`earliest_refresh_at`): about its last 6 minutes on 2026-12-26.
const RENEW_BEFORE_S: u64 = 300;
/// The bridge asks again from here (`plan_access.py`), so a token with less left is of no use to it.
const OF_USE_S: u64 = 120;
const SIGN_IN_PAGE: &str = "https://auth.openai.com/api/accounts/authorize?";
/// A helper that renews ends by itself before. Ended in the middle, it can lose the sign-in: OpenAI may have replaced the token
/// already. One that signs out may take longer, and then nobody hears whether OpenAI confirmed it.
const WAIT: Duration = Duration::from_secs(120);
/// A person has 10 minutes in the browser (`SIGN_IN_S`), and three requests follow.
const SIGN_IN_WAIT: Duration = Duration::from_secs(1000);

/// Where the sign-in is kept. Not a `KeyVault`, for which a keychain that cannot be read has no keys.
pub trait Entries: Send + Sync {
    /// None only when there is no such entry.
    fn read(&self, name: &str) -> Result<Option<String>, Said>;
    fn write(&self, name: &str, text: &str) -> Result<(), Said>;
    /// One that is not there is fine.
    fn delete(&self, name: &str) -> Result<(), Said>;
}

impl Entries for SystemVault {
    fn read(&self, name: &str) -> Result<Option<String>, Said> {
        match keyring::Entry::new(keys::SERVICE, name).and_then(|entry| entry.get_password()) {
            Ok(text) => Ok(Some(text)),
            Err(keyring::Error::NoEntry) => Ok(None),
            Err(error) => Err(unusable(error)),
        }
    }

    fn write(&self, name: &str, text: &str) -> Result<(), Said> {
        keyring::Entry::new(keys::SERVICE, name).and_then(|entry| entry.set_password(text)).map_err(unusable)
    }

    fn delete(&self, name: &str) -> Result<(), Said> {
        match keyring::Entry::new(keys::SERVICE, name).and_then(|entry| entry.delete_credential()) {
            Ok(()) | Err(keyring::Error::NoEntry) => {}
            Err(error) => return Err(unusable(error)),
        }
        // On a Mac a deletion that failed is reported as done.
        self.read(name)?.map_or(Ok(()), |_| Err(said!("core.chatgpt.keychain", error = "the entry is still there")))
    }
}

fn unusable(error: keyring::Error) -> Said {
    said!("core.chatgpt.keychain", error = error.to_string())
}

/// What is kept beside the two tokens, as JSON.
#[derive(Default, Serialize, Deserialize)]
#[serde(default)]
struct Record {
    /// This computer to OpenAI: random, and the same for every sign-in here.
    host_id: String,
    /// openSkydive to OpenAI, for this person: used again after a sign-out, as OpenAI asks.
    client_id: Option<String>,
    email: Option<String>,
    subject: Option<String>,
    plan: Option<bool>,
    /// 0 while they are written: they may be of two tokens.
    expires_at: u64,
    not_before: u64,
}

#[derive(PartialEq)]
enum Stage {
    Good,
    /// To be renewed, and still of use when that fails.
    Ending,
    Over,
}

impl Record {
    /// Counted back from the token's end, which this computer's clock gave, so a clock that is ahead renews no earlier. One that
    /// is behind makes the time to renew shorter; a token that ends in a call comes back as refused.
    fn stage(&self, now: u64) -> Stage {
        match self.expires_at.saturating_sub(now) {
            left if left > RENEW_BEFORE_S.min(self.expires_at.saturating_sub(self.not_before)) => Stage::Good,
            left if left >= OF_USE_S => Stage::Ending,
            _ => Stage::Over,
        }
    }
}

#[derive(Deserialize)]
struct Account {
    client_id: String,
    email: Option<String>,
    subject: String,
}

#[derive(Deserialize)]
struct Tokens {
    access_token: String,
    refresh_token: String,
    expires_at: u64,
    not_before: u64,
    /// None when OpenAI does not say.
    plan: Option<bool>,
}

/// Not `Debug`: a token is in no log.
pub struct Access {
    pub token: String,
    pub expires_at: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum State {
    SignedOut,
    /// `plan`: whether openSkydive may use the plan, or none when OpenAI has not said.
    SignedIn { plan: Option<bool> },
}

/// Who asks OpenAI.
pub trait Asks: Send + Sync {
    /// The helper's answer. `heard` gets the lines before it, each with an address to open.
    fn ask(&self, request: &Value, heard: &mut dyn FnMut(&Value)) -> Option<Value>;
    /// Ends a sign-in that waits for the browser.
    fn cancel(&self);
}

pub struct Plan {
    entries: Arc<dyn Entries>,
    helper: Arc<dyn Asks>,
    /// Locked while the entries change, by the app and by `--doctor`: two renewals at once would end the sign-in.
    lock: PathBuf,
    now: Box<dyn Fn() -> u64 + Send + Sync>,
}

struct Failed {
    why: Said,
    /// Only a new sign-in helps.
    ended: bool,
}

impl From<Said> for Failed {
    fn from(why: Said) -> Self {
        Failed { why, ended: false }
    }
}

/// Whether the person is signed in, from the keychain alone.
pub fn state(entries: &dyn Entries) -> Result<State, Said> {
    Ok(match entries.read(REFRESH)? {
        Some(_) => State::SignedIn { plan: record(entries)?.plan },
        None => State::SignedOut,
    })
}

fn record(entries: &dyn Entries) -> Result<Record, Said> {
    parsed(entries)?.ok_or_else(|| said!("core.chatgpt.keychain", error = "the account's entry makes no sense"))
}

/// None for text that is no record. What is wrong with it is not said: that could name the person.
fn parsed(entries: &dyn Entries) -> Result<Option<Record>, Said> {
    Ok(entries.read(ACCOUNT)?.map_or(Some(Record::default()), |text| serde_json::from_str(&text).ok()))
}

impl Plan {
    pub fn new(entries: Arc<dyn Entries>, helper: Arc<dyn Asks>, lock: PathBuf, now: impl Fn() -> u64 + Send + Sync + 'static) -> Self {
        Self { entries, helper, lock, now: Box::new(now) }
    }

    /// Signs the person in through the browser, which `open` opens. Asks about plan use again when it was not granted before.
    pub fn sign_in(&self, open: &dyn Fn(&str) -> io::Result<()>) -> Result<(), Said> {
        let answer = self.through_the_browser(&self.sign_in_request()?, open)?;
        let (account, tokens): (Account, Tokens) = (part(&answer, "account")?, part(&answer, "tokens")?);
        let (client_id, refresh) = (account.client_id.clone(), tokens.refresh_token.clone());
        self.kept_sign_in(account, tokens).inspect_err(|_| {
            self.end(&client_id, &refresh); // nobody keeps this sign-in
        })
    }

    fn sign_in_request(&self) -> Result<Value, Said> {
        let _turn = self.turn()?;
        let mut record = record(&*self.entries)?;
        if record.host_id.is_empty() {
            // Kept before the first sign-in: OpenAI wants the same one also after a try that came to nothing.
            record.host_id = new_host_id();
            self.write(&record)?;
        }
        let signed_in = self.entries.read(REFRESH)?.is_some();
        let consent = signed_in && record.plan != Some(true);
        if !signed_in {
            (record.email, record.subject) = (None, None); // left from one whose end was interrupted: any account may sign in
        }
        Ok(json!({ "do": "sign_in", "host_id": record.host_id, "client_id": record.client_id, "email": record.email,
                   "subject": record.subject, "consent": consent }))
    }

    fn through_the_browser(&self, request: &Value, open: &dyn Fn(&str) -> io::Result<()>) -> Result<Value, Said> {
        let mut unopened = false;
        let answer = self.asked(request, &mut |line| {
            let page = line["open"].as_str().filter(|url| url.starts_with(SIGN_IN_PAGE));
            // The address is in no message: it can have the person's email.
            if page.is_some_and(|url| open(url).is_err()) {
                unopened = true;
                self.helper.cancel();
            }
        });
        if unopened {
            return Err(said!("core.chatgpt.notOpened"));
        }
        answer.map_err(|failed| failed.why)
    }

    fn kept_sign_in(&self, account: Account, tokens: Tokens) -> Result<(), Said> {
        let _turn = self.turn()?;
        let mut record = record(&*self.entries)?;
        self.entries.write(REFRESH, &tokens.refresh_token)?; // if this fails, an earlier sign-in is as it was
        record.plan = None;
        (record.client_id, record.email, record.subject) = (Some(account.client_id), account.email, Some(account.subject));
        self.keep_access(&mut record, &tokens).or_else(|why| self.forget(&mut record).and(Err(why)))
    }

    pub fn cancel(&self) {
        self.helper.cancel();
    }

    /// A token for one model call. `refused` is the end of the one that OpenAI refused, or 0: another call may have had it
    /// renewed already.
    pub fn access(&self, refused: u64) -> Result<Access, Said> {
        let _turn = self.turn()?;
        let (mut record, refresh) = self.usable()?;
        match (self.kept_access(&record, refused)?, record.stage((self.now)())) {
            (Some(access), Stage::Good) => Ok(access),
            (kept, stage) => self.renewed(&mut record, &refresh).or_else(|failed| match kept {
                Some(access) if stage == Stage::Ending && !failed.ended => Ok(access),
                _ => Err(failed.why),
            }),
        }
    }

    /// A token for somebody whom OpenAI has refused none.
    pub fn token(&self) -> Result<Access, Said> {
        self.access(u64::MIN)
    }

    /// Whether there is a sign-in that may use the plan, or why not. OpenAI is not asked.
    pub fn check(&self) -> Result<(), Said> {
        self.usable().map(drop)
    }

    /// The sign-in, when it is there and may use the plan.
    fn usable(&self) -> Result<(Record, String), Said> {
        let refresh = self.entries.read(REFRESH)?.ok_or_else(|| said!("core.chatgpt.signedOut"))?;
        let record = record(&*self.entries)?;
        if record.plan == Some(true) { Ok((record, refresh)) } else { Err(said!("core.chatgpt.planOff")) }
    }

    /// Whether OpenAI confirmed that the sign-in is over. Here it is over in any case, or the error says what is left.
    pub fn sign_out(&self) -> Result<bool, Said> {
        self.helper.cancel(); // one that is open in the browser would sign the person in again
        let turn = self.turn()?;
        let refresh = self.entries.read(REFRESH)?;
        let mut record = parsed(&*self.entries)?.unwrap_or_default(); // one that makes no sense goes too
        let client_id = record.client_id.clone();
        let forgotten = self.forget(&mut record);
        drop(turn);
        let confirmed = refresh.is_none_or(|refresh| client_id.is_some_and(|client_id| self.end(&client_id, &refresh)));
        forgotten.map(|()| confirmed)
    }

    /// Answers the bridge's question for a token, on a thread: a renewal asks OpenAI. False for any other line.
    pub fn hand_over(self: &Arc<Self>, line: &str, tell: impl FnOnce(&str) + Send + 'static) -> bool {
        let asked: Value = serde_json::from_str(line).unwrap_or_default();
        if asked["type"] != "model_access_wanted" {
            return false;
        }
        let plan = self.clone();
        std::thread::spawn(move || tell(&answer_line(&asked["id"], plan.access(asked["refused"].as_u64().unwrap_or_default()))));
        true
    }

    fn end(&self, client_id: &str, refresh: &str) -> bool {
        let request = json!({ "do": "sign_out", "client_id": client_id, "refresh_token": refresh });
        self.asked(&request, &mut |_| ()).is_ok_and(|answer| answer["revoked"] == true)
    }

    fn renewed(&self, record: &mut Record, refresh: &str) -> Result<Access, Failed> {
        let request = json!({ "do": "renew", "client_id": record.client_id, "refresh_token": refresh });
        let answer = self.asked(&request, &mut |_| ()).map_err(|failed| match failed.ended.then(|| self.forget(record)) {
            Some(Err(why)) => Failed { why, ended: true },
            _ => failed,
        })?;
        let tokens: Tokens = part(&answer, "tokens")?;
        // First of all: OpenAI has replaced the token before it, and without this one the sign-in is lost.
        let keep = || self.entries.write(REFRESH, &tokens.refresh_token);
        keep().or_else(|_| keep()).inspect_err(|why| {
            eprintln!("openSkydive: the renewed ChatGPT sign-in could not be kept, and may have to be made again: {why}");
        })?;
        if let Err(why) = self.keep_access(record, &tokens) {
            eprintln!("openSkydive: a renewed ChatGPT token could not be kept, and is renewed again for the next call: {why}");
        }
        Ok(Access { token: tokens.access_token, expires_at: tokens.expires_at })
    }

    fn asked(&self, request: &Value, heard: &mut dyn FnMut(&Value)) -> Result<Value, Failed> {
        let answer = self.helper.ask(request, heard).ok_or_else(|| said!("core.chatgpt.noAnswer"))?;
        match Said::field(&answer, "problem") {
            Some(why) => Err(Failed { why, ended: answer["sign_in_again"] == true }),
            None => Ok(answer),
        }
    }

    /// A write that fails leaves a record that says so, and never parts of two tokens as one. The parts have no gap at any time.
    fn keep_access(&self, record: &mut Record, tokens: &Tokens) -> Result<(), Said> {
        let parts: Vec<&[u8]> = tokens.access_token.as_bytes().chunks(PART).collect();
        record.expires_at = 0;
        record.plan = tokens.plan.or(record.plan);
        self.write(record)?;
        for (number, part) in parts.iter().enumerate() {
            self.entries.write(&part_name(number), &String::from_utf8_lossy(part))?;
        }
        self.drop_parts(parts.len())?;
        (record.expires_at, record.not_before) = (tokens.expires_at, tokens.not_before);
        self.write(record)
    }

    fn kept_access(&self, record: &Record, refused: u64) -> Result<Option<Access>, Said> {
        if refused == record.expires_at {
            return Ok(None);
        }
        let token = self.parts()?.concat();
        Ok((!token.is_empty()).then_some(Access { token, expires_at: record.expires_at }))
    }

    fn parts(&self) -> Result<Vec<String>, Said> {
        (0..).map_while(|number| self.entries.read(&part_name(number)).transpose()).collect()
    }

    /// The parts from this one on, the last first.
    fn drop_parts(&self, from: usize) -> Result<(), Said> {
        (from..self.parts()?.len()).rev().try_for_each(|number| self.entries.delete(&part_name(number)))
    }

    /// Everything but what the next sign-in uses again.
    fn forget(&self, record: &mut Record) -> Result<(), Said> {
        self.entries.delete(REFRESH)?;
        self.drop_parts(0)?;
        *record = Record { host_id: std::mem::take(&mut record.host_id), client_id: record.client_id.take(), ..Record::default() };
        self.write(record)
    }

    fn write(&self, record: &Record) -> Result<(), Said> {
        self.entries.write(ACCOUNT, &json!(record).to_string())
    }

    fn turn(&self) -> Result<File, Said> {
        let locked = || {
            fs::create_dir_all(self.lock.parent().unwrap_or(&self.lock))?;
            let file = crate::one_copy::open(&self.lock)?;
            file.lock()?;
            Ok(file)
        };
        locked().map_err(|error: io::Error| error.to_string().into())
    }
}

fn part_name(number: usize) -> String {
    format!("{ACCESS}_{number}")
}

fn part<T: serde::de::DeserializeOwned>(answer: &Value, name: &str) -> Result<T, Said> {
    T::deserialize(&answer[name]).map_err(|_| said!("core.chatgpt.noAnswer"))
}

/// A random UUID (version 4), as OpenAI takes it.
fn new_host_id() -> String {
    let mut bytes = [0u8; 16];
    getrandom::fill(&mut bytes).expect("the system has no source of randomness");
    bytes[6] = bytes[6] & 0x0f | 0x40;
    bytes[8] = bytes[8] & 0x3f | 0x80;
    let hex: String = bytes.iter().map(|byte| format!("{byte:02x}")).collect();
    format!("urn:uuid:{}-{}-{}-{}-{}", &hex[..8], &hex[8..12], &hex[12..16], &hex[16..20], &hex[20..])
}

/// The time in Unix seconds.
pub fn clock() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs()
}

/// The answer to the bridge's question. It goes to the bridge alone: no page, history or other agent gets it.
fn answer_line(id: &Value, answer: Result<Access, Said>) -> String {
    let mut line = json!({ "dir": "command", "type": "model_access", "id": id, "token": "", "expires_at": 0, "problem": "" });
    match answer {
        Ok(Access { token, expires_at }) => (line["token"], line["expires_at"]) = (token.into(), expires_at.into()),
        Err(why) => why.put(&mut line, "problem"),
    }
    line.to_string()
}

/// Runs the bridge's Python for each request. Tokens go through its input and output alone.
pub struct Helper {
    invocation: Box<dyn Fn() -> Invocation + Send + Sync>,
    /// The one that waits for the browser.
    signing_in: Mutex<Option<Running>>,
}

type Running = Arc<Mutex<Child>>;

impl Helper {
    pub fn new(invocation: impl Fn() -> Invocation + Send + Sync + 'static) -> Self {
        Self { invocation: Box::new(invocation), signing_in: Mutex::default() }
    }

    fn started(&self) -> io::Result<Child> {
        let mut command = (self.invocation)().command();
        crate::update::hide_console(&mut command);
        command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn()
    }
}

impl Asks for Helper {
    fn ask(&self, request: &Value, heard: &mut dyn FnMut(&Value)) -> Option<Value> {
        let mut child = self.started().ok()?;
        let (input, output) = (child.stdin.take()?, child.stdout.take()?);
        let child = Arc::new(Mutex::new(child));
        let signs_in = request["do"] == "sign_in";
        if signs_in {
            let before = self.signing_in.lock().unwrap().replace(child.clone());
            before.iter().for_each(end); // one page at a time
        }
        let answer = answer_of(request, input, output, if signs_in { SIGN_IN_WAIT } else { WAIT }, heard);
        end(&child);
        self.signing_in.lock().unwrap().take_if(|current| Arc::ptr_eq(current, &child));
        answer
    }

    fn cancel(&self) {
        self.signing_in.lock().unwrap().iter().for_each(end);
    }
}

/// The first line that is no address to open.
fn answer_of(request: &Value, mut input: ChildStdin, output: ChildStdout, wait: Duration, heard: &mut dyn FnMut(&Value)) -> Option<Value> {
    writeln!(input, "{request}").ok()?;
    let (tell, told) = mpsc::channel();
    std::thread::spawn(move || {
        let lines = BufReader::new(output).lines().map_while(Result::ok);
        lines.filter_map(|line| serde_json::from_str(&line).ok()).all(|line: Value| tell.send(line).is_ok())
    });
    let until = Instant::now() + wait;
    loop {
        let line = told.recv_timeout(until.saturating_duration_since(Instant::now())).ok()?;
        if line.get("open").is_none() {
            return Some(line);
        }
        heard(&line);
    }
}

fn end(child: &Running) {
    let mut child = child.lock().unwrap();
    let _ = child.kill();
    let _ = child.wait();
}
