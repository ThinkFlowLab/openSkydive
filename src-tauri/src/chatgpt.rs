//! The ChatGPT sign-in: kept in the system keychain, renewed shortly before its token ends, and handed to the bridge as a
//! token that lasts an hour at most. The bridge's Python asks OpenAI (`openskydive_bridge.chatgpt_account`), one run a request.

use std::fs::{self, File};
use std::io::{self, BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, ChildStdout, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex, MutexGuard};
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
/// A model call may take this long. The bridge asks from `RENEW_BEFORE_S` on (`plan_access.py`) and takes what is left meanwhile.
const OF_USE_S: u64 = 120;
pub const USAGE_PAGE: &str = "https://chatgpt.com/settings/usage";
const SIGN_IN_PAGE: &str = "https://auth.openai.com/api/accounts/authorize?";
/// A helper that renews ends by itself before. Ended in the middle, it can lose the sign-in: OpenAI may have replaced the token
/// already. One that signs out may take longer, and then nobody hears whether OpenAI confirmed it.
const WAIT: Duration = Duration::from_secs(120);
/// How long the end of this program waits for another one that has the lock (`Plan::settle`).
pub const OTHERS_END_WITHIN: Duration = Duration::from_secs(5);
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
    /// The sign-in is read anew: another program may have changed it.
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

/// macOS asked the person: they chose Deny (errSecUserCanceled), or gave no right password (errSecAuthFailed). At a write
/// `keyring` then adds the entry, which is there already (errSecDuplicateItem).
const REFUSED_BY_PERSON: [&str; 3] = ["-128", "-25293", "-25299"];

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
#[derive(Clone, Default, Serialize, Deserialize)]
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

impl Record {
    /// What OpenAI does not say about the plan stays as it was.
    fn with(self, tokens: Tokens) -> Self {
        let Tokens { access_token, refresh_token, expires_at, not_before, plan } = tokens;
        Self { refresh: Some(refresh_token), access: Some(access_token), expires_at, not_before, plan: plan.or(self.plan), ..self }
    }

