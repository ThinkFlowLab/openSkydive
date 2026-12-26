//! The ChatGPT sign-in: kept in the system keychain, renewed shortly before its token ends, and handed to the bridge as a
//! token that lasts an hour at most. The bridge's Python asks OpenAI (`openskydive_bridge.chatgpt_account`), one run a request.

use std::fs::{self, File};
use std::io::{self, BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, ChildStdout, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::backend::Invocation;
use crate::keys::{self, KeyVault};
use crate::said::Said;

/// Its id among the providers (`model_config.CHATGPT`).
pub const PROVIDER: &str = "chatgpt";
/// The variable that has a token for the setup check's one request (`doctor.py`). A task's bridge never gets it.
pub const TOKEN_VARIABLE: &str = "OPENSKYDIVE_CHATGPT_TOKEN";
/// The entry with the sign-in. `keys::store_key` does not know it, so no page can write it.
pub const ENTRY: &str = "OPENSKYDIVE_CHATGPT";
/// Windows takes 1280 characters in an entry. There the access token has entries of its own, each with this much of it.
const PART: usize = 1000;
/// OpenAI allows a renewal only near a token's end (`earliest_refresh_at`): about its last 6 minutes on 2026-12-26.
const RENEW_BEFORE_S: u64 = 300;
/// The bridge asks again from here (`plan_access.py`), so a token with less left is of no use to it.
const OF_USE_S: u64 = 120;
pub const USAGE_PAGE: &str = "https://chatgpt.com/settings/usage";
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
    /// Whether one entry is too short for a whole sign-in.
    fn splits(&self) -> bool;
    /// The person wants it now: a read that they refused may ask them once more.
    fn ask_again(&self, name: &str);
    /// Another program changed the sign-in: it is read anew.
    fn forget(&self);
}

/// The system's own, with nothing remembered.
pub struct Keychain;

impl Entries for Keychain {
    fn splits(&self) -> bool {
        cfg!(windows)
    }
    fn ask_again(&self, _: &str) {}
    fn forget(&self) {}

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
        self.read(name)?.map_or(Ok(()), |_| Err(said!("core.chatgpt.notDeleted")))
    }
}

/// macOS asked the person: they chose Deny (errSecUserCanceled), or gave no right password (errSecAuthFailed).
const REFUSED_BY_PERSON: [&str; 2] = ["-128", "-25293"];

/// The system words its errors in a language of its own, so a person gets our sentence and the log the number.
fn unusable(error: keyring::Error) -> Said {
    let number = number_of(&error);
    eprintln!("openSkydive: the system keychain refused an entry (error {number})");
    if REFUSED_BY_PERSON.contains(&number.as_str()) { said!("core.chatgpt.keychainRefused") } else { said!("core.chatgpt.keychain") }
}

/// The system's number for an error, as `Error { code: -25308, … }` on a Mac and `Error(5)` on Windows.
fn number_of(error: &keyring::Error) -> String {
    let (keyring::Error::PlatformFailure(why) | keyring::Error::NoStorageAccess(why)) = error else { return "unknown".into() };
    let text = format!("{why:?}");
    let number = text.split(|c: char| !c.is_ascii_digit() && c != '-').find(|part| part.parse::<i64>().is_ok());
    number.unwrap_or("unknown").into()
}

/// The sign-in, as JSON. Not `Debug`: a token is in no log.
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
    /// Somebody is signed in while it is there.
    refresh: Option<String>,
    /// None where it has entries of its own (`Entries::splits`).
    access: Option<String>,
    /// 0 while those are written: they may be of two tokens.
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

/// What a window shows of the sign-in.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Status {
    pub signed_in: bool,
    /// Whether openSkydive may use the plan, or none when OpenAI has not said.
    pub plan: Option<bool>,
    pub email: Option<String>,
    /// Whether somebody has signed in here before.
    pub known: bool,
    /// Whether a sign-in waits for the person in the browser.
    pub waiting: bool,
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
    /// How often a sign-in was cancelled. One that began before the last time keeps nothing.
    cancelled: AtomicU64,
    /// What the file beside the lock said when the entries were last read: each change by any program puts another word in it.
    seen: Mutex<String>,
    /// The sign-ins under way, each as what `cancelled` was when it began. A cancelled one takes a moment to end.
    signing_in: Mutex<Vec<u64>>,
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

/// Whether a task can run on the plan, as far as the keychain says.
pub fn is_ready(vault: &dyn KeyVault) -> bool {
    let kept = vault.get(ENTRY).and_then(|text| serde_json::from_str::<Record>(&text).ok());
    kept.is_some_and(|record| record.plan == Some(true) && record.refresh.is_some())
}

