//! The ChatGPT sign-in as the core keeps it: a stand-in for the keychain, for the helper that asks OpenAI, and for the clock.

use std::collections::{BTreeMap, VecDeque};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};

use openskydive_lib::backend::Invocation;
use openskydive_lib::chatgpt::{clock, is_ready, Asks, Entries, Helper as Program, Plan, Status};
use openskydive_lib::doctor;
use openskydive_lib::keys::{KeyVault, ServerVault};
use openskydive_lib::model_ref::ModelRef;
use openskydive_lib::remembered::Remembered;
use openskydive_lib::settings::Settings;
use openskydive_lib::said::Said;
use serde_json::{json, Value};

const NOW: u64 = 1_790_000_000;
const HOUR: u64 = 3600;

/// Takes at most as many characters in one entry as Windows does, unless it is a Mac's, and fails where a test says so.
#[derive(Default)]
struct Vault {
    mac: bool,
    reads: Mutex<Vec<String>>,
    /// Why no entry can be read.
    unreadable: Mutex<Option<&'static str>>,
    /// After how many more writes the person refuses one.
    refuses_after: Mutex<Option<usize>>,
    /// After how many more writes something cannot be done, as in `broken`.
    breaks_after: Mutex<Option<(usize, &'static str)>>,
    entries: Mutex<BTreeMap<String, String>>,
    /// What cannot be done: "read", or "write" or "delete" and an entry's name.
    broken: Mutex<Vec<&'static str>>,
    /// Every write, by its entry's name.
    written: Mutex<Vec<String>>,
    /// How many more changes there are before the program is ended.
    ends_after: Mutex<Option<usize>>,
}

impl Vault {
    fn breaks(&self, what: &'static str) {
        self.broken.lock().unwrap().push(what);
    }
    fn works(&self, what: &str) -> Result<(), Said> {
        let left = if what.starts_with("read") { None } else { *self.ends_after.lock().unwrap() };
        if let Some(left) = left {
            *self.ends_after.lock().unwrap() = Some(left.checked_sub(1).expect("the program is ended here"));
        }
        if self.broken.lock().unwrap().contains(&what) { Err("the keychain is locked".into()) } else { Ok(()) }
    }
}

impl Entries for Vault {
    fn read(&self, name: &str) -> Result<Option<String>, Said> {
        self.reads.lock().unwrap().push(name.into());
        self.works("read")?;
        if let Some(why) = *self.unreadable.lock().unwrap() {
            return Err(coded(why));
        }
        self.works(&format!("read {name}"))?;
        Ok(self.entries.lock().unwrap().get(name).cloned())
    }
    fn write(&self, name: &str, text: &str) -> Result<(), Said> {
        self.works(&format!("write {name}"))?;
        let mut refuses = self.refuses_after.lock().unwrap();
        let left = refuses.take();
        *refuses = left.and_then(|left| left.checked_sub(1));
        if left == Some(0) {
            return Err(refusal());
        }
        drop(refuses);
        let mut breaks = self.breaks_after.lock().unwrap();
        if let Some((left, what)) = breaks.take() {
            if left == 1 { self.breaks(what) } else { *breaks = Some((left - 1, what)) }
        }
        drop(breaks);
        assert!(self.mac || text.encode_utf16().count() * 2 <= 2560, "{name} is too long for Windows");
        self.written.lock().unwrap().push(name.into());
        self.entries.lock().unwrap().insert(name.into(), text.into());
        Ok(())
    }
    fn delete(&self, name: &str) -> Result<(), Said> {
        self.works(&format!("delete {name}"))?;
        self.entries.lock().unwrap().remove(name);
        Ok(())
    }
    fn splits(&self) -> bool {
        !self.mac
    }
    fn ask_again(&self, _: &str) {}
    fn forget(&self) {}
}

impl KeyVault for Vault {
    fn get(&self, name: &str) -> Option<String> {
        self.read(name).ok().flatten()
    }
    fn set(&self, _: &str, _: &str) -> Result<(), Said> {
        unreachable!("a page writes no entry of the sign-in")
    }
}

/// Answers each request with the next answer, and keeps the requests.
#[derive(Default)]
struct Helper {
    answers: Mutex<VecDeque<Option<Value>>>,
    asked: Mutex<Vec<Value>>,
    /// The addresses it gives to open, in place of the usual one.
    pages: Mutex<Vec<&'static str>>,
    cancelled: AtomicU64,
    /// How long OpenAI takes for a renewal.
    renews_in: Mutex<std::time::Duration>,
}

impl Asks for Helper {
    fn ask(&self, request: &Value, heard: &mut dyn FnMut(&Value)) -> Option<Value> {
        self.asked.lock().unwrap().push(request.clone());
        if request["do"] == "renew" {
            std::thread::sleep(*self.renews_in.lock().unwrap());
        }
        if request["do"] == "sign_in" {
            let pages = self.pages.lock().unwrap().clone();
            let usual = ["https://auth.openai.com/api/accounts/authorize?state=1"];
            if pages.is_empty() { usual.to_vec() } else { pages }.iter().for_each(|page| heard(&json!({ "open": page })));
        }
        self.answers.lock().unwrap().pop_front().expect("the helper was asked once more than expected")
    }
    fn cancel(&self) {
        self.cancelled.fetch_add(1, Ordering::SeqCst);
    }
}

struct Desk {
    vault: Arc<Vault>,
    helper: Arc<Helper>,
    now: Arc<AtomicU64>,
    folder: tempfile::TempDir,
}

impl Desk {
    fn new(answers: impl IntoIterator<Item = Option<Value>>) -> Self {
        let helper = Helper { answers: Mutex::new(answers.into_iter().collect()), ..Helper::default() };
        Self { vault: Arc::default(), helper: Arc::new(helper), now: Arc::new(NOW.into()), folder: tempfile::tempdir().unwrap() }
    }
    fn on_a_mac(self) -> Self {
        Self { vault: Arc::new(Vault { mac: true, ..Vault::default() }), ..self }
    }
    /// The app, or another process of it, which has only what the keychain has.
    fn app(&self) -> Plan {
        let now = self.now.clone();
        Plan::new(self.vault.clone(), self.helper.clone(), self.folder.path().join("chatgpt.lock"), move || now.load(Ordering::SeqCst))
    }
    fn signed_in(answers: impl IntoIterator<Item = Option<Value>>) -> Self {
        let desk = Desk::new([Some(signed_in(json!(true)))].into_iter().chain(answers));
        desk.app().sign_in(false, &|_| Ok(())).unwrap();
        desk.helper.asked.lock().unwrap().clear();
        desk
    }
    fn at(&self, seconds: u64) -> &Self {
        self.now.store(NOW + seconds, Ordering::SeqCst);
        self
    }
    fn asked(&self) -> Vec<String> {
        self.helper.asked.lock().unwrap().iter().map(|asked| asked["do"].as_str().unwrap().to_string()).collect()
    }
    fn entry(&self, name: &str) -> Option<String> {
        self.vault.entries.lock().unwrap().get(name).cloned()
    }
    fn record(&self) -> Value {
        serde_json::from_str(&self.entry("OPENSKYDIVE_CHATGPT").unwrap()).unwrap()
    }
    fn status(&self) -> Status {
        self.app().status(false).unwrap()
    }
    /// Whether the plan may be used, for somebody who is signed in.
    fn plan(&self) -> Option<Option<bool>> {
        let now = self.status();
        assert_eq!(is_ready(&*self.vault), now.signed_in && now.plan == Some(true));
        now.signed_in.then_some(now.plan)
    }
    /// No entry has any of the account or its tokens.
    fn has_forgotten(&self) -> bool {
        let left: Vec<_> = self.vault.entries.lock().unwrap().values().cloned().collect();
        !left.iter().any(|entry| ["access-", "refresh-", "ada@example.com", "user-1"].iter().any(|secret| entry.contains(secret)))
    }
}

/// As the helper gives them: an hour, renewed at the earliest 361 s before its end.
fn tokens(number: u64, plan: Value) -> Value {
    let from = NOW + (number - 1) * HOUR;
    json!({ "access_token": format!("access-{number}"), "refresh_token": format!("refresh-{number}"), "expires_at": from + HOUR, "not_before": from + 3239, "plan": plan })
}

fn signed_in(plan: Value) -> Value {
    json!({ "account": { "client_id": "oaiapp_1", "email": "ada@example.com", "subject": "user-1" }, "tokens": tokens(1, plan) })
}

fn renewed(number: u64) -> Option<Value> {
    Some(json!({ "tokens": tokens(number, json!(true)) }))
}

/// A sign-in or a renewal, with an access token of one letter.
fn long(letter: &str, number: u64, size: usize) -> Option<Value> {
    let mut answer = signed_in(json!(true));
    answer["tokens"] = tokens(number, json!(true));
    answer["tokens"]["access_token"] = json!(letter.repeat(size));
    Some(answer)
}

fn failed(code: &str, again: bool) -> Option<Value> {
    Some(json!({ "problem": "Why", "sign_in_again": again, "say": { "problem": { "code": code, "values": {} } } }))
}

fn code<T>(answer: Result<T, Said>) -> String {
    answer.err().expect("a problem").code().unwrap_or("none").to_string()
}

#[test]
fn the_first_sign_in_keeps_a_host_id_and_a_later_one_uses_it_again() {
    let desk = Desk::new([failed("chatgpt.denied", false), Some(signed_in(json!(true))), Some(signed_in(json!(true)))]);
    let opened = Mutex::new(vec![]);
    let open = |url: &str| {
        opened.lock().unwrap().push(url.to_string());
        Ok(())
    };
    assert_eq!(code(desk.app().sign_in(false, &open)), "chatgpt.denied");
    assert_eq!(desk.plan(), None);
    for _ in 0..2 {
        desk.app().sign_in(false, &open).unwrap();
    }
    let asked = desk.helper.asked.lock().unwrap().clone();
    let host = asked[0]["host_id"].as_str().unwrap();
    assert!(host.starts_with("urn:uuid:") && host.len() == 45 && host.as_bytes()[23] == b'4', "{host}");
    assert!(asked.iter().all(|each| each["host_id"] == host));
    assert_eq!((&asked[1]["client_id"], &asked[1]["subject"]), (&Value::Null, &Value::Null));
    assert_eq!((&asked[2]["client_id"], &asked[2]["email"], &asked[2]["subject"]), (&json!("oaiapp_1"), &json!("ada@example.com"), &json!("user-1")));
    assert_eq!(opened.lock().unwrap().len(), 3);
}

#[test]
fn an_address_elsewhere_is_not_opened() {
    let desk = Desk::new([None]);
    *desk.helper.pages.lock().unwrap() = vec!["https://auth.openai.com.evil.example/api/accounts/authorize?x", "file:///etc/passwd", "https://auth.openai.com/other"];
    assert_eq!(code(desk.app().sign_in(false, &|url| panic!("opened {url}"))), "core.chatgpt.noAnswer");
}

#[test]
fn a_token_is_given_again_until_five_minutes_before_its_end_also_by_a_restarted_app() {
    let desk = Desk::signed_in([renewed(2)]);
    for seconds in [0, 60, 3239, HOUR - 301] {
        assert_eq!(desk.at(seconds).app().access(0).unwrap().token, "access-1", "{seconds}");
    }
    assert!(desk.asked().is_empty());
    let next = desk.at(HOUR - 300).app().access(0).unwrap();
    assert_eq!((next.token.as_str(), next.expires_at), ("access-2", NOW + 2 * HOUR));
    assert_eq!(desk.helper.asked.lock().unwrap()[0], json!({ "do": "renew", "client_id": "oaiapp_1", "refresh_token": "refresh-1" }));
    assert_eq!(desk.record()["refresh"], "refresh-2");
    assert_eq!(desk.app().access(0).unwrap().token, "access-2");
    assert_eq!(desk.asked(), ["renew"]);
}

#[test]
fn nothing_is_renewed_before_openai_allows_it() {
    let late = |answer: Value| {
        let mut answer = answer;
        answer["tokens"]["not_before"] = json!(NOW + HOUR - 60);
        Some(answer)
    };
    let desk = Desk::new([late(signed_in(json!(true))), renewed(2)]);
    desk.app().sign_in(false, &|_| Ok(())).unwrap();
    assert_eq!(desk.at(HOUR - 200).app().access(0).unwrap().token, "access-1");
    assert_eq!(desk.at(HOUR - 60).app().access(0).unwrap().token, "access-2");
}

#[test]
fn a_token_that_has_ended_is_never_given() {
    let desk = Desk::signed_in([failed("chatgpt.unreached", false), failed("chatgpt.unreached", false), renewed(3)]);
    assert_eq!(desk.at(HOUR - 120).app().access(0).unwrap().token, "access-1", "still good for two minutes");
    assert_eq!(code(desk.at(HOUR - 119).app().access(0)), "chatgpt.unreached");
    assert_eq!(desk.at(2 * HOUR + 5).app().access(0).unwrap().token, "access-3");
}

#[test]
fn a_refused_token_is_renewed_once_even_before_that_time() {
    let desk = Desk::signed_in([renewed(2)]);
    let refused = desk.app().access(0).unwrap().expires_at;
    assert_eq!(desk.app().access(refused).unwrap().token, "access-2");
    assert_eq!(desk.app().access(refused).unwrap().token, "access-2", "another call that had the same token");
    assert_eq!(desk.asked(), ["renew"]);
}

#[test]
fn a_refused_token_is_not_given_again_when_it_cannot_be_renewed() {
    let desk = Desk::signed_in([failed("chatgpt.refused", false)]);
    assert_eq!(code(desk.app().access(NOW + HOUR)), "chatgpt.refused");
    assert_eq!(desk.plan(), Some(Some(true)));
}

#[test]
fn many_askers_at_once_renew_once() {
    let desk = Desk::signed_in([renewed(2)]);
    desk.at(HOUR - 10);
    let (one, other) = (desk.app(), desk.app()); // the app and `--doctor`
    std::thread::scope(|scope| {
        let asking: Vec<_> = (0..8).map(|n| scope.spawn({ let app = if n % 2 == 0 { &one } else { &other }; move || app.access(0).unwrap().token })).collect();
        assert!(asking.into_iter().all(|each| each.join().unwrap() == "access-2"));
    });
    assert_eq!(desk.asked(), ["renew"]);
}

#[test]
fn only_a_dead_refresh_token_ends_the_sign_in() {
    let desk = Desk::signed_in([None, failed("chatgpt.signInAgain", true)]);
    desk.at(HOUR);
    assert_eq!(code(desk.app().access(0)), "core.chatgpt.noAnswer");
    assert_eq!(desk.plan(), Some(Some(true)));
    assert_eq!(code(desk.app().access(0)), "chatgpt.signInAgain");
    assert_eq!(desk.plan(), None);
    assert_eq!(code(desk.app().access(0)), "core.chatgpt.signedOut");
}

#[test]
fn a_token_longer_than_one_entry_comes_back_whole() {
    let long: String = (0..4000).map(|n| char::from(b'a' + (n % 26) as u8)).collect();
    let with = |mut answer: Value, token: &str| {
        answer["tokens"]["access_token"] = json!(token);
        Some(answer)
    };
    let desk = Desk::new([with(signed_in(json!(true)), &long), with(json!({ "tokens": tokens(2, Value::Null) }), "short")]);
    desk.app().sign_in(false, &|_| Ok(())).unwrap();
    assert_eq!(desk.app().access(0).unwrap().token, long);
    assert_eq!(desk.at(HOUR).app().access(0).unwrap().token, "short");
    assert_eq!(desk.plan(), Some(Some(true)), "a renewal that does not say keeps what was known");
    assert_eq!(desk.entry("OPENSKYDIVE_CHATGPT_1"), None, "nothing is left of the longer one");
}

#[test]
fn signing_out_forgets_the_sign_in_also_when_openai_does_not_answer() {
    for (answer, confirmed) in [(json!({ "revoked": true }), true), (json!({ "revoked": false }), false)] {
        assert_eq!(Desk::signed_in([Some(answer)]).app().sign_out(&|| ()), Ok(confirmed));
    }
    let desk = Desk::signed_in([None, Some(signed_in(json!(true)))]);
    let before = desk.helper.cancelled.load(Ordering::SeqCst);
    assert_eq!(desk.app().sign_out(&|| ()), Ok(false));
    assert_eq!(desk.helper.cancelled.load(Ordering::SeqCst), before + 1, "a page still open would sign the person in again");
    assert_eq!(desk.helper.asked.lock().unwrap()[0], json!({ "do": "sign_out", "client_id": "oaiapp_1", "refresh_token": "refresh-1" }));
    assert!(desk.plan().is_none() && desk.has_forgotten());
    assert_eq!(desk.app().sign_out(&|| ()), Ok(true), "nothing is left to end");
    desk.app().sign_in(false, &|_| Ok(())).unwrap();
    let again = desk.helper.asked.lock().unwrap()[1].clone();
    assert_eq!((&again["client_id"], &again["email"], &again["subject"]), (&json!("oaiapp_1"), &Value::Null, &Value::Null));
}

#[test]
fn the_plan_is_given_only_when_openai_granted_it_and_is_asked_for_again_otherwise() {
    for plan in [json!(false), Value::Null] {
        let desk = Desk::new([Some(signed_in(plan.clone())), Some(signed_in(json!(true)))]);
        desk.app().sign_in(false, &|_| Ok(())).unwrap();
        assert_eq!(desk.plan(), Some(plan.as_bool()));
        assert_eq!(code(desk.app().access(0)), "core.chatgpt.planOff");
        desk.app().sign_in(false, &|_| Ok(())).unwrap();
        assert_eq!(desk.helper.asked.lock().unwrap().iter().map(|each| each["consent"] == true).collect::<Vec<_>>(), [false, true]);
        assert_eq!(desk.app().access(0).unwrap().token, "access-1");
    }
}

#[test]
fn a_sign_in_that_openai_ended_leaves_nothing_that_would_refuse_another_account() {
    let desk = Desk::signed_in([failed("chatgpt.signInAgain", true), Some(signed_in(json!(true)))]);
    assert_eq!(code(desk.at(HOUR - 200).app().access(0)), "chatgpt.signInAgain", "told at once, also while the token is good");
    assert!(desk.has_forgotten());
    desk.app().sign_in(false, &|_| Ok(())).unwrap();
    let asked = desk.helper.asked.lock().unwrap()[1].clone();
    assert_eq!((&asked["client_id"], &asked["email"], &asked["subject"]), (&json!("oaiapp_1"), &Value::Null, &Value::Null));
}

#[test]
fn an_ended_sign_in_that_cannot_be_deleted_is_told_and_its_token_is_not_used() {
    let desk = Desk::signed_in([failed("chatgpt.signInAgain", true)]);
    *desk.vault.breaks_after.lock().unwrap() = Some((1, "write OPENSKYDIVE_CHATGPT"));
    assert_eq!(desk.at(HOUR - 200).app().access(0).err().unwrap().english(), "the keychain is locked");
}

#[test]
fn a_keychain_that_cannot_be_read_is_not_an_empty_one() {
    let desk = Desk::signed_in([]);
    let before = desk.vault.entries.lock().unwrap().clone();
    desk.vault.breaks("read");
    let locked = |answer: Result<(), Said>| assert_eq!(answer.unwrap_err().english(), "the keychain is locked");
    locked(desk.app().status(false).map(|_| ()));
    locked(desk.app().access(0).map(|_| ()));
    locked(desk.app().sign_out(&|| ()).map(|_| ()));
    locked(desk.app().sign_in(false, &|_| Ok(())).map(|_| ()));
    assert!(desk.asked().is_empty() && *desk.vault.entries.lock().unwrap() == before);
}

#[test]
fn a_sign_in_that_cannot_be_kept_is_ended_at_openai_and_an_earlier_one_stays() {
    let ended = || Some(json!({ "revoked": true }));
    let mut other = signed_in(json!(true));
    other["tokens"]["refresh_token"] = json!("refresh-9");
    let desk = Desk::signed_in([Some(other.clone()), ended(), Some(other), ended()]);
    desk.vault.breaks("write OPENSKYDIVE_CHATGPT");
    assert_eq!(desk.app().sign_in(false, &|_| Ok(())).unwrap_err().english(), "the keychain is locked");
    assert_eq!(desk.helper.asked.lock().unwrap()[1], json!({ "do": "sign_out", "client_id": "oaiapp_1", "refresh_token": "refresh-9" }));
    assert_eq!(desk.app().access(0).unwrap().token, "access-1");
    desk.vault.broken.lock().unwrap().clear();
    desk.vault.breaks("write OPENSKYDIVE_CHATGPT_0");
    desk.app().sign_in(false, &|_| Ok(())).unwrap_err();
    assert!(desk.asked() == ["sign_in", "sign_out", "sign_in", "sign_out"] && desk.has_forgotten());
}

#[test]
fn a_renewal_that_is_kept_in_part_gives_its_token_and_never_a_mixed_one() {
    let desk = Desk::new([long("a", 1, 1500), long("b", 2, 1500), long("c", 2, 1500)]);
    desk.app().sign_in(false, &|_| Ok(())).unwrap();
    desk.vault.written.lock().unwrap().clear();
    desk.vault.breaks("write OPENSKYDIVE_CHATGPT_1");
    assert_eq!(desk.at(HOUR).app().access(0).unwrap().token, "b".repeat(1500));
    assert_eq!(desk.record()["refresh"], "refresh-2", "without it the sign-in is lost");
    assert_eq!(desk.record()["expires_at"], 0, "no token is there while its parts may be of two");
    desk.vault.broken.lock().unwrap().clear();
    assert!((0..2).all(|_| desk.app().access(0).unwrap().token == "c".repeat(1500)));
}

/// The app is ended after each single change of the keychain, with a token that gets shorter or longer.
#[test]
fn no_end_of_the_program_mixes_two_tokens_or_leaves_one_behind() {
    for (sizes, action) in [(2500, 500), (500, 2500), (1500, 1500), (0, 0)].into_iter().flat_map(|sizes| ["renew", "sign_in", "sign_out"].map(|action| (sizes, action))) {
        for steps in 0.. {
            let mac = sizes.0 == 0;
            let sizes = if mac { (2500, 1500) } else { sizes };
            let desk = Desk::new([long("a", 1, sizes.0), long("b", 1, sizes.1)]);
            let desk = if mac { desk.on_a_mac() } else { desk };
            desk.app().sign_in(false, &|_| Ok(())).unwrap();
            desk.at(HOUR - 200);
            *desk.vault.ends_after.lock().unwrap() = Some(steps);
            let app = desk.app();
            let ended = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| match action {
                "renew" => drop(app.access(0)),
                "sign_in" => drop(app.sign_in(false, &|_| Ok(()))),
                _ => drop(app.sign_out(&|| ())),
            }));
            *desk.vault.ends_after.lock().unwrap() = None;
            *desk.helper.answers.lock().unwrap() = VecDeque::from([None, None]);
            let token = desk.app().access(0).map(|access| access.token).unwrap_or_default();
            assert!(["".to_string(), "a".repeat(sizes.0), "b".repeat(sizes.1)].contains(&token), "{action} {sizes:?} {steps}");
            *desk.helper.answers.lock().unwrap() = VecDeque::from([None]);
            desk.app().sign_out(&|| ()).unwrap();
            assert_eq!(desk.vault.entries.lock().unwrap().keys().collect::<Vec<_>>(), ["OPENSKYDIVE_CHATGPT"]);
            if ended.is_ok() {
                assert!(if mac { steps == if action == "renew" { 2 } else { 1 } } else { steps > 1 }, "{action}: {steps} changes");
                break;
            }
        }
    }
}