    /// Whether its token needs no renewal yet. Counted back from the token's end, which this computer's clock gave, so a clock that is
    /// ahead renews no earlier. One that is behind makes the time to renew shorter; a token that ends in a call comes back as refused.
    fn is_good(&self, now: u64) -> bool {
        self.expires_at.saturating_sub(now) > RENEW_BEFORE_S.min(self.expires_at.saturating_sub(self.not_before))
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
#[derive(Clone)]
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

/// A renewed sign-in that the keychain did not take. OpenAI has ended the one that is there, so this one counts.
#[derive(Clone)]
struct Unkept {
    next: Record,
    /// The token that OpenAI replaced.
    replaced: Option<String>,
}

/// The old token after a renewal that the keychain did not allow. It is given on without a look at the keychain.
struct LeftAlone {
    access: Access,
    /// The person refused: the call that this token no longer helps hears so, and they are not asked again in that task.
    refusal: Option<Said>,
}

pub struct Plan {
    entries: Arc<dyn Entries>,
    helper: Arc<dyn Asks>,
    /// Locked while the entries change, by the app and by `--doctor`: two renewals at once would end the sign-in.
    lock: PathBuf,
    now: Box<dyn Fn() -> u64 + Send + Sync>,
    /// How often a sign-in was cancelled. One that began before the last time keeps nothing.
    cancelled: AtomicU64,
    unkept: Mutex<Option<Unkept>>,
    left_alone: Mutex<Option<LeftAlone>>,
    /// Beside the lock: a random text that each sign-in and sign-out replaces, so that other copies read the keychain again.
    mark: PathBuf,
    /// The mark that what is in memory belongs to.
    seen: Mutex<String>,
    /// Another copy signed in or out, and `changed_elsewhere` has not told it yet.
    elsewhere: AtomicBool,
    /// Locked from OpenAI's being asked for a new token until that is saved.
    renewing: Mutex<()>,
    /// The program ends: nothing is renewed any more.
    ending: AtomicBool,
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

/// None for text that is no record. What is wrong with it is not said: that could name the person.
fn parsed(entries: &dyn Entries) -> Result<Option<Record>, Said> {
    Ok(entries.read(ENTRY)?.map_or(Some(Record::default()), |text| serde_json::from_str(&text).ok()))
}

impl Plan {
    pub fn new(entries: Arc<dyn Entries>, helper: Arc<dyn Asks>, lock: PathBuf, now: impl Fn() -> u64 + Send + Sync + 'static) -> Self {
        let mark = lock.with_file_name("chatgpt.mark");
        let seen = Mutex::new(mark_in(&mark).unwrap_or_default());
        let (unkept, left_alone, elsewhere, renewing, ending) = Default::default();
        let (now, cancelled, signing_in) = (Box::new(now), AtomicU64::default(), Mutex::default());
        Self { entries, helper, lock, now, cancelled, unkept, left_alone, mark, seen, elsewhere, renewing, ending, signing_in }
    }

    /// Once another copy of the app has signed in or out, nothing in memory counts.
    fn heed_others(&self) {
        let mut seen = self.seen.lock().unwrap(); // before the mark is read: this copy may be writing its own
        let Some(now) = mark_in(&self.mark).filter(|now| *now != *seen) else { return };
        *seen = now;
        self.entries.forget();
        *self.left_alone.lock().unwrap() = None;
        self.elsewhere.store(true, Ordering::SeqCst);
        drop(seen); // reading the keychain can wait for the person
        let _ = self.drop_replaced(); // unread, it stays: the next save looks again
    }

    /// What could not be saved counts no more once another program has changed the sign-in since, also where that is a sign-out.
    fn drop_replaced(&self) -> Result<(), Said> {
        let Some(unkept) = self.unkept.lock().unwrap().clone() else { return Ok(()) };
        let there = parsed(&*self.entries)?;
        if there.is_some_and(|there| there.refresh != unkept.replaced && there.refresh != unkept.next.refresh) {
            *self.unkept.lock().unwrap() = None;
        }
        Ok(())
    }

    /// Has the other copies read the keychain again. Called in a turn, after the keychain has changed.
    fn tell_others(&self) {
        let mut seen = self.seen.lock().unwrap();
        *seen = new_host_id();
        let next = self.mark.with_extension("mark.new"); // a rename: nobody reads half of it
        if let Err(error) = fs::write(&next, &*seen).and_then(|()| fs::rename(&next, &self.mark)) {
            eprintln!("openSkydive: other copies of the app do not hear of this ChatGPT sign-in or sign-out (error {:?})", error.raw_os_error());
        }
    }

    /// Whether another copy of the app signed in or out since the last call. The bridge can then have a token that no longer counts.
    pub fn changed_elsewhere(&self) -> bool {
        self.heed_others();
        self.elsewhere.swap(false, Ordering::SeqCst)
    }

    /// Call as a person starts a task: a question that they refused before may come once more. True as `changed_elsewhere`.
    pub fn task_begins(&self) -> bool {
        *self.left_alone.lock().unwrap() = None;
        self.changed_elsewhere()
    }

    /// None for text that is no record.
    fn known(&self) -> Result<Option<Record>, Said> {
        self.heed_others();
        let unkept = self.unkept.lock().unwrap().clone();
        unkept.map_or_else(|| parsed(&*self.entries), |unkept| Ok(Some(unkept.next)))
    }

    /// An empty one for text that is no record: a new sign-in or a sign-out writes it again.
    fn readable(&self) -> Result<Record, Said> {
        Ok(self.known()?.unwrap_or_default())
    }

    /// From the keychain; OpenAI is not asked. `again`: the person wants it read although they refused it before.
    pub fn status(&self, again: bool) -> Result<Status, Said> {
        if again {
            self.entries.ask_again(ENTRY);
            *self.left_alone.lock().unwrap() = None;
        }
        let kept = self.known()?;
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
        let mut record = self.readable()?;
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
        let host_id = self.readable()?.host_id;
        let person = Record { host_id, client_id: Some(account.client_id), email: account.email, subject: Some(account.subject), ..Record::default() };
        let next = person.with(tokens);
        let Err(why) = self.keep(&next) else {
            self.tell_others();
            return Ok(true);
        };
        if self.readable()?.refresh == next.refresh {
            self.forget(next)?; // kept in part; otherwise an earlier sign-in is as it was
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
        self.heed_others();
        if let Some(answer) = self.given_on(refused) {
            return answer;
        }
        self.entries.ask_again(ENTRY);
        let _turn = self.turn()?;
        if let Some(answer) = self.given_on(refused) {
            return answer; // another call has had the answer meanwhile
        }
        *self.left_alone.lock().unwrap() = None;
        let saved = self.keep_the_unkept();
        let record = self.usable()?;
        match self.kept_access(&record, refused)? {
            Some(access) if record.is_good((self.now)()) => Ok(access),
            kept => saved.map_err(Failed::from).and_then(|()| self.renewed(refused)).or_else(|failed| self.old_one(kept, failed)),
        }
    }

    /// The token of `left_alone` while it is of use, then once the person's refusal: that ends the task, and the next one asks.
    fn given_on(&self, refused: u64) -> Option<Result<Access, Said>> {
        let mut left = self.left_alone.lock().unwrap();
        let old = &left.as_ref()?.access;
        if old.expires_at != refused && self.helps(old) {
            return Some(Ok(old.clone()));
        }
        left.take()?.refusal.map(Err)
    }

    fn helps(&self, access: &Access) -> bool {
        access.expires_at.saturating_sub((self.now)()) >= OF_USE_S
    }

    /// In place of a renewal that failed. Judged only now: OpenAI may have been asked for two minutes.
    fn old_one(&self, kept: Option<Access>, failed: Failed) -> Result<Access, Said> {
        match kept.filter(|access| !failed.ended && self.helps(access)) {
            Some(access) => {
                let refusal = is_refusal(&failed.why).then(|| failed.why.clone());
                *self.left_alone.lock().unwrap() = is_of_the_keychain(&failed.why).then(|| LeftAlone { access: access.clone(), refusal });
                Ok(access)
            }
            None => Err(failed.why),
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
        let record = self.known()?.ok_or_else(|| said!("core.chatgpt.damaged"))?;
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
        let turn = self.turn()?;
        self.entries.forget();
        let kept = self.known()?;
        let damaged = kept.is_none();
        let record = kept.unwrap_or_default();
        let (client_id, refresh) = (record.client_id.clone().unwrap_or_default(), record.refresh.clone());
        let forgotten = self.forget(record);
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

    /// Only once the keychain has given the sign-in and taken it again: OpenAI ends the token that it replaces, and the new one has
    /// to be kept. On a Mac a person can allow the one and refuse the other.
    fn renewed(&self, refused: u64) -> Result<Access, Failed> {
        self.entries.forget();
        let record = self.usable()?;
        if let Some(access) = self.kept_access(&record, refused)?.filter(|_| record.is_good((self.now)())) {
            return Ok(access); // another program has renewed it
        }
        let _renewing = self.renewal_of(&record)?;
        let request = json!({ "do": "renew", "client_id": record.client_id, "refresh_token": record.refresh });
        let answer = self.asked(&request, &mut |_| ()).map_err(|failed| match failed.ended.then(|| self.forget(record.clone())) {
            Some(Err(why)) => Failed { why, ended: true },
            _ => failed,
        })?;
        let tokens: Tokens = part(&answer, "tokens")?;
        let access = Access { token: tokens.access_token.clone(), expires_at: tokens.expires_at };
        let _ = self.save(Unkept { replaced: record.refresh.clone(), next: record.with(tokens) }); // it logs why, and the next call tries again
        Ok(access)
    }

    /// Once the keychain takes the sign-in again. `settle` waits while this is locked, and nothing begins after it.
    fn renewal_of(&self, record: &Record) -> Result<MutexGuard<'_, ()>, Said> {
        self.entries.write(ENTRY, &json!(record).to_string())?;
        let renewing = self.renewing.lock().unwrap();
        if self.ending.load(Ordering::SeqCst) { Err(said!("core.chatgpt.noAnswer")) } else { Ok(renewing) }
    }

    /// Unless another program has changed the sign-in since.
    fn keep_the_unkept(&self) -> Result<(), Said> {
        if self.unkept.lock().unwrap().is_some() {
            self.entries.forget();
            self.drop_replaced()?;
        }
        let unkept = self.unkept.lock().unwrap().clone();
        unkept.map_or(Ok(()), |unkept| self.save(unkept))
    }

    /// Tried twice, unless the person refused.
    fn save(&self, unkept: Unkept) -> Result<(), Said> {
        let kept = self.keep(&unkept.next).or_else(|why| if is_refusal(&why) { Err(why) } else { self.keep(&unkept.next) });
        *self.unkept.lock().unwrap() = kept.is_err().then_some(unkept);
        kept.inspect_err(|why| eprintln!("openSkydive: a renewed ChatGPT sign-in is not in the keychain yet: {why}"))
    }

    fn asked(&self, request: &Value, heard: &mut dyn FnMut(&Value)) -> Result<Value, Failed> {
        let answer = self.helper.ask(request, heard).ok_or_else(|| said!("core.chatgpt.noAnswer"))?;
        match Said::field(&answer, "problem") {
            Some(why) => Err(Failed { why, ended: answer["sign_in_again"] == true }),
            None => Ok(answer),
        }
    }

    /// In one change where an entry can take it. Otherwise the first change has the token that renews, and the last one says that
    /// the parts are whole. The parts have no gap at any time.
    fn keep(&self, next: &Record) -> Result<(), Said> {
        if !self.entries.splits() {
            return self.write(next);
        }
        let mut record = Record { access: None, expires_at: 0, ..next.clone() };
        self.write(&record)?;
        let parts: Vec<&[u8]> = next.access.as_deref().unwrap_or_default().as_bytes().chunks(PART).collect();
        for (number, part) in parts.iter().enumerate() {
            self.entries.write(&part_name(number), &String::from_utf8_lossy(part))?;
        }
        self.drop_parts(parts.len())?;
        record.expires_at = next.expires_at;
        self.write(&record)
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
    fn forget(&self, record: Record) -> Result<(), Said> {
        self.write(&Record { host_id: record.host_id, client_id: record.client_id, ..Record::default() })?;
        self.tell_others();
        if self.entries.splits() { self.drop_parts(0) } else { Ok(()) }
    }

    fn write(&self, record: &Record) -> Result<(), Said> {
        self.entries.write(ENTRY, &json!(record).to_string())?;
        *self.unkept.lock().unwrap() = None;
        *self.left_alone.lock().unwrap() = None;
        Ok(())
    }

    /// For the end of the program, which begins no renewal from here on. Waits for one of its own to the end (`WAIT`): cut off, it
    /// loses the sign-in. Another program gets this much patience. Saving comes on top, and on a Mac that can wait for the person.
    /// An error when a renewed sign-in could not be saved.
    pub fn settle(&self, patience: Duration) -> Result<(), Said> {
        self.end_renewals();
        drop(self.renewing.lock().unwrap());
        let turn = self.turn_within(patience);
        if turn.is_some() {
            let _ = self.keep_the_unkept(); // the last chance: it is only in memory
        }
        self.unkept.lock().unwrap().as_ref().map_or(Ok(()), |_| Err(said!("core.chatgpt.notSaved")))
    }

    /// The program ends soon. A renewal that is under way goes on.
    pub fn end_renewals(&self) {
        self.ending.store(true, Ordering::SeqCst);
    }

    /// None when others have the lock for that long, or when there is none: nothing was ever signed in.
    fn turn_within(&self, patience: Duration) -> Option<File> {
        let until = Instant::now() + patience;
        while self.lock.exists() {
            let file = crate::one_copy::open(&self.lock).ok()?;
            if file.try_lock().is_ok() {
                return Some(file);
            }
            if until.saturating_duration_since(Instant::now()).is_zero() {
                break;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        None
    }

    fn turn(&self) -> Result<File, Said> {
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

/// Empty before the first sign-in. None when it cannot be read now, which is no change.
fn mark_in(file: &Path) -> Option<String> {
    match fs::read_to_string(file) {
        Ok(mark) => Some(mark),
        Err(error) => (error.kind() == io::ErrorKind::NotFound).then(String::new),
    }
}

fn is_of_the_keychain(why: &Said) -> bool {
    is_refusal(why) || why.code() == Some("core.chatgpt.keychain")
}

/// macOS asked the person, and they did not allow it.
pub fn is_refusal(why: &Said) -> bool {
    why.code() == Some("core.chatgpt.keychainRefused")
}

fn part_name(number: usize) -> String {
    format!("{ENTRY}_{number}")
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