/// An empty one for text that is no record: a new sign-in or a sign-out writes it again.
fn readable(entries: &dyn Entries) -> Result<Record, Said> {
    Ok(parsed(entries)?.unwrap_or_default())
}

/// None for text that is no record. What is wrong with it is not said: that could name the person.
fn parsed(entries: &dyn Entries) -> Result<Option<Record>, Said> {
    Ok(entries.read(ENTRY)?.map_or(Some(Record::default()), |text| serde_json::from_str(&text).ok()))
}

impl Plan {
    pub fn new(entries: Arc<dyn Entries>, helper: Arc<dyn Asks>, lock: PathBuf, now: impl Fn() -> u64 + Send + Sync + 'static) -> Self {
        let seen = Mutex::new(changed_last(&lock));
        Self { entries, helper, lock, now: Box::new(now), cancelled: AtomicU64::default(), seen, signing_in: Mutex::default() }
    }

    /// From the keychain; OpenAI is not asked. `again`: the person wants it read although they refused it before.
    pub fn status(&self, again: bool) -> Result<Status, Said> {
        if again {
            self.entries.ask_again(ENTRY);
        }
        let kept = parsed(&*self.entries)?;
        let waiting = self.signing_in.lock().unwrap().iter().any(|begun| !self.is_over(*begun));
        let signed_in = kept.as_ref().is_none_or(|kept| kept.refresh.is_some()); // a damaged one can be signed out
        let known = kept.unwrap_or_default();
        Ok(Status { signed_in, waiting, known: known.client_id.is_some(), plan: known.plan, email: known.email })
    }

    /// Signs the person in through the browser, which `open` opens. Asks about plan use again when it was not granted before.
    /// `another`: with an account of their choice. False when it was cancelled.
    pub fn sign_in(&self, another: bool, open: &dyn Fn(&str) -> io::Result<()>) -> Result<bool, Said> {
        let begun = self.cancelled.load(Ordering::SeqCst);
        self.signing_in.lock().unwrap().push(begun);
        let kept = self.signed_in(another, begun, open);
        let mut under_way = self.signing_in.lock().unwrap();
        if let Some(mine) = under_way.iter().position(|each| *each == begun) {
            under_way.remove(mine);
        }
        kept
    }

    fn signed_in(&self, another: bool, begun: u64, open: &dyn Fn(&str) -> io::Result<()>) -> Result<bool, Said> {
        let answer = match self.through_the_browser(&self.sign_in_request(another)?, begun, open) {
            Err(_) if self.is_over(begun) => return Ok(false),
            answer => answer?,
        };
        let (account, tokens): (Account, Tokens) = (part(&answer, "account")?, part(&answer, "tokens")?);
        let (client_id, refresh) = (account.client_id.clone(), tokens.refresh_token.clone());
        let kept = self.kept_sign_in(account, tokens, begun);
        if !matches!(kept, Ok(true)) {
            self.end(&client_id, &refresh); // nobody keeps this sign-in
        }
        kept
    }

    fn is_over(&self, begun: u64) -> bool {
        self.cancelled.load(Ordering::SeqCst) != begun
    }

    fn sign_in_request(&self, another: bool) -> Result<Value, Said> {
        self.entries.ask_again(ENTRY);
        let _turn = self.turn()?;
        let mut record = readable(&*self.entries)?;
        if record.host_id.is_empty() {
            // Kept before the first sign-in: OpenAI wants the same one also after a try that came to nothing.
            record.host_id = new_host_id();
            self.write(&record)?;
        }
        let consent = record.refresh.is_some() && record.plan != Some(true);
        if another {
            record = Record { host_id: record.host_id, ..Record::default() };
        }
        Ok(json!({ "do": "sign_in", "host_id": record.host_id, "client_id": record.client_id, "email": record.email,
                   "subject": record.subject, "consent": consent }))
    }

    fn through_the_browser(&self, request: &Value, begun: u64, open: &dyn Fn(&str) -> io::Result<()>) -> Result<Value, Said> {
        let mut unopened = false;
        let answer = self.asked(request, &mut |line| {
            let page = line["open"].as_str().filter(|url| url.starts_with(SIGN_IN_PAGE));
            // The address is in no message: it can have the person's email.
            if self.is_over(begun) {
                self.helper.cancel(); // cancelled before the helper had started
            } else if page.is_some_and(|url| open(url).is_err()) {
                unopened = true;
                self.helper.cancel();
            }
        });
        if unopened {
            return Err(said!("core.chatgpt.notOpened"));
        }
        answer.map_err(|failed| failed.why)
    }