#[test]
fn a_sign_in_whose_end_was_interrupted_does_not_refuse_another_account() {
    let desk = Desk::signed_in([Some(json!({ "revoked": true })), Some(signed_in(Value::Null))]);
    desk.vault.breaks("delete OPENSKYDIVE_CHATGPT_0");
    desk.app().sign_out(&|| ()).unwrap_err();
    desk.app().sign_in(false, &|_| Ok(())).unwrap();
    let asked = desk.helper.asked.lock().unwrap()[1].clone();
    assert_eq!((&asked["email"], &asked["subject"], &asked["consent"]), (&Value::Null, &Value::Null, &json!(false)));
    assert_eq!(desk.plan(), Some(None), "what was known of the one before does not count");
}

#[test]
fn a_record_that_makes_no_sense_is_told_and_a_sign_out_or_a_new_sign_in_clears_it() {
    let desk = Desk::signed_in([Some(signed_in(json!(true)))]);
    let damaged = || desk.vault.entries.lock().unwrap().insert("OPENSKYDIVE_CHATGPT".into(), r#"{"plan":"ada@example.com"}"#.into());
    damaged();
    assert_eq!(desk.status(), Status { signed_in: true, ..Status::default() });
    assert_eq!(desk.app().sign_in(false, &|_| Ok(())), Ok(true));
    assert_eq!(desk.app().access(0).unwrap().token, "access-1");
    desk.helper.asked.lock().unwrap().clear();
    damaged();
    let told = desk.app().access(0).err().unwrap();
    assert!(told.code() == Some("core.chatgpt.damaged") && !told.english().contains("ada"));
    assert_eq!(desk.app().sign_out(&|| ()), Ok(false), "OpenAI cannot be asked without the sign-in's ID");
    assert!(desk.has_forgotten() && desk.asked().is_empty());
}

#[test]
fn a_sign_out_says_what_could_not_be_deleted_and_the_next_one_deletes_it() {
    let desk = Desk::signed_in([Some(json!({ "revoked": true }))]);
    desk.vault.breaks("delete OPENSKYDIVE_CHATGPT_0");
    assert_eq!(desk.app().sign_out(&|| ()).unwrap_err().english(), "the keychain is locked");
    assert_eq!((desk.asked(), desk.plan()), (vec!["sign_out".to_string()], None));
    assert!(!desk.has_forgotten());
    desk.vault.broken.lock().unwrap().clear();
    assert_eq!(desk.app().sign_out(&|| ()), Ok(true));
    assert!(desk.has_forgotten());
}

#[test]
fn a_browser_that_does_not_open_ends_the_sign_in_and_says_so() {
    let desk = Desk::new([None]);
    let told = desk.app().sign_in(false, &|_| Err(std::io::Error::other("no browser for ada@example.com"))).unwrap_err();
    assert_eq!((told.code(), desk.helper.cancelled.load(Ordering::SeqCst)), (Some("core.chatgpt.notOpened"), 1));
    assert!(!told.english().contains("ada"));
}

#[test]
fn a_sign_in_waits_for_a_renewal_before_it_writes() {
    let desk = Desk::new([Some(signed_in(json!(true)))]);
    let other = std::fs::File::create(desk.folder.path().join("chatgpt.lock")).unwrap();
    let app = desk.app();
    std::thread::scope(|scope| {
        // Another program takes its turn while the person is in the browser.
        let signing_in = scope.spawn(|| app.sign_in(false, &|_| other.lock()));
        std::thread::sleep(std::time::Duration::from_millis(150));
        assert!(!signing_in.is_finished() && desk.plan().is_none());
        other.unlock().unwrap();
        signing_in.join().unwrap().unwrap();
    });
    assert_eq!(desk.plan(), Some(Some(true)));
}

#[test]
fn the_bridges_question_is_answered_on_one_line_and_no_other_line_is_taken_for_one() {
    let desk = Desk::signed_in([renewed(2), failed("chatgpt.signInAgain", true)]);
    let app = Arc::new(desk.app());
    let (tell, told) = std::sync::mpsc::channel();
    let ask = |line: &str| {
        let tell = tell.clone();
        app.hand_over(line, move |answer| tell.send(answer.to_string()).unwrap()).then(|| serde_json::from_str::<Value>(&told.recv().unwrap()).unwrap())
    };
    let questions: Vec<_> = include_str!("../../protocol/fixtures.jsonl").lines().filter(|line| ask(line).is_some()).collect();
    assert!(questions.len() == 2 && questions.iter().all(|line| line.contains(r#""type":"model_access_wanted""#)));
    assert!(ask("not JSON").is_none() && desk.asked().is_empty());
    let given = ask(r#"{"type":"model_access_wanted","id":"a7","refused":0}"#).unwrap();
    assert_eq!(given, json!({ "dir": "command", "type": "model_access", "id": "a7", "token": "access-1", "expires_at": NOW + HOUR, "problem": "" }));
    let refused = |end: u64| json!({ "type": "model_access_wanted", "id": "a8", "refused": end }).to_string();
    assert_eq!(ask(&refused(NOW + HOUR)).unwrap()["token"], "access-2");
    let problem = ask(&refused(NOW + 2 * HOUR)).unwrap();
    assert_eq!((&problem["token"], &problem["expires_at"]), (&json!(""), &json!(0)));
    assert_eq!((&problem["problem"], &problem["say"]["problem"]["code"]), (&json!("Why"), &json!("chatgpt.signInAgain")));
}

#[test]
fn the_clock_counts_seconds() {
    assert!((1_790_000_000..4_000_000_000).contains(&clock()));
}

#[cfg(unix)]
fn program(script: &str) -> Program {
    let args = vec!["-c".to_string(), script.to_string()];
    Program::new(move || Invocation { program: "/bin/sh".into(), args: args.clone(), cwd: "/".into(), env: vec![] })
}

#[cfg(unix)]
#[test]
fn a_request_goes_through_the_helpers_input_and_the_first_line_without_an_address_is_the_answer() {
    let script = r#"read asked; echo '{"open":"https://one"}'; echo 'not json'; echo "{\"asked\":$asked,\"arguments\":\"$*\"}""#;
    let request = json!({ "do": "sign_in", "refresh_token": "refresh-1" });
    let mut heard = vec![];
    let answer = program(script).ask(&request, &mut |line| heard.push(line.clone()));
    assert_eq!(answer, Some(json!({ "asked": request, "arguments": "" })));
    assert_eq!(heard, [json!({ "open": "https://one" })]);
    assert_eq!(program("exit 1").ask(&json!({ "do": "renew" }), &mut |_| ()), None);
}

#[cfg(unix)]
#[test]
fn a_sign_in_that_is_cancelled_ends_the_helper_and_a_renewal_goes_on() {
    let helper = program(r#"read asked; echo '{"open":"https://one"}'; exec sleep 30"#);
    let began = std::time::Instant::now();
    assert_eq!(helper.ask(&json!({ "do": "sign_in" }), &mut |_| helper.cancel()), None);
    let renewing = program(r#"read asked; echo '{"open":""}'; sleep 0.2; echo '{"tokens":1}'"#);
    assert_eq!(renewing.ask(&json!({ "do": "renew" }), &mut |_| renewing.cancel()), Some(json!({ "tokens": 1 })));
    assert!(began.elapsed().as_secs() < 5);
}

#[cfg(unix)]
#[test]
fn a_second_sign_in_ends_the_first_and_is_not_ended_with_it() {
    let folder = tempfile::tempdir().unwrap();
    let gate = folder.path().join("go");
    let helper = Arc::new(program(&format!(
        r#"read asked; echo '{{"open":"https://one"}}'; case "$asked" in *second*) while [ ! -e {gate} ]; do sleep 0.02; done; echo '{{"done":2}}';; *) exec sleep 30;; esac"#,
        gate = gate.display()
    )));
    let (opened, first_opened) = std::sync::mpsc::channel();
    let first = std::thread::spawn({ let helper = helper.clone(); move || helper.ask(&json!({ "do": "sign_in" }), &mut |_| opened.send(()).unwrap()) });
    first_opened.recv().unwrap();
    let mut first = Some(first);
    let second = helper.ask(&json!({ "do": "sign_in", "second": 1 }), &mut |_| {
        assert_eq!(first.take().unwrap().join().unwrap(), None); // the first is over, with all it cleans up
        std::fs::write(&gate, "").unwrap();
    });
    assert_eq!(second, Some(json!({ "done": 2 })));
}

#[cfg(unix)]
#[test]
fn a_helper_that_has_answered_or_does_not_listen_is_ended() {
    let folder = tempfile::tempdir().unwrap();
    let id = folder.path().join("id");
    let began = std::time::Instant::now();
    let script = format!(r#"echo $$ > {}; read asked; echo '{{"tokens":1}}'; exec sleep 30"#, id.display());
    assert_eq!(program(&script).ask(&json!({ "do": "renew" }), &mut |_| ()), Some(json!({ "tokens": 1 })));
    let id: i32 = std::fs::read_to_string(id).unwrap().trim().parse().unwrap();
    assert_eq!(unsafe { libc::kill(id, 0) }, -1, "it still runs");
    let deaf = program("exec 0<&-; exec sleep 30").ask(&json!({ "do": "renew", "refresh_token": "x".repeat(300_000) }), &mut |_| ());
    assert!(deaf.is_none() && began.elapsed().as_secs() < 10);
}

#[test]
fn a_window_sees_who_is_signed_in_and_no_token() {
    let desk = Desk::new([Some(signed_in(json!(true))), Some(json!({ "revoked": true }))]);
    assert_eq!(desk.status(), Status::default());
    let app = desk.app();
    assert_eq!(app.sign_in(false, &|_| Ok(())), Ok(true));
    assert!(!app.status(false).unwrap().waiting);
    assert_eq!(json!(desk.status()), json!({ "signedIn": true, "plan": true, "email": "ada@example.com", "known": true, "waiting": false }));
    desk.app().sign_out(&|| ()).unwrap();
    assert_eq!(json!(desk.status()), json!({ "signedIn": false, "plan": null, "email": null, "known": true, "waiting": false }));
}

#[test]
fn another_account_signs_in_as_a_new_person_on_the_same_computer() {
    let desk = Desk::signed_in([Some(json!({ "revoked": true })), Some(signed_in(json!(true)))]);
    desk.app().sign_out(&|| ()).unwrap();
    desk.app().sign_in(true, &|_| Ok(())).unwrap();
    let asked = desk.helper.asked.lock().unwrap().last().cloned().unwrap();
    assert_eq!((&asked["client_id"], &asked["email"], &asked["subject"], &asked["consent"]), (&Value::Null, &Value::Null, &Value::Null, &json!(false)));
    assert_eq!(asked["host_id"].as_str().map(str::len), Some(45));
}

#[test]
fn a_sign_in_that_is_cancelled_is_no_error_and_keeps_nothing_whenever_that_happens() {
    let answers = || [None, Some(signed_in(json!(true))), Some(json!({ "revoked": true }))];
    for (skip, asked) in [(0, vec!["sign_in"]), (1, vec!["sign_in", "sign_out"])] {
        let desk = Desk::new(answers().into_iter().skip(skip));
        let app = desk.app();
        // The person cancels as the page opens; the helper's answer is already there the second time.
        assert_eq!(app.sign_in(false, &|_| { assert!(app.status(false).unwrap().waiting); app.cancel(); assert!(!app.status(false).unwrap().waiting); Ok(()) }), Ok(false));
        assert!(!app.status(false).unwrap().waiting);
        assert_eq!((desk.asked(), desk.plan()), (asked.into_iter().map(String::from).collect(), None));
    }
}

#[test]
fn a_sign_in_that_is_cancelled_before_its_page_is_there_opens_none() {
    let desk = Desk::new([None]);
    let app = desk.app();
    std::thread::scope(|scope| {
        let other = std::fs::File::create(desk.folder.path().join("chatgpt.lock")).unwrap();
        other.lock().unwrap();
        let signing_in = scope.spawn(|| app.sign_in(false, &|url| panic!("opened {url}")));
        std::thread::sleep(std::time::Duration::from_millis(150));
        app.cancel();
        other.unlock().unwrap();
        assert_eq!(signing_in.join().unwrap(), Ok(false));
    });
    assert!(desk.helper.cancelled.load(Ordering::SeqCst) >= 2, "the helper that started late is ended too");
}

#[test]
fn the_models_are_those_that_openai_names_for_the_plan() {
    let models = json!([{ "id": "gpt-9", "name": "GPT-9" }]);
    let desk = Desk::signed_in([Some(json!({ "models": models })), failed("chatgpt.unreached", false)]);
    assert_eq!(desk.app().models(), Ok(models));
    assert_eq!(desk.helper.asked.lock().unwrap()[0], json!({ "do": "models", "access_token": "access-1" }));
    assert_eq!(code(desk.app().models()), "chatgpt.unreached");
    assert_eq!(code(Desk::new([]).app().models()), "core.chatgpt.signedOut");
}

#[test]
fn the_check_asks_nobody_and_says_what_is_missing() {
    assert_eq!(code(Desk::new([]).app().check()), "core.chatgpt.signedOut");
    let desk = Desk::new([Some(signed_in(json!(false)))]);
    desk.app().sign_in(false, &|_| Ok(())).unwrap();
    assert_eq!(code(desk.app().check()), "core.chatgpt.planOff");
    let desk = Desk::signed_in([]);
    assert!(desk.at(10 * HOUR).app().check().is_ok() && desk.asked().is_empty());
}

#[test]
fn a_sign_out_is_told_before_openai_is_asked() {
    let desk = Desk::signed_in([Some(json!({ "revoked": true }))]);
    let told = AtomicU64::new(0);
    let gone = || {
        assert!(desk.plan().is_none() && desk.asked().is_empty());
        told.fetch_add(1, Ordering::SeqCst);
    };
    assert_eq!((desk.app().sign_out(&gone), told.load(Ordering::SeqCst)), (Ok(true), 1));
}

#[test]
fn a_settings_folder_that_cannot_be_written_is_told_in_our_words() {
    let desk = Desk::new([]);
    let file = desk.folder.path().join("a file");
    std::fs::write(&file, "").unwrap();
    let app = Plan::new(desk.vault.clone(), desk.helper.clone(), file.join("chatgpt.lock"), || NOW);
    assert_eq!(code(app.access(0)), "core.chatgpt.noLock");
}

#[test]
fn an_app_that_ends_waits_a_moment_for_a_renewal_and_no_longer() {
    let desk = Desk::new([]);
    let (soon, never) = (std::time::Duration::from_millis(200), std::time::Duration::from_secs(20));
    let timed = |patience| {
        let begun = std::time::Instant::now();
        desk.app().settle(patience).unwrap();
        begun.elapsed()
    };
    assert!(timed(never) < soon && !desk.folder.path().join("chatgpt.lock").exists(), "nothing was ever renewed");
    let renewal = std::fs::File::create(desk.folder.path().join("chatgpt.lock")).unwrap();
    renewal.lock().unwrap();
    assert!((soon..never).contains(&timed(soon)));
    std::thread::scope(|scope| {
        let ending = scope.spawn(|| timed(never));
        std::thread::sleep(soon);
        renewal.unlock().unwrap();
        assert!((soon / 2..never).contains(&ending.join().unwrap()));
    });
}

/// One start of the app: what it has read of the keychain stays with it.
fn started(desk: &Desk) -> (Arc<Remembered>, Plan) {
    let known = Arc::new(Remembered::new(desk.vault.clone()));
    let now = desk.now.clone();
    (known.clone(), Plan::new(known, desk.helper.clone(), desk.folder.path().join("chatgpt.lock"), move || now.load(Ordering::SeqCst)))
}

fn reads(desk: &Desk) -> usize {
    std::mem::take(&mut *desk.vault.reads.lock().unwrap()).len()
}

#[test]
fn a_mac_has_one_entry_and_each_start_of_the_app_reads_it_once() {
    let desk = Desk::new([Some(signed_in(json!(true))), renewed(2), Some(json!({ "revoked": true }))]).on_a_mac();
    let (_, app) = started(&desk);
    app.sign_in(false, &|_| Ok(())).unwrap();
    assert_eq!(desk.vault.entries.lock().unwrap().keys().collect::<Vec<_>>(), ["OPENSKYDIVE_CHATGPT"]);
    let (known, app) = started(&desk);
    reads(&desk);
    std::thread::scope(|scope| {
        (0..4).for_each(|_| drop(scope.spawn(|| app.access(0).unwrap())));
        (0..4).for_each(|_| drop(scope.spawn(|| app.status(false).unwrap())));
    });
    assert_eq!((known.look_up("OPENSKYDIVE_CHATGPT").is_some(), app.check(), app.token().unwrap().token.as_str()), (true, Ok(()), "access-1"));
    assert_eq!(reads(&desk), 1);
    desk.at(HOUR);
    assert_eq!(app.access(0).unwrap().token, "access-2");
    assert_eq!((app.access(0).unwrap().token.as_str(), reads(&desk)), ("access-2", 1), "read anew before a renewal alone");
    assert_eq!((app.sign_out(&|| ()), app.status(true).unwrap().signed_in), (Ok(true), false));
}

#[test]
fn a_keychain_that_locks_later_loses_no_sign_in() {
    for mac in [true, false] {
        let desk = Desk::new([Some(signed_in(json!(true))), renewed(2), renewed(3)]);
        let desk = if mac { desk.on_a_mac() } else { desk };
        let (_, app) = started(&desk);
        app.sign_in(false, &|_| Ok(())).unwrap();
        desk.vault.breaks("read");
        desk.at(HOUR);
        assert_eq!(app.access(0).err().unwrap().english(), "the keychain is locked");
        desk.vault.broken.lock().unwrap().clear();
        desk.vault.breaks("write OPENSKYDIVE_CHATGPT");
        assert_eq!(app.access(0).err().unwrap().english(), "the keychain is locked");
        assert_eq!(desk.asked(), ["sign_in"], "OpenAI would have replaced the token");
        desk.vault.broken.lock().unwrap().clear();

        *desk.vault.breaks_after.lock().unwrap() = Some((1, "write OPENSKYDIVE_CHATGPT")); // it locks while OpenAI answers
        assert_eq!(app.access(0).unwrap().token, "access-2", "it is good for an hour");
        assert_eq!((app.access(0).unwrap().token.as_str(), app.status(false).unwrap().signed_in), ("access-2", true));
        assert_eq!(app.access(NOW + 2 * HOUR).err().unwrap().english(), "the keychain is locked");
        assert_eq!((desk.asked(), desk.record()["refresh"].as_str()), (vec!["sign_in".into(), "renew".into()], Some("refresh-1")));
        desk.vault.broken.lock().unwrap().clear();
        assert_eq!(app.access(0).unwrap().token, "access-2");
        assert_eq!(desk.record()["refresh"], "refresh-2", "kept as soon as that works");
        assert_eq!(desk.at(2 * HOUR).app().access(0).unwrap().token, "access-3");
    }
}

#[test]
fn a_person_who_refuses_at_a_renewal_is_not_asked_twice_and_a_sign_out_forgets_what_was_not_kept() {
    let desk = Desk::new([Some(signed_in(json!(true))), renewed(2), Some(json!({ "revoked": true }))]).on_a_mac();
    let (_, app) = started(&desk);
    app.sign_in(false, &|_| Ok(())).unwrap();
    *desk.vault.refuses_after.lock().unwrap() = Some(0);
    assert_eq!(code(desk.at(HOUR).app().access(0)), "core.chatgpt.keychainRefused");
    assert_eq!((desk.asked(), desk.record()["refresh"].as_str()), (vec!["sign_in".into()], Some("refresh-1")), "nothing is lost");
    *desk.vault.refuses_after.lock().unwrap() = Some(1);
    let app = desk.app();
    assert_eq!(app.access(0).unwrap().token, "access-2");
    assert_eq!(desk.record()["refresh"], "refresh-1", "one try");
    app.settle(std::time::Duration::from_secs(5)).unwrap();
    assert_eq!(desk.record()["refresh"], "refresh-2", "one more as the program ends");
    let desk = Desk::new([Some(signed_in(json!(true))), renewed(2), Some(json!({ "revoked": true }))]).on_a_mac();
    let (_, app) = started(&desk);
    app.sign_in(false, &|_| Ok(())).unwrap();
    *desk.vault.refuses_after.lock().unwrap() = Some(1);
    app.access(desk.at(HOUR).now.load(Ordering::SeqCst)).unwrap();
    assert_eq!((app.sign_out(&|| ()), app.status(false).unwrap().signed_in), (Ok(true), false));
    assert_eq!(desk.helper.asked.lock().unwrap()[2]["refresh_token"], "refresh-2");
    assert!(desk.has_forgotten());
}

/// A copy of the app renews and cannot save it. Another copy then changes the entry, and the first one goes on.
#[test]
fn what_could_not_be_saved_undoes_nothing_that_another_program_saved() {
    let other_person = || {
        let mut answer = signed_in(json!(true));
        answer["tokens"] = tokens(3, json!(true));
        Some(answer)
    };
    for mac in [true, false] {
        let begin = |answers: Vec<Option<Value>>, breaks: &'static str| {
            let desk = Desk::new([long("a", 1, 1500), long("b", 2, 1500)].into_iter().chain(answers));
            let desk = if mac { desk.on_a_mac() } else { desk };
            let (_, app) = started(&desk);
            app.sign_in(false, &|_| Ok(())).unwrap();
            *desk.vault.breaks_after.lock().unwrap() = Some((1, breaks));
            assert_eq!(desk.at(HOUR).now.load(Ordering::SeqCst), NOW + HOUR);
            assert_eq!(app.access(0).unwrap().token, "b".repeat(1500));
            desk.vault.broken.lock().unwrap().clear();
            (desk, app)
        };
        let (desk, app) = begin(vec![other_person()], "write OPENSKYDIVE_CHATGPT");
        desk.app().sign_in(false, &|_| Ok(())).unwrap();
        assert_eq!((app.access(0).unwrap().token.as_str(), desk.record()["refresh"].as_str()), ("access-3", Some("refresh-3")));

        let (desk, app) = begin(vec![Some(json!({ "revoked": true }))], "write OPENSKYDIVE_CHATGPT");
        desk.app().sign_out(&|| ()).unwrap();
        assert_eq!(code(app.access(0)), "core.chatgpt.signedOut");
        assert!(desk.has_forgotten() && !app.status(false).unwrap().signed_in);
    }
    // On Windows, with the new token saved and its parts not: the other program renews once more.
    let desk = Desk::new([long("a", 1, 1500), long("b", 2, 1500), renewed(3)]);
    let (_, app) = started(&desk);
    app.sign_in(false, &|_| Ok(())).unwrap();
    desk.vault.breaks("write OPENSKYDIVE_CHATGPT_0");
    app.access(desk.at(HOUR).now.load(Ordering::SeqCst)).unwrap();
    desk.vault.broken.lock().unwrap().clear();
    assert_eq!(desk.at(2 * HOUR).app().access(0).unwrap().token, "access-3");
    assert_eq!((app.access(0).unwrap().token.as_str(), desk.record()["refresh"].as_str()), ("access-3", Some("refresh-3")));
}

#[test]
fn a_renewal_by_another_program_is_read_and_not_undone() {
    let desk = Desk::signed_in([renewed(2), renewed(3)]);
    let ((_, app), (_, doctor)) = (started(&desk), started(&desk));
    assert_eq!((app.access(0).unwrap().token.as_str(), doctor.access(0).unwrap().token.as_str()), ("access-1", "access-1"));
    desk.at(HOUR);
    assert_eq!(doctor.access(0).unwrap().token, "access-2");
    assert_eq!(app.access(0).unwrap().token, "access-2");
    desk.at(2 * HOUR);
    assert_eq!(app.access(0).unwrap().token, "access-3");
    assert_eq!(desk.helper.asked.lock().unwrap()[1]["refresh_token"], "refresh-2");
}

fn refusal() -> Said {
    coded("core.chatgpt.keychainRefused")
}

fn coded(code: &str) -> Said {
    serde_json::from_value(json!({ "text": "In words", "say": { "code": code, "values": {} } })).unwrap()
}

/// A keychain that asks the person, who refuses once `answer` is free.
#[derive(Default)]
struct Refusing {
    asked: AtomicU64,
    answer: Mutex<()>,
}

impl Entries for Refusing {
    fn read(&self, _: &str) -> Result<Option<String>, Said> {
        self.asked.fetch_add(1, Ordering::SeqCst);
        drop(self.answer.lock());
        Err(refusal())
    }
    fn write(&self, _: &str, _: &str) -> Result<(), Said> {
        unreachable!("nothing is written over a sign-in that was not read")
    }
    fn delete(&self, _: &str) -> Result<(), Said> {
        unreachable!("as above")
    }
    fn splits(&self) -> bool {
        false
    }
    fn ask_again(&self, _: &str) {}
    fn forget(&self) {}
}

fn wait_for(what: &str, happened: impl Fn() -> bool) {
    let end = std::time::Instant::now() + std::time::Duration::from_secs(20);
    while !happened() {
        assert!(std::time::Instant::now() < end, "never happened: {what}");
        std::thread::sleep(std::time::Duration::from_millis(1));
    }
}

#[test]
fn a_person_who_refused_is_asked_again_only_when_they_want_something() {
    let desk = Desk::new([]);
    let keychain = Arc::new(Refusing::default());
    let known = Arc::new(Remembered::new(keychain.clone()));
    let turn = desk.folder.path().join("chatgpt.lock");
    let app = Plan::new(known.clone(), desk.helper.clone(), turn.clone(), || NOW);
    let times = || keychain.asked.swap(0, Ordering::SeqCst);
    let refused = "core.chatgpt.keychainRefused";
    std::thread::scope(|scope| {
        let _on_screen = keychain.answer.lock().unwrap();
        (0..3).for_each(|_| drop(scope.spawn(|| assert_eq!(code(app.status(false)), refused))));
        wait_for("the question", || keychain.asked.load(Ordering::SeqCst) == 1);
        scope.spawn(|| assert_eq!(code(app.access(0)), refused));
        // The call takes its turn only after it has looked whether the person refused before.
        wait_for("the call's turn", || std::fs::File::open(&turn).is_ok_and(|turn| turn.try_lock().is_err()));
    });
    assert_eq!(times(), 1);
    assert_eq!((known.look_up("OPENSKYDIVE_CHATGPT"), code(app.status(false)), code(app.check())), (None, refused.into(), refused.into()));
    assert_eq!(times(), 0);
    for wanted in [app.access(0).err(), app.status(true).err(), app.sign_in(false, &|_| Ok(())).err(), app.sign_out(&|| ()).err()] {
        assert_eq!(wanted.unwrap().code(), Some(refused));
    }
    assert_eq!(times(), 4);
    let key = "OPENSKYDIVE_API_KEY@https://my-server/v1";
    assert_eq!((known.look_up(key), known.look_up(key), times()), (None, None, 1));
    known.ask_again("OPENSKYDIVE_API_KEY");
    assert_eq!((known.look_up(key), known.look_up("OPENSKYDIVE_CHATGPT"), times()), (None, None, 1));
    known.look_for_keys_again();
    assert_eq!((known.look_up(key), known.look_up("OPENSKYDIVE_CHATGPT"), times()), (None, None, 1));
}

/// Within its last five minutes the bridge asks for a token at each model call.
#[test]
fn a_person_who_refuses_at_a_renewal_is_left_alone_while_the_old_token_still_helps() {
    let desk = Desk::new([Some(signed_in(json!(true))), Some(json!({ "revoked": true })), renewed(2)]).on_a_mac();
    let (_, app) = started(&desk);
    app.sign_in(false, &|_| Ok(())).unwrap();
    let refuse = || *desk.vault.refuses_after.lock().unwrap() = Some(0);
    let touched = || reads(&desk) + std::mem::take(&mut *desk.vault.written.lock().unwrap()).len();
    refuse();
    assert_eq!(desk.at(HOUR - 299).now.load(Ordering::SeqCst), NOW + HOUR - 299);
    assert_eq!(app.access(0).unwrap().token, "access-1");
    touched();
    for left in [290, 200, 121, 120] {
        desk.at(HOUR - left);
        assert_eq!((app.access(0).unwrap().token.as_str(), touched()), ("access-1", 0), "{left}");
    }
    refuse();
    assert_eq!(code(desk.at(HOUR - 119).app().access(0)), "core.chatgpt.keychainRefused", "it helps no more");
    desk.at(HOUR - 250);
    assert_eq!(app.access(0).unwrap().token, "access-1");
    app.sign_out(&|| ()).unwrap();
    assert_eq!(code(app.access(0)), "core.chatgpt.signedOut");
}

#[test]
fn a_keychain_that_cannot_be_read_at_a_renewal_fails_no_call_while_the_old_token_helps() {
    for why in ["core.chatgpt.keychainRefused", "core.chatgpt.keychain"] {
        let desk = Desk::new([Some(signed_in(json!(true)))]).on_a_mac();
        let (_, app) = started(&desk);
        app.sign_in(false, &|_| Ok(())).unwrap();
        *desk.vault.unreadable.lock().unwrap() = Some(why);
        desk.at(HOUR - 250);
        let turn = std::fs::File::create(desk.folder.path().join("chatgpt.lock")).unwrap();
        turn.lock().unwrap(); // both calls begin before the first one has its answer
        std::thread::scope(|scope| {
            let calls: Vec<_> = (0..2).map(|_| scope.spawn(|| app.access(0).map(|access| access.token))).collect();
            std::thread::sleep(std::time::Duration::from_millis(100));
            turn.unlock().unwrap();
            calls.into_iter().for_each(|call| assert_eq!(call.join().unwrap(), Ok("access-1".into()), "{why}"));
        });
        assert_eq!(app.access(0).unwrap().token, "access-1", "{why}");
        desk.at(HOUR - 119);
        assert_eq!(code(app.access(0)), why);
    }
}

#[test]
fn a_token_that_openai_refused_is_not_given_to_the_next_task() {
    let desk = Desk::new([Some(signed_in(json!(true)))]).on_a_mac();
    let (_, app) = started(&desk);
    app.sign_in(false, &|_| Ok(())).unwrap();
    desk.at(HOUR - 250);
    let refuse = || *desk.vault.refuses_after.lock().unwrap() = Some(0);
    refuse();
    let old = app.access(0).unwrap();
    assert_eq!(code(app.access(old.expires_at)), "core.chatgpt.keychainRefused", "told without another question");
    desk.vault.written.lock().unwrap().clear();
    *desk.helper.answers.lock().unwrap() = VecDeque::from([renewed(2)]);
    assert_eq!(app.access(0).unwrap().token, "access-2", "the person is asked at once");
}

#[test]
fn a_token_that_ran_out_while_openai_was_asked_is_not_given() {
    let desk = Desk::signed_in([failed("chatgpt.unreached", false)]);
    let ticks = AtomicU64::new(0);
    let app = Plan::new(desk.vault.clone(), desk.helper.clone(), desk.folder.path().join("chatgpt.lock"), move || {
        NOW + HOUR - if ticks.fetch_add(1, Ordering::SeqCst) < 2 { 121 } else { 1 } // the failed renewal took two minutes
    });
    assert_eq!(code(app.access(0)), "chatgpt.unreached");
}

#[test]
fn a_locked_keychain_is_read_again_and_a_found_key_is_not() {
    let desk = Desk::signed_in([]);
    let (known, app) = started(&desk);
    desk.vault.breaks("read");
    app.status(false).unwrap_err();
    desk.vault.broken.lock().unwrap().clear();
    assert!(app.status(false).unwrap().signed_in, "unlocked meanwhile");
    assert_eq!(known.look_up("OPENAI_API_KEY"), None);
    known.write("OPENAI_API_KEY", "sk-1").unwrap();
    reads(&desk);
    assert_eq!((known.look_up("OPENAI_API_KEY").as_deref(), reads(&desk)), (Some("sk-1"), 0));
    known.forget();
    assert_eq!((known.look_up("OPENAI_API_KEY").is_some(), reads(&desk)), (true, 0), "the sign-in alone is forgotten");
    desk.vault.entries.lock().unwrap().remove("OPENAI_API_KEY");
    known.look_for_keys_again();
    assert_eq!(known.look_up("OPENAI_API_KEY"), None, "removed in the keychain itself");
}

/// The old token ends in the middle of a task, and the person has refused the question already.
#[test]
fn a_task_asks_the_person_once_and_ends_with_the_reason_when_its_token_does() {
    let desk = Desk::new([Some(signed_in(json!(true))), renewed(2)]).on_a_mac();
    let (_, app) = started(&desk);
    app.sign_in(false, &|_| Ok(())).unwrap();
    *desk.vault.unreadable.lock().unwrap() = Some("core.chatgpt.keychainRefused");
    reads(&desk);
    for left in [299, 200, 120] {
        desk.at(HOUR - left);
        assert_eq!(app.access(0).unwrap().token, "access-1", "{left}");
    }
    desk.at(HOUR - 119);
    assert_eq!((code(app.access(0)), reads(&desk)), ("core.chatgpt.keychainRefused".into(), 1), "one question for the whole task");
    *desk.vault.unreadable.lock().unwrap() = None;
    assert_eq!(app.access(0).unwrap().token, "access-2", "the next task asks");
}

#[test]
fn a_new_task_asks_again_although_the_old_token_still_helps() {
    let desk = Desk::new([Some(signed_in(json!(true))), renewed(2)]).on_a_mac();
    let (_, app) = started(&desk);
    app.sign_in(false, &|_| Ok(())).unwrap();
    *desk.vault.refuses_after.lock().unwrap() = Some(0);
    desk.at(HOUR - 299);
    assert_eq!((app.access(0).unwrap().token.as_str(), app.access(0).unwrap().token.as_str()), ("access-1", "access-1"));
    assert!(!app.task_begins());
    assert_eq!(app.access(0).unwrap().token, "access-2");
}

/// `--doctor --ping` with the sign-in of `desk`, in a folder without a bridge.
fn checked(desk: &Desk) -> Vec<doctor::Line> {
    let settings = Settings::default();
    let vault = ServerVault { vault: &*desk.vault, settings: &settings, shell: &|_| None, address: None };
    let model = ModelRef { provider: "chatgpt".into(), model: "m".into() };
    doctor::last_checks(desk.folder.path(), &model, None, &vault, &desk.app(), doctor::Options { ping: true, json: false }, false)
}

#[test]
fn the_setup_check_keeps_a_sign_in_that_it_renewed() {
    let desk = Desk::new([Some(signed_in(json!(true))), renewed(2)]).on_a_mac();
    desk.app().sign_in(false, &|_| Ok(())).unwrap();
    *desk.vault.refuses_after.lock().unwrap() = Some(1); // the first write is allowed, and the one with the new token is not
    let checks = checked(desk.at(HOUR));
    assert!(checks.iter().any(|line| line.name == "model_key" && line.status == doctor::Status::Ok));
    assert_eq!((desk.asked(), desk.record()["refresh"].as_str()), (vec!["sign_in".into(), "renew".into()], Some("refresh-2")));
}

#[test]
fn the_setup_check_says_when_a_sign_in_that_it_renewed_is_lost() {
    let desk = Desk::new([Some(signed_in(json!(true))), renewed(2)]).on_a_mac();
    desk.app().sign_in(false, &|_| Ok(())).unwrap();
    *desk.vault.breaks_after.lock().unwrap() = Some((1, "write OPENSKYDIVE_CHATGPT"));
    let checks = checked(desk.at(HOUR));
    let about: Vec<_> = checks.iter().filter(|line| line.name == "model_key").collect();
    let [line] = about[..] else { panic!("{} lines are about the plan", about.len()) };
    assert!(line.status == doctor::Status::Missing && line.text.english().contains("could not save it"), "{}", line.text);
}

#[test]
fn an_app_that_ends_keeps_its_own_renewal_however_long_openai_takes_and_begins_none() {
    let desk = Desk::signed_in([renewed(2)]);
    let moment = std::time::Duration::from_millis(100);
    *desk.helper.renews_in.lock().unwrap() = 6 * moment;
    desk.at(HOUR);
    let app = Arc::new(desk.app());
    let renewing = std::thread::spawn({ let app = app.clone(); move || app.access(0).map(|access| access.token) });
    while desk.asked().is_empty() {
        std::thread::yield_now();
    }
    app.settle(moment).unwrap();
    assert_eq!(desk.record()["refresh"], "refresh-2", "the process ends here");
    assert_eq!(renewing.join().unwrap(), Ok("access-2".into()));
    desk.at(2 * HOUR);
    assert_eq!((code(app.access(0)), desk.asked().len()), ("core.chatgpt.noAnswer".into(), 1));
}

#[test]
fn a_copy_of_the_app_gives_no_token_after_a_sign_out_in_another_one() {
    for mac in [true, false] {
        let desk = Desk::new([Some(signed_in(json!(true))), Some(json!({ "revoked": true })), Some(signed_in(json!(true)))]);
        let desk = if mac { desk.on_a_mac() } else { desk };
        let ((_, one), (known, other)) = (started(&desk), started(&desk));
        assert!(!other.status(false).unwrap().signed_in);
        one.sign_in(false, &|_| Ok(())).unwrap();
        assert_eq!((other.status(false).unwrap().signed_in, other.access(0).unwrap().token.as_str()), (true, "access-1"));
        one.sign_out(&|| ()).unwrap();
        assert_eq!((code(other.access(0)), other.status(false).unwrap().signed_in), ("core.chatgpt.signedOut".into(), false));
        assert!(!known.look_up("OPENSKYDIVE_CHATGPT").unwrap().contains("access-1"));
        assert_eq!([other.changed_elsewhere(), other.changed_elsewhere(), one.changed_elsewhere()], [true, false, false], "told once");
        other.sign_in(false, &|_| Ok(())).unwrap();
        assert_eq!(one.access(0).unwrap().token, "access-1");
    }
}

/// Another program takes the lock again and again, for a moment each time.
#[test]
fn an_app_that_ends_saves_its_sign_in_although_the_lock_is_taken_now_and_then() {
    for round in 0..12 {
        let desk = Desk::new([Some(signed_in(json!(true))), renewed(2)]).on_a_mac();
        let (_, app) = started(&desk);
        app.sign_in(false, &|_| Ok(())).unwrap();
        *desk.vault.refuses_after.lock().unwrap() = Some(1);
        assert_eq!(desk.at(HOUR).now.load(Ordering::SeqCst), NOW + HOUR);
        assert_eq!((app.access(0).unwrap().token.as_str(), desk.record()["refresh"].as_str()), ("access-2", Some("refresh-1")));
        let (other, over) = (std::fs::File::open(desk.folder.path().join("chatgpt.lock")).unwrap(), AtomicU64::new(0));
        std::thread::scope(|scope| {
            scope.spawn(|| while over.load(Ordering::SeqCst) == 0 {
                other.lock().unwrap();
                other.unlock().unwrap();
            });
            let saved = app.settle(std::time::Duration::from_secs(5));
            over.store(1, Ordering::SeqCst);
            assert_eq!((saved, desk.record()["refresh"].as_str()), (Ok(()), Some("refresh-2")), "round {round}");
        });
    }
}

#[test]
fn a_mark_that_is_gone_or_cannot_be_read_costs_no_sign_in_that_is_not_saved_yet() {
    for gone in [true, false] {
        let desk = Desk::new([Some(signed_in(json!(true))), renewed(2)]).on_a_mac();
        let (_, app) = started(&desk);
        app.sign_in(false, &|_| Ok(())).unwrap();
        *desk.vault.refuses_after.lock().unwrap() = Some(1);
        assert_eq!((app.access(desk.at(HOUR).now.load(Ordering::SeqCst)).unwrap().token.as_str(), desk.record()["refresh"].as_str()), ("access-2", Some("refresh-1")));
        let mark = desk.folder.path().join("chatgpt.mark");
        std::fs::remove_file(&mark).unwrap();
        if !gone {
            std::fs::create_dir(&mark).unwrap(); // reading it fails
        }
        assert_eq!(app.changed_elsewhere(), gone);
        assert_eq!((app.settle(std::time::Duration::from_secs(5)), desk.record()["refresh"].as_str()), (Ok(()), Some("refresh-2")));
    }
}

#[test]
fn a_sign_out_in_another_copy_counts_over_what_could_not_be_saved() {
    let desk = Desk::new([Some(signed_in(json!(true))), renewed(2), Some(json!({ "revoked": true }))]).on_a_mac();
    let (_, app) = started(&desk);
    app.sign_in(false, &|_| Ok(())).unwrap();
    *desk.vault.refuses_after.lock().unwrap() = Some(1);
    app.access(desk.at(HOUR).now.load(Ordering::SeqCst)).unwrap();
    desk.app().sign_out(&|| ()).unwrap();
    assert!(!app.status(false).unwrap().signed_in);
    assert_eq!((app.settle(std::time::Duration::ZERO), desk.record()["refresh"].as_str()), (Ok(()), None));
}

/// Settings comes to the front while this copy saves a sign-in of its own.
#[test]
fn a_copy_never_takes_its_own_sign_in_for_another_ones() {
    let desk = Desk::new((0..60).map(|_| Some(signed_in(json!(true))))).on_a_mac();
    let (app, over) = (desk.app(), AtomicU64::new(0));
    std::thread::scope(|scope| {
        let looking = scope.spawn(|| {
            let mut told = 0;
            while over.load(Ordering::SeqCst) == 0 {
                told += u32::from(app.changed_elsewhere());
                std::thread::sleep(std::time::Duration::from_micros(50)); // the sign-in needs its turn
            }
            told
        });
        let kept = (0..60).filter(|_| app.sign_in(false, &|_| Ok(())) == Ok(true)).count();
        over.store(1, Ordering::SeqCst);
        assert_eq!((kept, looking.join().unwrap()), (60, 0));
    });
}