    fn kept_sign_in(&self, account: Account, tokens: Tokens, begun: u64) -> Result<bool, Said> {
        let _turn = self.turn()?;
        if self.is_over(begun) {
            return Ok(false); // the person signed out, or cancelled, while the answer was on its way
        }
        let mut record = readable(&*self.entries)?;
        record.plan = None;
        (record.client_id, record.email, record.subject) = (Some(account.client_id), account.email, Some(account.subject));
        let Err(why) = self.keep(&mut record, &tokens) else { return Ok(true) };
        if self.has(&tokens)? {
            self.forget(&mut record)?; // kept in part; otherwise an earlier sign-in is as it was
        }
        Err(why)
    }

    /// Ends a sign-in that has not finished.
    pub fn cancel(&self) {
        self.cancelled.fetch_add(1, Ordering::SeqCst);
        self.helper.cancel();
    }

    /// A token for one model call. `refused` is the end of the one that OpenAI refused, or 0: another call may have had it
    /// renewed already.
    pub fn access(&self, refused: u64) -> Result<Access, Said> {
        self.entries.ask_again(ENTRY);
        let _turn = self.turn()?;
        let mut record = self.usable()?;
        match (self.kept_access(&record, refused)?, record.stage((self.now)())) {
            (Some(access), Stage::Good) => Ok(access),
            (kept, stage) => self.renewed(&mut record).or_else(|failed| match kept {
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
    fn usable(&self) -> Result<Record, Said> {
        let record = parsed(&*self.entries)?.ok_or_else(|| said!("core.chatgpt.damaged"))?;
        match record.plan {
            _ if record.refresh.is_none() => Err(said!("core.chatgpt.signedOut")),
            Some(true) => Ok(record),
            _ => Err(said!("core.chatgpt.planOff")),
        }
    }

    /// Whether OpenAI confirmed that the sign-in is over. Here it is over in any case, or the error says what is left.
    /// `gone` runs once the sign-in is deleted here: OpenAI's answer can take minutes.
    pub fn sign_out(&self, gone: &dyn Fn()) -> Result<bool, Said> {
        self.cancel(); // one that is open in the browser would sign the person in again
        self.entries.ask_again(ENTRY);
        let turn = self.turn()?;
        let kept = parsed(&*self.entries)?;
        let damaged = kept.is_none();
        let mut record = kept.unwrap_or_default();
        let (client_id, refresh) = (record.client_id.clone().unwrap_or_default(), record.refresh.clone());
        let forgotten = self.forget(&mut record);
        drop(turn);
        gone();
        let confirmed = !damaged && refresh.is_none_or(|refresh| self.end(&client_id, &refresh));
        forgotten.map(|()| confirmed)
    }

    /// The models that the plan offers, as the helper gives them.
    pub fn models(&self) -> Result<Value, Said> {
        let request = json!({ "do": "models", "access_token": self.token()?.token });
        self.asked(&request, &mut |_| ()).map(|answer| answer["models"].clone()).map_err(|failed| failed.why)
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

    fn renewed(&self, record: &mut Record) -> Result<Access, Failed> {
        let request = json!({ "do": "renew", "client_id": record.client_id, "refresh_token": record.refresh });
        let answer = self.asked(&request, &mut |_| ()).map_err(|failed| match failed.ended.then(|| self.forget(record)) {
            Some(Err(why)) => Failed { why, ended: true },
            _ => failed,
        })?;
        let tokens: Tokens = part(&answer, "tokens")?;
        // Tried twice: OpenAI has replaced the token before it, and without this one the sign-in is lost.
        if let Err(why) = self.keep(record, &tokens).or_else(|_| self.keep(record, &tokens)) {
            if !self.has(&tokens)? {
                eprintln!("openSkydive: the renewed ChatGPT sign-in could not be kept, and may have to be made again: {why}");
                return Err(why.into());
            }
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

    /// In one change where an entry can take it. Otherwise the first change has the token that renews, and the last one says that
    /// the parts are whole.
    fn keep(&self, record: &mut Record, tokens: &Tokens) -> Result<(), Said> {
        let split = self.entries.splits();
        record.plan = tokens.plan.or(record.plan);
        record.refresh = Some(tokens.refresh_token.clone());
        record.access = (!split).then(|| tokens.access_token.clone());
        (record.expires_at, record.not_before) = (if split { 0 } else { tokens.expires_at }, tokens.not_before);
        self.write(record)?;
        if split { self.keep_parts(record, tokens) } else { Ok(()) }
    }

    /// Whether the sign-in that is kept is this one.
    fn has(&self, tokens: &Tokens) -> Result<bool, Said> {
        Ok(readable(&*self.entries)?.refresh.as_ref() == Some(&tokens.refresh_token))
    }

    /// The parts have no gap at any time.
    fn keep_parts(&self, record: &mut Record, tokens: &Tokens) -> Result<(), Said> {
        let parts: Vec<&[u8]> = tokens.access_token.as_bytes().chunks(PART).collect();
        for (number, part) in parts.iter().enumerate() {
            self.entries.write(&part_name(number), &String::from_utf8_lossy(part))?;
        }
        self.drop_parts(parts.len())?;
        record.expires_at = tokens.expires_at;
        self.write(record)
    }

    fn kept_access(&self, record: &Record, refused: u64) -> Result<Option<Access>, Said> {
        if refused == record.expires_at {
            return Ok(None);
        }
        let token = record.access.clone().map_or_else(|| self.parts().map(|parts| parts.concat()), Ok)?;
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
        *record = Record { host_id: std::mem::take(&mut record.host_id), client_id: record.client_id.take(), ..Record::default() };
        self.write(record)?;
        if self.entries.splits() { self.drop_parts(0) } else { Ok(()) }
    }

    /// The word in the file changes first: a program that ends in between makes the others read once more, and no less.
    fn write(&self, record: &Record) -> Result<(), Said> {
        let word = new_host_id();
        if let Err(error) = fs::write(word_file(&self.lock), &word) {
            eprintln!("openSkydive: other copies are not told of the changed ChatGPT sign-in (error {:?})", error.raw_os_error());
        }
        *self.seen.lock().unwrap() = word;
        self.entries.write(ENTRY, &json!(record).to_string())
    }

    /// Waits until no renewal is under way, for this long at most: one that is cut off loses the sign-in.
    pub fn settle(&self, patience: Duration) {
        let until = Instant::now() + patience;
        let busy = || crate::one_copy::open(&self.lock).is_ok_and(|file| file.try_lock().is_err());
        while self.lock.exists() && busy() && Instant::now() < until {
            std::thread::sleep(Duration::from_millis(50));
        }
    }

    fn turn(&self) -> Result<File, Said> {
        let file = self.locked()?;
        let (now, mut seen) = (changed_last(&self.lock), self.seen.lock().unwrap());
        if *seen != now {
            self.entries.forget();
            *seen = now;
        }
        drop(seen);
        Ok(file)
    }

    fn locked(&self) -> Result<File, Said> {
        let locked = || {
            fs::create_dir_all(self.lock.parent().unwrap_or(&self.lock))?;
            let file = crate::one_copy::open(&self.lock)?;
            file.lock()?;
            Ok(file)
        };
        locked().map_err(|error: io::Error| {
            eprintln!("openSkydive: chatgpt.lock could not be used (error {:?})", error.raw_os_error());
            said!("core.chatgpt.noLock")
        })
    }
}

fn part_name(number: usize) -> String {
    format!("{ENTRY}_{number}")
}

fn word_file(lock: &std::path::Path) -> PathBuf {
    lock.with_extension("changed")
}

/// Empty when nothing has changed yet.
fn changed_last(lock: &std::path::Path) -> String {
    fs::read_to_string(word_file(lock)).unwrap_or_default()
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

#[cfg(test)]
mod tests {
    use super::*;

    /// An error of the system, whose words are in the system's language.
    struct System(&'static str);

    impl std::fmt::Debug for System {
        fn fmt(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
            f.write_str(self.0)
        }
    }
    impl std::fmt::Display for System {
        fn fmt(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
            f.write_str("不允许用户进行交互操作。")
        }
    }
    impl std::error::Error for System {}

    #[test]
    fn a_keychain_that_refuses_is_told_in_our_words_and_logged_by_its_number() {
        let mac = r#"Error { code: -25308, message: "不允许用户进行交互操作。25 " }"#;
        let (denied, no_password) = ("Error { code: -128, message: \"x\" }", "Error { code: -25293, message: \"x\" }");
        let (keychain, refused) = ("core.chatgpt.keychain", "core.chatgpt.keychainRefused");
        for (debug, number, code) in [(mac, "-25308", keychain), ("Error(1312)", "1312", keychain), ("Locked", "unknown", keychain),
                                      (denied, "-128", refused), (no_password, "-25293", refused)] {
            for error in [keyring::Error::PlatformFailure(Box::new(System(debug))), keyring::Error::NoStorageAccess(Box::new(System(debug)))] {
                assert_eq!(number_of(&error), number);
                let told = unusable(error);
                assert_eq!(told.code(), Some(code));
                assert!(told.english().is_ascii() && !told.english().contains(number), "{told}");
            }
        }
    }
}
