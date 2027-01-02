//! What a person has chosen. Stored as one JSON file; no file means defaults, and what cannot be read in it counts as
//! the private choice (`Settings::careful`).

use std::collections::BTreeMap;
use std::fs;
use std::io::{self, Seek, Write};
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};

use crate::brain::Brain;
use crate::language::{language_or_auto, Language};
use crate::model_ref::ModelRef;
use crate::providers::{self, ADDRESS_VARIABLE, SERVER_VARIABLE};
use crate::said::Said;
use crate::update::Version;

/// How the overlay runs a task. Background is Act that leaves the app where it is.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "lowercase")]
pub enum OverlayMode {
    #[default]
    Act,
    Background,
    Dry,
    Guide,
}

/// What decides desktop tasks: the configured `model`, or a realtime brain in its seat.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
pub enum TaskModel {
    #[default]
    #[serde(rename = "configured")]
    Configured,
    #[serde(rename = "qwen-omni")]
    QwenOmni,
    /// "Streaming" in Settings.
    #[serde(rename = "gemini-live")]
    GeminiLive,
}

impl TaskModel {
    pub fn brain(self) -> Option<Brain> {
        match self {
            TaskModel::Configured => None,
            TaskModel::QwenOmni => Some(Brain::QwenOmni),
            TaskModel::GeminiLive => Some(Brain::GeminiLive),
        }
    }
}

/// How the person talks: dictation, or cloud voice through one provider. Picking a provider is also the consent to
/// use its key for voice. Gemini then starts with the bar (`voice_setup::on_open`); the others wait for their switch.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum VoiceSource {
    Dictation,
    Gemini,
    OpenAi,
    OpenRouter,
    Qwen,
    /// OpenAI's conversation preview. It asks before each session, so it never starts with the bar.
    #[serde(rename = "gpt-live")]
    GptLive,
    /// Speech becomes text here, and a chat server of the person's own gets it.
    #[serde(rename = "asr-chat")]
    AsrChat,
}

impl VoiceSource {
    /// The bridge's name for it, which the settings file uses too.
    pub fn id(self) -> &'static str {
        match self {
            VoiceSource::Dictation => "dictation",
            VoiceSource::Gemini => "gemini",
            VoiceSource::OpenAi => "openai",
            VoiceSource::OpenRouter => "openrouter",
            VoiceSource::Qwen => "qwen",
            VoiceSource::GptLive => "gpt-live",
            VoiceSource::AsrChat => "asr-chat",
        }
    }
}

/// The Model Studio regions the bridge knows a price for (`live_qwen.PRICES`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum QwenRegion {
    #[serde(rename = "cn-beijing")]
    Beijing,
    #[serde(rename = "ap-southeast-1")]
    Singapore,
}

impl QwenRegion {
    fn id(self) -> &'static str {
        match self {
            QwenRegion::Beijing => "cn-beijing",
            QwenRegion::Singapore => "ap-southeast-1",
        }
    }
}

/// The person's Model Studio workspace. Its two values go together: a region from here never meets the shell's id.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct QwenWorkspace {
    pub region: QwenRegion,
    pub id: String,
}

impl QwenWorkspace {
    /// The id becomes part of a host name, so it takes what the bridge takes there (`live_qwen.endpoint`).
    pub fn check(&self) -> Result<(), Said> {
        let inner = |byte: u8| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-';
        let valid = (2..=63).contains(&self.id.len()) && self.id.bytes().all(inner) && !self.id.starts_with('-') && !self.id.ends_with('-');
        valid.then_some(()).ok_or_else(|| said!("core.settings.workspaceId"))
    }
}

/// The pictures a cloud voice gets with each sentence: the task's window, and the screen while no task runs.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct VoicePictures {
    pub task: bool,
    pub idle: bool,
}

/// Interface only: what the windows, the menus and the questions are in. Speech recognition and task replies keep their own
/// language. Versions up to 0.4.0 wrote `en` into the file with any choice, so an `en` there may never have been picked; it
/// stays, as nothing tells it from a picked one.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
pub enum UiLanguage {
    #[serde(rename = "en")]
    English,
    #[serde(rename = "zh-CN")]
    SimplifiedChinese,
    /// None picked. Also for a tag from a newer version.
    #[default]
    #[serde(rename = "system", other)]
    System,
}

/// A model the person connected. A custom server's model has its address, and none for the one in the shell's variable.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SavedModel {
    #[serde(flatten)]
    pub model: ModelRef,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub address: Option<String>,
}

impl SavedModel {
    fn in_use(settings: &Settings) -> Self {
        let custom = providers::required_variable(&settings.model.provider) == Some(ADDRESS_VARIABLE);
        Self { model: settings.model.clone(), address: settings.custom_address.clone().filter(|_| custom) }
    }
}

const UNNAMED_ENTRY: &str = "unnamedEntryAddress";
const LAST_VERSION: &str = "lastVersion";
/// What a person's use leaves beside the settings. On a Mac v0.3.2 writes the settings only once one is changed.
const LEFT_BY_USE: [&str; 3] = ["history.jsonl", "bar-spot.json", "mascot-spot.json"];

/// The oldest saved model goes when one more is connected.
const MAX_SAVED_MODELS: usize = 20;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(default, rename_all = "camelCase")]
pub struct Settings {
    pub ui_language: UiLanguage,
    pub model: ModelRef,
    /// The models the person connected, the newest last, to switch between; Demo is never one (`with_model_listed`).
    #[serde(deserialize_with = "known_models")]
    pub saved_models: Vec<SavedModel>,
    /// The Custom provider's server; none until one is entered. Kept while another provider is in use.
    pub custom_address: Option<String>,
    /// The custom server that the keychain entry without an address was saved for, empty where nothing says it
    /// (`FileStore::note_unnamed_entry`). Without it, the entry is used for no server.
    pub unnamed_entry_address: Option<String>,
    /// Where the servers that need no key run, by provider id; a provider without an entry uses its listed address.
    #[serde(deserialize_with = "known_addresses")]
    pub server_addresses: BTreeMap<String, String>,
    /// The workspace Qwen is reached in; none until one is entered, and then the shell's variables decide.
    #[serde(deserialize_with = "known_or_default")]
    pub qwen_workspace: Option<QwenWorkspace>,
    /// Off (`Configured`) until the person picks a brain here; never in effect in Private mode (`brain`).
    #[serde(deserialize_with = "known_or_default")]
    pub task_model: TaskModel,
    pub show_mascot: bool,
    /// The mode the person last picked in the overlay, which starts in it.
    #[serde(deserialize_with = "known_or_default")]
    pub mode: OverlayMode,
    pub mic_on: bool,
    /// Dictation listens again after each task of the person's.
    pub keep_listening: bool,
    /// The final answer and each question are spoken with this computer's own voice. Off by default; the overlay
    /// reads it, and stays silent in Private mode.
    pub speak_answers: bool,
    /// Safe mode: ask before each step that sends, deletes or pays. Off is Normal mode, the default, which does what the
    /// person said without asking, commands included, except deleting for good and paying what they did not name.
    pub confirm_risky: bool,
    /// Ask before every step that clicks or types, not only the ones that look risky.
    pub confirm_all: bool,
    /// Pause before a click or keystroke when you have just used the mouse or keyboard.
    pub pause_on_input: bool,
    /// A spoken yes or no through Qwen cloud voice may answer the question on screen, as its buttons do. On by default
    /// (and in files from before it), so voice does not send the person to the mouse; it can be turned off. The overlay
    /// reads it, and gives it to the bridge when cloud voice is turned on.
    pub voice_approvals: bool,
    /// The voice the person picked; none until they do, and then their keys decide (`voice_setup::in_use`).
    #[serde(deserialize_with = "picked_voice")]
    pub voice_source: Option<VoiceSource>,
    /// Local ASR + Chat only. The matching key lives in the system keychain.
    #[serde(deserialize_with = "known_or_default")]
    pub voice_chat_address: Option<String>,
    #[serde(deserialize_with = "known_or_default")]
    pub voice_chat_model: Option<String>,
    /// Where the person left cloud voice's switch, for the voice in use; none until they click it.
    pub voice_on: Option<bool>,
    /// The picture boxes the person ticked, for each provider.
    #[serde(deserialize_with = "known_or_default")]
    pub voice_pictures: BTreeMap<VoiceSource, VoicePictures>,
    /// "My language": the language the person speaks and writes in. Automatic (the default) lets each model guess.
    #[serde(deserialize_with = "language_or_auto")]
    pub language: Language,
    /// Windows only. Send input directly to supported app controls.
    pub background_input: bool,
    /// Private mode: the agent sees and uses only `private_app`, and nothing is written to History.
    pub private_mode: bool,
    /// The app Private mode shares, as computer-use names it; none until the person picks one.
    pub private_app: Option<String>,
    pub keep_history: bool,
    pub mcp_enabled: bool,
    /// Only the shortcuts a person changed; the rest come from the platform defaults.
    pub shortcuts: BTreeMap<String, String>,
    /// Draw each button's shortcut on it in the overlay.
    pub show_shortcut_hints: bool,
    /// Ask GitHub once a day whether a newer release exists.
    pub check_updates: bool,
    /// Whether the setup window was shown. On Windows and Linux it opens once even when nothing is missing.
    pub setup_seen: bool,
    /// The version that last started (`FileStore::note_version`), for the notice after an update.
    pub last_version: Option<String>,
}

/// A choice this version does not know (a file from a newer one) reads as the default, and the rest of the
/// file is kept: it never resets the other settings, Private mode among them.
fn known_or_default<'de, D, T>(deserializer: D) -> Result<T, D::Error>
where
    D: serde::Deserializer<'de>,
    T: serde::de::DeserializeOwned + Default,
{
    let value = serde_json::Value::deserialize(deserializer)?;
    Ok(serde_json::from_value(value).unwrap_or_default())
}

/// Like `known_or_default`, entry by entry: one that cannot be read is left out, and the others stay.
fn known_models<'de, D>(deserializer: D) -> Result<Vec<SavedModel>, D::Error>
where
    D: serde::Deserializer<'de>,
{
    let read: Vec<serde_json::Value> = known_or_default(deserializer)?;
    Ok(read.into_iter().filter_map(|model| serde_json::from_value(model).ok()).collect())
}

/// Like `known_models`, for the addresses.
fn known_addresses<'de, D>(deserializer: D) -> Result<BTreeMap<String, String>, D::Error>
where
    D: serde::Deserializer<'de>,
{
    let read: BTreeMap<String, serde_json::Value> = known_or_default(deserializer)?;
    Ok(read.into_iter().filter_map(|(id, address)| Some((id, address.as_str()?.to_string()))).collect())
}

/// A voice only a newer version knows was still picked by the person: it reads as dictation, never as no pick.
fn picked_voice<'de, D>(deserializer: D) -> Result<Option<VoiceSource>, D::Error>
where
    D: serde::Deserializer<'de>,
{
    let value = Option::<serde_json::Value>::deserialize(deserializer)?;
    Ok(value.map(|picked| serde_json::from_value(picked).unwrap_or(VoiceSource::Dictation)))
}

pub trait SettingsStore: Send + Sync {
    fn load(&self) -> Settings;
    fn save(&self, settings: &Settings) -> io::Result<()>;
}

/// Where a file that could not be read is copied before a save replaces it.
const UNREADABLE_COPY: &str = "settings-unreadable.json";

pub struct FileStore {
    path: PathBuf,
    known: Mutex<Known>,
}

/// What the app remembers of the file while it runs.
#[derive(Default)]
struct Known {
    /// The choices last read from the file or saved to it, or the defaults without one; and the file as it was then.
    good: Option<Settings>,
    bytes: Vec<u8>,
    /// The choices in use while the file cannot be read.
    instead: Option<Settings>,
    /// Whether the file was wrong since the last save.
    was_wrong: bool,
    /// Where the file was wrong, until the person is told.
    untold: Option<Said>,
}

enum Parsed {
    Whole(Settings),
    /// `readable`: what is left of the file, and careful choices for the rest.
    Damaged { readable: Settings, place: Said },
}

impl FileStore {
    pub fn new(path: PathBuf) -> Self {
        Self { path, known: Mutex::default() }
    }
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            model: ModelRef {
                provider: "openrouter".into(),
                model: "qwen/qwen4-35b-a3b".into(),
            },
            saved_models: Vec::new(),
            custom_address: None,
            unnamed_entry_address: None,
            server_addresses: BTreeMap::new(),
            qwen_workspace: None,
            task_model: TaskModel::default(),
            show_mascot: true,
            mode: OverlayMode::default(),
            mic_on: true,
            keep_listening: false,
            speak_answers: false,
            confirm_risky: false,
            confirm_all: false,
            pause_on_input: true,
            voice_approvals: true,
            voice_source: None,
            voice_chat_address: None,
            voice_chat_model: None,
            voice_on: None,
            voice_pictures: BTreeMap::new(),
            language: Language::Auto,
            ui_language: UiLanguage::System,
            background_input: false,
            private_mode: false,
            private_app: None,
            keep_history: true,
            mcp_enabled: false,
            shortcuts: BTreeMap::new(),
            show_shortcut_hints: true,
            check_updates: true,
            setup_seen: false,
            last_version: None,
        }
    }
}

impl Settings {
    /// What stands in for choices that cannot be read: nothing is shared, heard, kept or sent, and every step is asked
    /// about, until the person chooses again.
    fn careful() -> Self {
        Self {
            private_mode: true,
            private_app: None,
            confirm_risky: true,
            confirm_all: true,
            pause_on_input: true,
            keep_history: false,
            mic_on: false,
            voice_approvals: false,
            voice_source: Some(VoiceSource::Dictation),
            check_updates: false,
            ..Self::default()
        }
    }

    /// The one app the agent may see, while Private mode is on; empty when none is picked, which shares nothing.
    pub fn shared_app(&self) -> Option<&str> {
        self.private_mode.then(|| self.private_app.as_deref().unwrap_or(""))
    }

    /// The address the bridge is given. A custom server has the one entered in Settings, or else the shell's variable.
    /// A server that needs no key has the one entered here. Without one the variable is given empty, for the listed
    /// address: the bridge would otherwise take what the app was started with.
    pub fn address_env(&self, shell: &dyn Fn(&str) -> Option<String>) -> Option<(String, String)> {
        let (variable, address) = match providers::required_variable(&self.model.provider) {
            Some(ADDRESS_VARIABLE) => (ADDRESS_VARIABLE, self.custom_address.clone().or_else(|| shell(ADDRESS_VARIABLE))?),
            None if self.model.provider == crate::chatgpt::PROVIDER => return None,
            None => (SERVER_VARIABLE, self.server_addresses.get(&self.model.provider).cloned().unwrap_or_default()),
            Some(_) => return None,
        };
        Some((variable.into(), address))
    }

    /// A variable's value: from the saved Qwen workspace for the two that name it, or else what `lookup` finds.
    pub fn variable(&self, name: &str, lookup: &dyn Fn(&str) -> Option<String>) -> Option<String> {
        match (&self.qwen_workspace, name) {
            (Some(workspace), "DASHSCOPE_REGION") => Some(workspace.region.id().into()),
            (Some(workspace), "DASHSCOPE_WORKSPACE_ID") => Some(workspace.id.clone()),
            _ => lookup(name),
        }
    }

    /// Why these settings cannot be saved over `before`, in words for the person.
    pub fn check_since(&self, before: &Settings) -> Result<(), Said> {
        match &self.qwen_workspace {
            Some(workspace) if self.qwen_workspace != before.qwen_workspace => workspace.check(),
            _ => Ok(()),
        }
    }

    /// The brain that decides the next task: the one chosen here, and none in Private mode.
    pub fn brain(&self) -> Option<Brain> {
        self.task_model.brain().filter(|_| !self.private_mode)
    }

    /// These settings as a window saves them, without what windows never change: it may have read them before setup was
    /// shown, before Private mode forgot the voice choices, or before the person picked another mode in the overlay.
    pub fn from_window(self, before: &Settings) -> Self {
        Self {
            setup_seen: self.setup_seen || before.setup_seen,
            mode: before.mode,
            voice_on: before.voice_on,
            voice_chat_address: before.voice_chat_address.clone(),
            voice_chat_model: before.voice_chat_model.clone(),
            voice_pictures: before.voice_pictures.clone(),
            last_version: before.last_version.clone(),
            ..self
        }
    }

    /// These settings with the model in use among the saved ones, and the one used before it where the file is from before
    /// the list. Only a model that is `ready` is added: the suggestion of a new installation was never connected.
    pub fn with_model_listed(mut self, before: &Settings, ready: impl Fn(&Settings) -> bool) -> Self {
        let now = self.clone();
        let replaced = before.saved_models.is_empty() && SavedModel::in_use(before) != SavedModel::in_use(&now);
        for each in [replaced.then_some(before), Some(&now)].into_iter().flatten() {
            let entry = SavedModel::in_use(each);
            if !each.model.is_demo() && !self.saved_models.contains(&entry) && ready(each) {
                self.saved_models.push(entry);
            }
        }
        let extra = self.saved_models.len().saturating_sub(MAX_SAVED_MODELS);
        self.saved_models.drain(..extra);
        self
    }

    /// These settings with the owner of the keychain entry without an address as it was. Where none was noted before the
    /// address changes, it is nobody's.
    pub fn with_unnamed_key_kept(self, before: &Settings) -> Self {
        let moved = self.custom_address != before.custom_address;
        let unnamed_entry_address = before.unnamed_entry_address.clone().or_else(|| moved.then(String::new));
        Self { unnamed_entry_address, ..self }
    }

    /// Where a custom server is: at `given`, or the one in use when none is given. Empty text stands for the address in the
    /// shell's variable, and is the answer when there is none.
    pub fn server_address(&self, given: Option<&str>, shell: &dyn Fn(&str) -> Option<String>) -> String {
        let entered = given.or(self.custom_address.as_deref()).filter(|address| !address.is_empty());
        entered.map(String::from).or_else(|| shell(ADDRESS_VARIABLE)).unwrap_or_default()
    }

    /// Whether the keychain entry without an address was saved for this server.
    pub fn has_unnamed_entry(&self, address: &str) -> bool {
        !address.is_empty() && self.unnamed_entry_address.as_deref() == Some(address)
    }

    /// These settings without the voice choices that end with a change from `before`: Private mode forgets the pictures
    /// and a switch left on, and the switch was for the voice picked then.
    pub fn with_voice_consent_since(mut self, before: &Settings) -> Self {
        if self.private_mode {
            self.voice_pictures.clear();
            self.voice_on = self.voice_on.filter(|on| !on);
        }
        if self.cloud_voice() != before.cloud_voice() {
            self.voice_on = None;
        }
        self
    }

    /// The voice the switch is for: with none picked, only Gemini can be in use.
    fn cloud_voice(&self) -> VoiceSource {
        self.voice_source.unwrap_or(VoiceSource::Gemini)
    }

    /// Cloud voice as the person left its switch: on with `source`, or off. A voice that is not the saved one is
    /// refused: another one would start with the bar.
    pub fn with_voice_on(self, source: Option<VoiceSource>) -> Result<Self, Said> {
        if source.is_some_and(|on| on != self.cloud_voice()) {
            return Err(said!("core.settings.anotherVoice"));
        }
        Ok(Settings { voice_on: Some(source.is_some()), ..self })
    }

    pub fn switches_mascot(&self, after: &Settings) -> bool {
        self.show_mascot != after.show_mascot
    }

    /// Whether an agent that was started with this shared app, or with none and so all of them, sees no more than these
    /// settings allow.
    pub fn allows(&self, started_with: Option<&str>) -> bool {
        self.shared_app().is_none() || self.shared_app() == started_with
    }

    /// Whether going to `after` needs a new bridge, which reads these settings only when it starts. A bridge running
    /// a task is replaced once the task ends, so a change applies from the next task.
    pub fn restarts_bridge(&self, after: &Settings) -> bool {
        let reached = |now: &Settings| (now.model.clone(), now.custom_address.clone(), now.server_addresses.clone(), now.qwen_workspace.clone());
        reached(self) != reached(after)
            || (self.brain(), self.voice_source) != (after.brain(), after.voice_source)
            || (after.voice_source == Some(VoiceSource::AsrChat)
                && (self.voice_chat_address != after.voice_chat_address || self.voice_chat_model != after.voice_chat_model))
            || self.confirm_risky != after.confirm_risky
            || self.confirm_all != after.confirm_all
            || self.pause_on_input != after.pause_on_input
            || (cfg!(windows) && self.background_input != after.background_input)
            || self.shared_app() != after.shared_app()
    }
}

/// The settings the bar shows and the agent works with. The file can be ahead of them after an edit by hand.
pub struct InForce(Mutex<Settings>);

impl InForce {
    pub fn new(settings: Settings) -> Self {
        Self(Mutex::new(settings))
    }

    pub fn get(&self) -> Settings {
        self.0.lock().unwrap().clone()
    }

    /// Puts these in force and returns those before.
    pub fn replace(&self, settings: &Settings) -> Settings {
        std::mem::replace(&mut *self.0.lock().unwrap(), settings.clone())
    }

    pub fn is_behind(&self, file: &Settings) -> bool {
        *self.0.lock().unwrap() != *file
    }

    /// Whether Private mode is on for the person: in force, or in a file edited by hand that is not in force yet.
    pub fn is_private(&self, file: &Settings) -> bool {
        self.0.lock().unwrap().private_mode || file.private_mode
    }

    pub fn hides_history(&self, file: &Settings) -> bool {
        !file.keep_history || self.is_private(file)
    }
}

/// The key of the old "Work in the background" switch, now the overlay's Background mode.
const OLD_WORK_IN_BACKGROUND: &str = "workInBackground";

type Fields = serde_json::Map<String, serde_json::Value>;

/// The file's JSON without the byte order mark some editors put first.
fn json_in(bytes: &[u8]) -> &[u8] {
    bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(bytes)
}

/// The settings in a file, or what is left of them and where the file is wrong when it cannot be read in full. The
/// values that can be read are kept, and Private mode then shares nothing, so no task starts before the person has looked.
fn parse(bytes: &[u8]) -> Parsed {
    let json = json_in(bytes);
    // Only the place: the parser's own words can quote the file.
    let place = |error: serde_json::Error| said!("core.unread.place", line = error.line(), column = error.column());
    let fields = match serde_json::from_slice::<Fields>(json) {
        Ok(fields) => fields,
        Err(error) => return Parsed::Damaged { readable: Settings::careful(), place: place(error) },
    };
    match serde_json::from_slice(json) {
        Ok(settings) => Parsed::Whole(settings),
        Err(error) => {
            let kept = readable_values(fields).unwrap_or_else(Settings::careful);
            let readable = Settings { private_mode: true, private_app: None, ..kept };
            Parsed::Damaged { readable, place: place(error) }
        }
    }
}

/// The settings with the careful choice for each value that cannot be read.
fn readable_values(mut fields: Fields) -> Option<Settings> {
    let careful = serde_json::to_value(Settings::careful()).ok()?;
    for (name, value) in &mut fields {
        let alone = Fields::from_iter([(name.clone(), value.clone())]);
        if serde_json::from_value::<Settings>(alone.into()).is_err() {
            value.clone_from(careful.get(name)?);
        }
    }
    serde_json::from_value(fields.into()).ok()
}

/// The file a path leads to through its links, which may not be there yet. It follows as many links as the systems do; a
/// longer chain or a circle then fails as it is opened.
fn behind_links(path: &Path) -> PathBuf {
    let next = |link: &PathBuf| Some(link.with_file_name("").join(fs::read_link(link).ok()?));
    std::iter::successors(Some(path.to_path_buf()), next).take(40).last().unwrap_or_else(|| path.into())
}

/// Puts these bytes in the file's place in one step: when they cannot all be written, the earlier file stays. The file
/// gets the access rights of `like`, where that exists.
fn replace(path: &Path, bytes: &[u8], like: &Path) -> io::Result<()> {
    #[cfg(windows)]
    for delay in [20, 50, 100, 200] {
        match replace_once(path, bytes, like) {
            Err(error) if matches!(error.raw_os_error(), Some(32 | 33)) => {
                std::thread::sleep(std::time::Duration::from_millis(delay));
            }
            result => return result,
        }
    }
    replace_once(path, bytes, like)
}

fn replace_once(path: &Path, bytes: &[u8], like: &Path) -> io::Result<()> {
    let target = behind_links(path);
    let beside = target.with_extension(format!("{}.tmp", crate::remote::new_token()));
    let replaced = write_beside(&beside, bytes, like).and_then(|()| fs::rename(&beside, &target));
    let Err(error) = replaced else { return Ok(()) };
    let _ = fs::remove_file(&beside);
    match error.kind() {
        // The folder takes no new file, or the file is a mount of its own: it can still be written itself.
        io::ErrorKind::PermissionDenied | io::ErrorKind::ReadOnlyFilesystem | io::ErrorKind::ResourceBusy => {
            write_in_place(&target, bytes).map_err(|_| error)
        }
        _ => Err(error),
    }
}

/// A file's access rights; none without a file. One made read-only is an error, since a rename would replace it too.
fn access_to(path: &Path) -> io::Result<Option<fs::Permissions>> {
    match fs::OpenOptions::new().write(true).open(path) {
        Ok(file) => Ok(Some(file.metadata()?.permissions())),
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(error) => Err(error),
    }
}

fn write_beside(beside: &Path, bytes: &[u8], like: &Path) -> io::Result<()> {
    let access = access_to(like)?;
    let mut options = fs::OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    if access.is_some() {
        std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    }
    let mut file = options.open(beside)?;
    if let Some(access) = access {
        fs::set_permissions(beside, access)?;
    }
    file.write_all(bytes)?;
    file.sync_all()
}

/// Writes over a file that is there; when that fails, its earlier bytes go back into the room they had.
fn write_in_place(target: &Path, bytes: &[u8]) -> io::Result<()> {
    let earlier = fs::read(target)?;
    let mut file = fs::OpenOptions::new().write(true).open(target)?;
    let mut put = |bytes: &[u8]| {
        file.rewind()?;
        file.write_all(bytes)?;
        file.set_len(bytes.len() as u64)?;
        file.sync_all()
    };
    put(bytes).inspect_err(|_| {
        let _ = put(&earlier);
    })
}

impl FileStore {
    /// Where the file is wrong, while the person was not told.
    pub fn problem(&self) -> Option<Said> {
        self.known.lock().unwrap().untold.clone()
    }

    /// What to tell the person about the file, once for each time it goes wrong, true as it is asked for.
    pub fn untold_problem(&self) -> Option<Said> {
        self.load();
        let mut known = self.known.lock().unwrap();
        let place = known.untold.take()?;
        let unread = said!("core.unread.file", place = place);
        if known.instead.is_none() {
            return Some(said!("core.unread.replaced", unread = unread, copy = UNREADABLE_COPY));
        }
        let used = match known.good {
            Some(_) => said!("core.unread.goesOn"),
            None => said!("core.unread.careful"),
        };
        Some(match fs::read(&self.path).and_then(|bytes| self.keep_copy(&bytes)) {
            Ok(()) => said!("core.unread.copied", used = used, unread = unread, copy = UNREADABLE_COPY),
            Err(why) => said!("core.unread.blocked", used = used, error = why.to_string()),
        })
    }

    /// The file's values by name, also those this version does not know; none without a file.
    fn fields(&self) -> io::Result<Option<Fields>> {
        match fs::read(&self.path) {
            Ok(bytes) => Ok(Some(serde_json::from_slice(json_in(&bytes))?)),
            Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(None),
            Err(error) => Err(error),
        }
    }

    /// The one way anything is written to the settings file.
    fn write(&self, content: &impl Serialize) -> io::Result<Vec<u8>> {
        if let Some(dir) = self.path.parent() {
            fs::create_dir_all(dir)?;
        }
        let bytes = serde_json::to_vec_pretty(content)?;
        replace(&self.path, &bytes, &self.path)?;
        Ok(bytes)
    }

    /// Keeps a copy of the file for the same readers. A file that a save cannot replace is an error.
    fn keep_copy(&self, bytes: &[u8]) -> io::Result<()> {
        access_to(&self.path)?;
        replace(&self.path.with_file_name(UNREADABLE_COPY), bytes, &self.path)
    }

    /// Takes the old "Work in the background" switch out of the file, which is otherwise kept as written. Where it was
    /// on and no mode is kept yet, Background is. A missing or unreadable file, or one without the key, is left as it is.
    pub fn move_work_in_background(&self) {
        let Ok(Some(mut fields)) = self.fields() else { return };
        let Some(old) = fields.remove(OLD_WORK_IN_BACKGROUND) else { return };
        if old == serde_json::Value::Bool(true) {
            fields.entry("mode").or_insert_with(|| "background".into());
        }
        if let Err(error) = self.write(&fields) {
            eprintln!("openSkydive: could not take the old background switch out of the settings: {error}");
        }
    }

    /// Notes once which custom server the keychain entry without an address was saved for: the one in use as this version
    /// first starts, before a save or an edit by hand can change it. Without a file nothing says it. A file that cannot be
    /// read is left as it is.
    pub fn note_unnamed_entry(&self, shell: &dyn Fn(&str) -> Option<String>) {
        let Ok(read) = self.fields() else { return };
        let mut fields = read.unwrap_or_default();
        if fields.get(UNNAMED_ENTRY).is_some_and(serde_json::Value::is_string) {
            return;
        }
        let entered = fields.get("customAddress").and_then(serde_json::Value::as_str).map(String::from);
        let custom = fields.get("model").is_some_and(|model| model["provider"] == "custom");
        // Asked once: an address that the shell names only later says nothing of the key's server.
        let owner = entered.or_else(|| custom.then(|| shell(ADDRESS_VARIABLE)).flatten()).unwrap_or_default();
        fields.insert(UNNAMED_ENTRY.into(), owner.into());
        if let Err(error) = self.write(&fields) {
            eprintln!("openSkydive: could not note which server the saved key is for: {error}");
        }
    }

    /// Notes the version that starts now, and says whether it is newer than the one that started before. Settings that
    /// name none are from an earlier version, and without settings or signs of use this is a new installation. A version
    /// that cannot be noted is not told as newer: it would be again at each start.
    pub fn note_version(&self, running: &str) -> bool {
        self.replace_version(running).unwrap_or_else(|error| {
            eprintln!("openSkydive: could not note the running version: {error}");
            false
        })
    }

    fn replace_version(&self, running: &str) -> io::Result<bool> {
        let read = self.fields()?;
        let used_before = read.is_some() || LEFT_BY_USE.iter().any(|name| self.path.with_file_name(name).exists());
        let mut fields = read.unwrap_or_default();
        let last = fields.insert(LAST_VERSION.into(), running.into());
        if last.as_ref().is_some_and(|last| last == running) {
            return Ok(false);
        }
        self.write(&fields)?;
        Ok(match last {
            None => used_before,
            Some(serde_json::Value::String(last)) => Version::parse(running) > Version::parse(&last),
            // A save after the file could not be read: the version before it is unknown.
            Some(_) => false,
        })
    }

    /// Notes that the setup window was shown and keeps the rest of the file as written. A file that cannot be read is
    /// left as it is, for the person to repair.
    pub fn mark_setup_seen(&self) -> io::Result<()> {
        let mut fields = self.fields()?.unwrap_or_default();
        fields.insert("setupSeen".into(), true.into());
        self.write(&fields).map(drop)
    }
}

impl SettingsStore for FileStore {
    /// A file that cannot be read, or was deleted while the app runs, changes no choice.
    fn load(&self) -> Settings {
        let read = fs::read(&self.path);
        let known = &mut *self.known.lock().unwrap();
        let (readable, place) = match read {
            Ok(bytes) => match parse(&bytes) {
                Parsed::Whole(settings) => {
                    if known.instead.take().is_some() {
                        known.untold = None; // put right by hand before the person was told
                    }
                    known.bytes = bytes;
                    return known.good.insert(settings).clone();
                }
                Parsed::Damaged { readable, place } => (readable, place),
            },
            Err(error) if error.kind() == io::ErrorKind::NotFound => {
                return known.instead.as_ref().unwrap_or(known.good.get_or_insert_default()).clone();
            }
            Err(error) => (Settings::careful(), error.to_string().into()),
        };
        if known.instead.is_none() {
            known.untold = Some(place);
            known.was_wrong = true;
        }
        known.instead.get_or_insert(known.good.clone().unwrap_or(readable)).clone()
    }

    /// Saves, and keeps a copy of a file that was wrong since the last save, or is not as this app last read or wrote it.
    fn save(&self, settings: &Settings) -> io::Result<()> {
        let mut known = self.known.lock().unwrap();
        match fs::read(&self.path) {
            Ok(bytes) if known.was_wrong || bytes != known.bytes => self.keep_copy(&bytes)?,
            Err(error) if error.kind() != io::ErrorKind::NotFound => return Err(error),
            Ok(_) | Err(_) => {}
        }
        *known = Known {
            good: Some(settings.clone()),
            bytes: self.write(settings)?,
            untold: known.untold.take(),
            ..Known::default()
        };
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn store() -> (tempfile::TempDir, FileStore) {
        let dir = tempfile::tempdir().unwrap();
        let store = FileStore::new(dir.path().join("nested").join("settings.json"));
        (dir, store)
    }

    #[test]
    fn showing_setup_is_noted_without_touching_the_rest_of_the_file() {
        let (_dir, store) = store();
        assert!(!store.load().setup_seen);
        store.mark_setup_seen().unwrap();
        assert_eq!(store.load(), Settings { setup_seen: true, ..Settings::default() });

        fs::write(&store.path, r#"{"keepHistory":false,"fromANewerVersion":1}"#).unwrap();
        assert!(!store.load().setup_seen);
        store.mark_setup_seen().unwrap();
        assert!(store.load().setup_seen && !store.load().keep_history);
        assert!(fs::read_to_string(&store.path).unwrap().contains("fromANewerVersion"));

        fs::write(&store.path, "{broken").unwrap();
        assert!(store.mark_setup_seen().is_err());
        assert_eq!(fs::read_to_string(&store.path).unwrap(), "{broken");
    }

    #[test]
    fn the_first_start_of_a_newer_version_is_told_once_and_the_rest_of_the_file_is_kept() {
        let (_dir, store) = store();
        store.save(&Settings::default()).unwrap();
        fs::write(&store.path, r#"{"keepHistory":false,"fromANewerVersion":1}"#).unwrap();
        assert!(store.note_version("0.9.9"), "the file is from a version that noted none");
        assert!(!store.note_version("0.9.9"));
        assert!(store.note_version("0.10.0"));
        assert!(!store.note_version("0.10.0"));
        assert!(!store.note_version("0.9.9"), "an older version put back by hand");
        assert!(!store.note_version("v0.9.9"), "the same one, written in another way");
        assert!(!store.load().keep_history);
        assert!(fs::read_to_string(&store.path).unwrap().contains("fromANewerVersion"));
    }

    #[test]
    fn a_new_installation_is_no_update_and_its_next_version_is() {
        let (_dir, store) = store();
        assert!(!store.note_version("0.3.3"));
        assert!(!store.note_version("0.3.3"));
        assert!(store.note_version("0.3.4"));
    }

    #[test]
    fn what_an_earlier_version_left_beside_missing_settings_makes_the_first_start_an_update() {
        for left in ["history.jsonl", "bar-spot.json", "mascot-spot.json"] {
            let (_dir, store) = store();
            fs::create_dir_all(store.path.parent().unwrap()).unwrap();
            fs::write(store.path.with_file_name("running.lock"), "").unwrap();
            assert!(!store.note_version("0.3.3"), "written by this start");
            fs::remove_file(&store.path).unwrap();
            fs::write(store.path.with_file_name(left), "").unwrap();
            assert!(store.note_version("0.3.3"), "{left}");
            assert!(!store.note_version("0.3.3"), "{left}");
        }
    }

    #[test]
    fn repaired_settings_do_not_make_a_normal_start_an_update() {
        let (_dir, store) = store();
        store.note_version("0.3.3");
        fs::write(&store.path, "{broken").unwrap();
        assert!(!store.note_version("0.3.3"));
        let read = store.load();
        store.save(&Settings { keep_history: false, ..Settings::default() }.from_window(&read)).unwrap();
        assert!(!store.note_version("0.3.3"));
        assert!(store.note_version("0.3.4"));
    }

    #[test]
    fn a_version_that_cannot_be_noted_is_not_told_as_new() {
        let (_dir, store) = store();
        store.save(&Settings::default()).unwrap();
        fs::write(&store.path, "{broken").unwrap();
        assert!(!store.note_version("0.3.3"));
        assert_eq!(fs::read_to_string(&store.path).unwrap(), "{broken");

        fs::write(&store.path, "{}").unwrap();
        let access = fs::metadata(&store.path).unwrap().permissions();
        let mut read_only = access.clone();
        read_only.set_readonly(true);
        fs::set_permissions(&store.path, read_only).unwrap();
        let told = store.note_version("0.3.3");
        fs::set_permissions(&store.path, access).unwrap();
        assert!(!told, "it would be told again at every start");
    }

    #[test]
    fn a_save_keeps_the_noted_version_also_from_a_window_that_read_the_settings_earlier() {
        let (_dir, store) = store();
        store.note_version("0.3.3");
        let noted = store.load();
        store.save(&Settings { keep_history: false, ..Settings::default() }.from_window(&noted)).unwrap();
        assert!(!store.load().keep_history);
        assert!(!store.note_version("0.3.3"));
        assert!(store.note_version("0.3.4"));
    }

    #[test]
    fn defaults_use_qwen4_through_openrouter() {
        assert_eq!(
            Settings::default().model.to_string(),
            "openrouter/qwen/qwen4-35b-a3b"
        );
    }

    #[test]
    fn defaults_have_the_mic_on_and_normal_mode() {
        let settings = Settings::default();
        assert!(settings.mic_on && !settings.confirm_risky && settings.keep_history && !settings.speak_answers);
        assert!(!settings.mcp_enabled && !settings.private_mode);
        assert!(!settings.confirm_all);
        assert!(settings.pause_on_input);
    }

    #[test]
    fn the_mode_is_loaded_back_and_an_older_or_newer_file_starts_in_act() {
        let (_dir, store) = store();
        for (mode, name) in [
            (OverlayMode::Act, "act"),
            (OverlayMode::Background, "background"),
            (OverlayMode::Dry, "dry"),
            (OverlayMode::Guide, "guide"),
        ] {
            let settings = Settings { mode, ..Settings::default() };
            store.save(&settings).unwrap();
            assert_eq!(store.load(), settings);
            assert_eq!(serde_json::to_value(&settings).unwrap()["mode"], name);
        }
        fs::write(&store.path, r#"{"privateMode":true}"#).unwrap();
        assert_eq!((store.load().mode, store.load().private_mode), (OverlayMode::Act, true));
        fs::write(&store.path, r#"{"privateMode":true,"mode":"later"}"#).unwrap();
        assert_eq!((store.load().mode, store.load().private_mode), (OverlayMode::Act, true));
    }

    #[test]
    fn the_old_background_switch_becomes_the_kept_mode_and_the_rest_of_the_file_stays() {
        let (_dir, store) = store();
        store.save(&Settings::default()).unwrap();
        for (before, after) in [
            (
                serde_json::json!({"keepHistory":false,"workInBackground":true,"fromNewerVersion":1}),
                serde_json::json!({"keepHistory":false,"mode":"background","fromNewerVersion":1}),
            ),
            (serde_json::json!({"keepHistory":false,"workInBackground":false}), serde_json::json!({"keepHistory":false})),
            (serde_json::json!({"mode":"dry","workInBackground":true}), serde_json::json!({"mode":"dry"})),
        ] {
            fs::write(&store.path, before.to_string()).unwrap();
            store.move_work_in_background();
            let kept: serde_json::Value = serde_json::from_str(&fs::read_to_string(&store.path).unwrap()).unwrap();
            assert_eq!(kept, after);
        }
    }

    #[test]
    fn a_missing_newer_or_unreadable_file_is_left_alone_by_the_background_migration() {
        let (_dir, store) = store();
        store.move_work_in_background();
        assert!(!store.path.exists(), "no file is written where there was none");
        store.save(&Settings::default()).unwrap();
        for text in [r#"{"mode":"dry"}"#, "{not json"] {
            fs::write(&store.path, text).unwrap();
            store.move_work_in_background();
            assert_eq!(fs::read_to_string(&store.path).unwrap(), text);
        }
    }

    #[test]
    fn a_missing_file_loads_defaults() {
        let (_dir, store) = store();
        assert_eq!(store.load(), Settings::default());
    }

    #[test]
    fn what_is_saved_is_loaded_back() {
        let (_dir, store) = store();
        let mut settings = Settings {
            show_mascot: false,
            ..Settings::default()
        };
        settings.shortcuts.insert("pause".into(), "Ctrl+Alt+K".into());
        store.save(&settings).unwrap();
        assert_eq!(store.load(), settings);
    }

    #[test]
    fn keep_listening_is_saved_and_off_in_a_file_from_before_it() {
        let (_dir, store) = store();
        let on = Settings { keep_listening: true, ..Settings::default() };
        store.save(&on).unwrap();
        assert_eq!(store.load(), on);
        assert_eq!(serde_json::to_value(&on).unwrap()["keepListening"], true);
        fs::write(&store.path, r#"{"micOn":true}"#).unwrap();
        assert!(!store.load().keep_listening && !Settings::default().keep_listening);
    }

    #[test]
    fn only_its_own_switch_shows_or_hides_the_mascot() {
        let before = Settings::default();
        let hidden = Settings { show_mascot: false, ..before.clone() };
        assert!(before.switches_mascot(&hidden) && hidden.switches_mascot(&before));
        assert!(!before.switches_mascot(&Settings { mic_on: false, ..before.clone() }));
    }

    /// The bar has one place and one size to start a task in: a file that still names another is a whole file.
    #[test]
    fn a_file_with_a_place_or_a_view_for_the_bar_loads_whole_and_the_next_save_drops_both() {
        let (_dir, store) = store();
        for (appearance, view) in [("\"mascot\"", "\"panel\""), ("\"popover\"", "\"pill\""), ("\"island\"", "7"), ("null", "null")] {
            let file = format!(r#"{{"appearance":{appearance},"defaultView":{view},"privateMode":true}}"#);
            let Parsed::Whole(loaded) = parse(file.as_bytes()) else { panic!("{file} was read as damaged") };
            let expected = Settings { private_mode: true, ..Settings::default() };
            assert_eq!(loaded, expected);
            assert!(loaded.show_mascot, "a file from before the mascot's switch shows it");
            written(&store);
            fs::write(&store.path, file).unwrap();
            store.save(&store.load()).unwrap();
            let kept = fs::read_to_string(&store.path).unwrap();
            assert!(!kept.contains("appearance") && !kept.contains("defaultView"));
            assert_eq!(store.load(), expected);
        }
    }

    fn custom(address: Option<&str>) -> Settings {
        Settings {
            model: ModelRef::parse("custom/my-model").unwrap(),
            custom_address: address.map(String::from),
            ..Settings::default()
        }
    }

    #[test]
    fn a_custom_address_is_saved_and_a_file_from_before_it_has_none() {
        let (_dir, store) = store();
        let settings = custom(Some("https://my-server/v1"));
        store.save(&settings).unwrap();
        assert_eq!(store.load(), settings);
        assert_eq!(serde_json::to_value(&settings).unwrap()["customAddress"], "https://my-server/v1");
        fs::write(&store.path, r#"{"model":{"provider":"custom","model":"my-model"}}"#).unwrap();
        assert_eq!(store.load(), custom(None));
    }

    #[test]
    fn the_bridge_gets_the_entered_address_before_the_shells_and_only_for_a_custom_server() {
        let shell = |name: &str| (name == ADDRESS_VARIABLE).then(|| "http://from-shell/v1".to_string());
        let given = |settings: &Settings, shell: &dyn Fn(&str) -> Option<String>| settings.address_env(shell).map(|(name, value)| {
            assert_eq!(name, "OPENSKYDIVE_API_BASE");
            value
        });
        assert_eq!(given(&custom(Some("https://entered/v1")), &shell).as_deref(), Some("https://entered/v1"));
        assert_eq!(given(&custom(None), &shell).as_deref(), Some("http://from-shell/v1"));
        assert_eq!(given(&custom(None), &|_| None), None);
        let openrouter = Settings { model: Settings::default().model, ..custom(Some("https://entered/v1")) };
        assert_eq!(given(&openrouter, &shell), None);
    }

    #[test]
    fn a_server_without_a_key_is_reached_where_the_person_says_and_never_where_the_shell_says() {
        let (_dir, store) = store();
        let shell = |_: &str| Some("http://from-shell/v1".to_string());
        let ollama = |address: Option<&str>| Settings {
            model: ModelRef::parse("ollama/qwen3.5:9b").unwrap(),
            server_addresses: address.map(|a| ("ollama".to_string(), a.to_string())).into_iter().collect(),
            ..custom(Some("https://custom/v1"))
        };
        let moved = ollama(Some("http://gpu:11434/v1"));
        assert_eq!(moved.address_env(&shell), Some(("OPENSKYDIVE_SERVER_URL".into(), "http://gpu:11434/v1".into())));
        let listed = Some(("OPENSKYDIVE_SERVER_URL".into(), String::new()));
        assert_eq!(ollama(None).address_env(&shell), listed);
        let studio = Settings { model: ModelRef::parse("lmstudio/m").unwrap(), ..moved.clone() };
        assert_eq!(studio.address_env(&shell), listed);
        assert_eq!(Settings { model: Settings::default().model, ..moved.clone() }.address_env(&shell), None);
        assert_eq!(Settings { model: ModelRef { provider: "chatgpt".into(), model: "m".into() }, ..moved.clone() }.address_env(&shell), None, "a plan has one address");
        assert!(ollama(None).restarts_bridge(&moved));
        store.save(&moved).unwrap();
        assert_eq!(store.load(), moved);
        fs::write(&store.path, r#"{"serverAddresses":{"ollama":"http://gpu/v1","lmstudio":7}}"#).unwrap();
        assert_eq!(store.load().server_addresses, [("ollama".to_string(), "http://gpu/v1".to_string())].into());
        fs::write(&store.path, r#"{"model":{"provider":"ollama","model":"m"},"serverAddresses":7,"micOn":false}"#).unwrap();
        assert_eq!((store.load().server_addresses.len(), store.load().model.provider.as_str(), store.load().mic_on), (0, "ollama", false));
    }

    #[test]
    fn each_connected_model_stays_in_the_list_and_demo_and_an_unused_suggestion_do_not() {
        let model = |text: &str| ModelRef::parse(text).unwrap();
        let using = |text: &str, saved: &[&str]| Settings {
            model: model(text),
            saved_models: saved.iter().map(|each| SavedModel { model: model(each), address: None }).collect(),
            ..Settings::default()
        };
        let listed = |after: Settings, before: &Settings| -> Vec<String> {
            after.with_model_listed(before, |_| true).saved_models.iter().map(|each| each.model.to_string()).collect()
        };
        let with_key_for = |ready: &'static str, after: Settings, before: Settings| -> Vec<String> {
            let listed = after.with_model_listed(&before, |each| each.model.provider == ready);
            listed.saved_models.iter().map(|each| each.model.to_string()).collect()
        };
        let suggestion = Settings::default().model.to_string();
        assert_eq!(with_key_for("ollama", using("ollama/a", &[]), Settings::default()), ["ollama/a"], "a suggestion that was never connected");
        assert_eq!(with_key_for("ollama", Settings::default(), Settings::default()), [""; 0], "a save before any model was connected");
        assert_eq!(with_key_for("openrouter", using("openrouter/b", &[]), Settings::default()), [suggestion, "openrouter/b".into()], "the suggestion in real use");
        assert_eq!(listed(using("ollama/a", &[]), &using("openai/old", &[])), ["openai/old", "ollama/a"]);
        assert_eq!(listed(using("ollama/a", &["ollama/a", "openai/b"]), &using("openai/b", &["ollama/a", "openai/b"])), ["ollama/a", "openai/b"]);
        assert_eq!(listed(using("ollama/a", &["ollama/a"]), &using("ollama/a", &["ollama/a", "openai/b"])), ["ollama/a"], "a removed one stays away");
        assert_eq!(listed(using("ollama/a", &["ollama/a"]), &using("openai/b", &["ollama/a"])), ["ollama/a"], "only a file from before the list");
        let demo = Settings { model: ModelRef::demo(), ..using("ollama/a", &["ollama/a"]) };
        assert_eq!(listed(demo.clone(), &using("ollama/a", &["ollama/a"])), ["ollama/a"]);
        assert_eq!(listed(using("ollama/a", &[]), &Settings { saved_models: Vec::new(), ..demo }), ["ollama/a"]);
        let many: Vec<String> = (0..20).map(|n| format!("ollama/m{n}")).collect();
        let many: Vec<&str> = many.iter().map(String::as_str).collect();
        let kept = listed(using("ollama/new", &many), &using("ollama/m1", &many));
        assert_eq!((kept.len(), kept[0].as_str(), kept[19].as_str()), (20, "ollama/m1", "ollama/new"));
    }

    #[test]
    fn a_custom_model_is_saved_with_its_server() {
        let (_dir, store) = store();
        let a = custom(Some("https://server-a/v1")).with_model_listed(&Settings::default(), |_| true);
        let b = Settings { custom_address: Some("https://server-b/v1".into()), ..a.clone() }.with_model_listed(&a, |_| true);
        let shell = Settings { custom_address: None, ..b.clone() }.with_model_listed(&b, |_| true);
        let ollama = Settings { model: ModelRef::parse("ollama/m").unwrap(), ..shell.clone() };
        let all = Settings { custom_address: b.custom_address.clone(), ..ollama }.with_model_listed(&shell, |_| true);
        let addresses: Vec<_> = all.saved_models.iter().map(|each| each.address.as_deref()).collect();
        let suggested = Settings::default().model;
        assert_eq!(all.saved_models[0].model, suggested);
        assert_eq!(addresses[1..], [Some("https://server-a/v1"), Some("https://server-b/v1"), None, None]);
        store.save(&all).unwrap();
        assert_eq!(store.load(), all);
        let saved = serde_json::to_value(&all).unwrap()["savedModels"].clone();
        assert_eq!(saved[1], serde_json::json!({"provider": "custom", "model": "my-model", "address": "https://server-a/v1"}));
        assert_eq!(saved[4], serde_json::json!({"provider": "ollama", "model": "m"}));
    }

    use crate::keys::{KeyVault, ServerVault};

    /// A keychain in memory.
    #[derive(Default)]
    struct Vault(Mutex<BTreeMap<String, String>>);

    impl KeyVault for Vault {
        fn get(&self, variable: &str) -> Option<String> {
            self.0.lock().unwrap().get(variable).cloned()
        }
        fn set(&self, variable: &str, key: &str) -> Result<(), Said> {
            self.0.lock().unwrap().insert(variable.into(), key.into());
            Ok(())
        }
    }

    const KEY: &str = "OPENSKYDIVE_API_KEY";
    const A: &str = "https://server-a/v1";
    const B: &str = "https://server-b/v1";

    fn at<'a>(settings: &'a Settings, vault: &'a Vault, shell: &'a (dyn Fn(&str) -> Option<String> + Sync), address: Option<&'a str>) -> ServerVault<'a> {
        ServerVault { vault, settings, shell, address }
    }

    fn moved(before: &Settings, address: Option<&str>) -> Settings {
        Settings { custom_address: address.map(String::from), ..before.clone() }.with_unnamed_key_kept(before)
    }

    #[test]
    fn each_custom_server_gets_its_own_key_alone() {
        let vault = Vault::default();
        let key = |settings: &Settings, address| at(settings, &vault, &|_| None, address).get(KEY);
        let set = |settings: &Settings, name: &str, value: &str| at(settings, &vault, &|_| None, None).set(name, value);
        // From before each server had its own: one key, for the server noted at the first start.
        vault.set(KEY, "old-key").unwrap();
        assert_eq!(key(&custom(Some(A)), None), None, "nobody's until it is noted");
        assert_eq!(key(&moved(&moved(&custom(Some(A)), Some(B)), Some(A)), None), None);
        let a = Settings { unnamed_entry_address: Some(A.into()), ..custom(Some(A)) };
        assert_eq!(key(&a, None).as_deref(), Some("old-key"));
        assert_eq!(key(&a, Some(B)), None, "before server-b is saved");
        let b = moved(&a, Some(B));
        assert_eq!(key(&b, None), None);
        set(&b, KEY, "key-b").unwrap();
        assert_eq!(key(&b, None).as_deref(), Some("key-b"));
        let back = moved(&moved(&b, Some("https://server-c/v1")), Some(A));
        assert_eq!(key(&back, None).as_deref(), Some("old-key"));
        set(&back, KEY, "new-key").unwrap();
        assert_eq!((key(&back, None).as_deref(), key(&b, None).as_deref()), (Some("new-key"), Some("key-b")));
        // Other keys are not kept by address.
        set(&back, "OPENAI_API_KEY", "openai").unwrap();
        assert_eq!(vault.get("OPENAI_API_KEY").as_deref(), Some("openai"));
        assert_eq!(at(&b, &vault, &|_| None, None).get("OPENAI_API_KEY").as_deref(), Some("openai"));
    }

    #[test]
    fn a_key_for_the_shells_server_stays_there_when_the_variable_changes() {
        let vault = Vault::default();
        let (in_a, in_b) = (|name: &str| (name == ADDRESS_VARIABLE).then(|| A.to_string()), |name: &str| (name == ADDRESS_VARIABLE).then(|| B.to_string()));
        let shells = custom(None);
        at(&shells, &vault, &in_a, None).set(KEY, "key-a").unwrap();
        assert_eq!(at(&shells, &vault, &in_a, Some("")).get(KEY).as_deref(), Some("key-a"));
        assert_eq!(at(&shells, &vault, &in_b, None).get(KEY), None);
        // The same server, entered in the form.
        assert_eq!(at(&custom(Some(A)), &vault, &in_b, None).get(KEY).as_deref(), Some("key-a"));
        assert!(at(&shells, &vault, &|_| None, None).set(KEY, "no-server").is_err());
    }

    #[test]
    fn a_key_in_the_shell_goes_only_to_the_server_the_shell_names() {
        let vault = Vault::default();
        let shell = |name: &str| match name {
            ADDRESS_VARIABLE => Some(A.to_string()),
            KEY => Some("shell-key".to_string()),
            _ => Some("other".to_string()),
        };
        let without_address = |name: &str| (name == KEY).then(|| "shell-key".to_string());
        let given = |settings: &Settings, shell: &(dyn Fn(&str) -> Option<String> + Sync)| at(settings, &vault, shell, None).given(KEY).unwrap();
        let pair = |key: &str| (KEY.to_string(), key.to_string());
        assert_eq!(given(&custom(None), &shell), pair("shell-key"));
        assert_eq!(given(&custom(Some(A)), &shell), pair("shell-key"), "the same server, entered in the form");
        assert_eq!(given(&custom(Some(B)), &shell), pair(""), "empty, over what the bridge would inherit");
        assert_eq!(given(&custom(Some(A)), &without_address), pair(""));
        at(&custom(Some(B)), &vault, &shell, None).set(KEY, "key-b").unwrap();
        assert_eq!(given(&custom(Some(B)), &shell), pair("key-b"));
        // Other keys come from the shell as before, and are not given when there is none.
        assert_eq!(at(&custom(Some(B)), &vault, &shell, None).given("OPENAI_API_KEY").unwrap().1, "other");
        assert_eq!(at(&custom(Some(B)), &vault, &|_| None, None).given("OPENAI_API_KEY"), None);
    }

    #[test]
    fn the_old_keychain_entry_belongs_to_the_server_in_use_at_the_first_start_and_to_no_other() {
        let (_dir, store) = store();
        let in_shell = |name: &str| (name == ADDRESS_VARIABLE).then(|| A.to_string());
        let vault = Vault::default();
        vault.set(KEY, "old-key").unwrap();
        let after_start = |file: Option<&str>, shell: &dyn Fn(&str) -> Option<String>| {
            store.save(&Settings::default()).unwrap();
            match file {
                Some(text) => fs::write(&store.path, text).unwrap(),
                None => fs::remove_file(&store.path).unwrap(),
            }
            let fresh = FileStore::new(store.path.clone());
            fresh.note_unnamed_entry(shell);
            fresh
        };
        let key = |settings: &Settings, shell: &(dyn Fn(&str) -> Option<String> + Sync)| at(settings, &vault, shell, None).get(KEY);
        let entered = after_start(Some(r#"{"model":{"provider":"custom","model":"m"},"customAddress":"https://server-a/v1","later":1}"#), &|_| None);
        assert_eq!(key(&entered.load(), &|_| None).as_deref(), Some("old-key"));
        // An edit by hand, before any save, and another start.
        let text = fs::read_to_string(&entered.path).unwrap();
        assert!(text.contains("later"), "the rest of the file stays");
        fs::write(&entered.path, text.replace("\"customAddress\": \"https://server-a/v1\"", "\"customAddress\": \"https://server-b/v1\"")).unwrap();
        entered.note_unnamed_entry(&|_| None);
        let edited = entered.load();
        assert_eq!((edited.custom_address.as_deref(), key(&edited, &|_| None)), (Some(B), None));
        // The shell's server.
        let shells = after_start(Some(r#"{"model":{"provider":"custom","model":"m"}}"#), &in_shell).load();
        assert_eq!(key(&shells, &in_shell).as_deref(), Some("old-key"));
        // Where the shell named no server at the first start, no server gets the key: not one it names later, and not
        // one written into the file by hand.
        let silent = after_start(Some(r#"{"model":{"provider":"custom","model":"m"}}"#), &|_| None);
        silent.note_unnamed_entry(&in_shell);
        assert_eq!(key(&silent.load(), &in_shell), None);
        let mut file: serde_json::Value = serde_json::from_slice(&fs::read(&silent.path).unwrap()).unwrap();
        file["customAddress"] = B.into();
        fs::write(&silent.path, file.to_string()).unwrap();
        silent.note_unnamed_entry(&|_| None);
        assert_eq!(key(&silent.load(), &|_| None), None);
        // Settings that were reset, or never named a custom server, do not say whose it is.
        for file in [None, Some(r#"{"model":{"provider":"openai","model":"m"}}"#)] {
            let unknown = after_start(file, &in_shell).load();
            assert_eq!(key(&unknown, &in_shell), None);
            assert_eq!(key(&moved(&unknown, Some(A)), &in_shell), None);
        }
        fs::write(&store.path, "{ not json").unwrap();
        FileStore::new(store.path.clone()).note_unnamed_entry(&|_| None);
        assert_eq!(fs::read_to_string(&store.path).unwrap(), "{ not json");
    }

    #[test]
    fn the_first_save_after_an_upgrade_lists_the_old_server_of_the_same_model() {
        let after = moved(&custom(Some(A)), Some(B)).with_model_listed(&custom(Some(A)), |_| true);
        let addresses: Vec<_> = after.saved_models.iter().map(|each| each.address.as_deref()).collect();
        assert_eq!(addresses, [Some(A), Some(B)]);
    }

    #[test]
    fn a_settings_file_from_before_the_saved_models_loads_as_it_was() {
        let (_dir, store) = store();
        store.save(&Settings::default()).unwrap();
        fs::write(&store.path, r#"{"model":{"provider":"openai","model":"m"},"keepHistory":false}"#).unwrap();
        let old = store.load();
        assert_eq!((old.model.to_string(), old.saved_models.len(), old.keep_history), ("openai/m".into(), 0, false));
        let next = old.clone().with_model_listed(&old, |_| true);
        store.save(&next).unwrap();
        assert_eq!(store.load(), next);
        fs::write(&store.path, r#"{"savedModels":[{"provider":"openai","model":"m"},{"provider":7},"x"]}"#).unwrap();
        assert_eq!(store.load().saved_models, [SavedModel { model: old.model.clone(), address: None }]);
        assert!(!old.restarts_bridge(&next), "a longer list needs no new bridge");
    }

    #[test]
    fn a_new_address_needs_a_new_bridge() {
        assert!(custom(Some("https://one/v1")).restarts_bridge(&custom(Some("https://two/v1"))));
        assert!(!custom(Some("https://one/v1")).restarts_bridge(&custom(Some("https://one/v1"))));
    }

    fn qwen(region: QwenRegion, id: &str) -> Settings {
        Settings { qwen_workspace: Some(QwenWorkspace { region, id: id.into() }), ..Settings::default() }
    }

    #[test]
    fn a_qwen_workspace_is_saved_and_a_file_from_before_it_has_none() {
        let (_dir, store) = store();
        let settings = qwen(QwenRegion::Singapore, "llm-abc1");
        store.save(&settings).unwrap();
        assert_eq!(store.load(), settings);
        let saved = serde_json::to_value(&settings).unwrap()["qwenWorkspace"].clone();
        assert_eq!(saved, serde_json::json!({"region": "ap-southeast-1", "id": "llm-abc1"}));
        fs::write(&store.path, r#"{"voiceSource":"qwen"}"#).unwrap();
        assert_eq!(store.load().qwen_workspace, None);
    }

    #[test]
    fn a_region_this_version_does_not_know_leaves_the_other_settings_alone() {
        let (_dir, store) = store();
        store.save(&Settings::default()).unwrap();
        fs::write(&store.path, r#"{"micOn":false,"qwenWorkspace":{"region":"moon-1","id":"llm-abc1"}}"#).unwrap();
        let loaded = store.load();
        assert_eq!((loaded.qwen_workspace, loaded.mic_on, loaded.private_mode), (None, false, false));
    }

    #[test]
    fn a_saved_workspace_wins_over_the_shells_as_a_pair_and_answers_for_nothing_else() {
        let shell = |name: &str| Some(format!("shell-{name}"));
        let found = |settings: &Settings, name: &str| settings.variable(name, &shell).unwrap();
        let saved = qwen(QwenRegion::Beijing, "llm-abc1");
        assert_eq!(found(&saved, "DASHSCOPE_REGION"), "cn-beijing");
        assert_eq!(found(&saved, "DASHSCOPE_WORKSPACE_ID"), "llm-abc1");
        assert_eq!(found(&saved, "DASHSCOPE_API_KEY"), "shell-DASHSCOPE_API_KEY");
        assert_eq!(found(&Settings::default(), "DASHSCOPE_REGION"), "shell-DASHSCOPE_REGION");
    }

    #[test]
    fn only_an_id_that_fits_the_address_is_taken() {
        let long = "a".repeat(63);
        for good in ["ab", "llm-abc1", "0-0", long.as_str()] {
            assert_eq!(qwen(QwenRegion::Beijing, good).check_since(&Settings::default()), Ok(()), "{good}");
        }
        let too_long = "a".repeat(64);
        for bad in ["", "a", "-ab", "ab-", "Ab", "a.b", "a/b", "a b", "ab\n", "é1", too_long.as_str()] {
            assert!(qwen(QwenRegion::Beijing, bad).check_since(&Settings::default()).is_err(), "{bad:?}");
        }
        assert_eq!(Settings::default().check_since(&Settings::default()), Ok(()));
    }

    #[test]
    fn a_wrong_id_written_into_the_file_by_hand_stops_no_other_change() {
        let by_hand = qwen(QwenRegion::Beijing, "LLM 1");
        assert_eq!(Settings { private_mode: true, ..by_hand.clone() }.check_since(&by_hand), Ok(()));
        assert!(qwen(QwenRegion::Singapore, "LLM 1").check_since(&by_hand).is_err());
        assert!(by_hand.qwen_workspace.unwrap().check().is_err());
    }

    #[test]
    fn a_choice_to_be_asked_in_an_older_file_is_kept() {
        for (file, asks) in [(r#"{"confirmRisky":true}"#, true), (r#"{"confirmRisky":false}"#, false), ("{}", false)] {
            assert_eq!(serde_json::from_str::<Settings>(file).unwrap().confirm_risky, asks, "{file}");
        }
    }

    #[test]
    fn a_voices_name_is_the_one_in_the_file() {
        use VoiceSource::{AsrChat, Dictation, Gemini, GptLive, OpenAi, OpenRouter, Qwen};
        for source in [Dictation, Gemini, OpenAi, OpenRouter, Qwen, GptLive, AsrChat] {
            assert_eq!(serde_json::to_value(source).unwrap(), source.id());
        }
    }

    #[test]
    fn a_new_qwen_workspace_needs_a_new_bridge() {
        let one = qwen(QwenRegion::Beijing, "llm-one");
        assert!(one.restarts_bridge(&qwen(QwenRegion::Beijing, "llm-two")));
        assert!(one.restarts_bridge(&qwen(QwenRegion::Singapore, "llm-one")));
        assert!(!one.restarts_bridge(&one));
    }

    /// Every choice a damaged file must not undo, the way a careful person left them.
    fn guarded() -> Settings {
        Settings {
            model: ModelRef::parse("ollama/qwen3-vl").unwrap(),
            private_mode: true,
            private_app: Some("Mail".into()),
            confirm_risky: true,
            confirm_all: true,
            keep_history: false,
            mic_on: false,
            ..Settings::default()
        }
    }

    fn assert_on_the_private_side(loaded: &Settings, what: &str) {
        assert_eq!(loaded.shared_app(), Some(""), "{what}: no task starts until the person chooses");
        assert!(loaded.confirm_all && loaded.confirm_risky && loaded.pause_on_input, "{what}: {loaded:?}");
        assert!(!loaded.keep_history && !loaded.mic_on && !loaded.mcp_enabled, "{what}: {loaded:?}");
    }

    /// The app started again on the same file.
    fn restarted(store: &FileStore) -> FileStore {
        FileStore::new(store.path.clone())
    }

    fn written(store: &FileStore) -> String {
        store.save(&guarded()).unwrap();
        fs::read_to_string(&store.path).unwrap()
    }

    #[test]
    fn a_file_that_cannot_be_read_loads_on_the_private_side() {
        let (_dir, store) = store();
        let good = written(&store);
        for (what, bytes) in [
            ("cut off half way", good.as_bytes()[..good.len() / 2].to_vec()),
            ("empty", Vec::new()),
            ("without its last brace", good.trim_end_matches('}').as_bytes().to_vec()),
            ("not text", vec![0xff, 0xfe, b'{', 0]),
            ("not an object", b"[]".to_vec()),
        ] {
            fs::write(&store.path, bytes).unwrap();
            assert_on_the_private_side(&restarted(&store).load(), what);
        }
        fs::remove_file(&store.path).unwrap();
        fs::create_dir(&store.path).unwrap();
        assert_on_the_private_side(&restarted(&store).load(), "not a file");
    }

    #[test]
    fn a_value_that_cannot_be_read_keeps_the_others_and_shares_nothing() {
        let (_dir, store) = store();
        let good = written(&store);
        for (from, to) in [
            (r#""micOn": false"#, r#""micOn": 1"#),
            (r#""keepHistory": false"#, r#""keepHistory": "30 days""#),
            (r#""confirmAll": true"#, r#""confirmAll": "typing""#),
            (r#""privateMode": true"#, r#""privateMode": ["Mail"]"#),
            (r#""shortcuts": {}"#, r#""shortcuts": {"pause": 1}"#),
        ] {
            assert!(good.contains(from));
            fs::write(&store.path, good.replace(from, to)).unwrap();
            let loaded = restarted(&store).load();
            assert_on_the_private_side(&loaded, to);
            assert_eq!(loaded.model, guarded().model, "{to}");
        }
    }

    #[test]
    fn a_file_saved_with_a_byte_order_mark_reads_as_written() {
        let (_dir, store) = store();
        let good = written(&store);
        fs::write(&store.path, format!("\u{feff}{good}")).unwrap();
        assert_eq!(store.load(), guarded());
    }

    #[test]
    fn a_save_over_a_file_that_cannot_be_read_keeps_a_copy_of_it() {
        let (dir, store) = store();
        let copy = dir.path().join("nested").join("settings-unreadable.json");
        let good = written(&store);
        store.save(&guarded()).unwrap();
        assert!(!copy.exists(), "a file that can be read needs no copy");
        for damaged in [good[..good.len() - 3].to_string(), good.replace(r#""micOn": false"#, r#""micOn": 1"#)] {
            fs::write(&store.path, &damaged).unwrap();
            let store = restarted(&store);
            store.save(&Settings { mode: OverlayMode::Dry, ..store.load() }).unwrap();
            assert_eq!(fs::read_to_string(&copy).unwrap(), damaged);
            assert_eq!((store.load().mode, store.load().private_mode), (OverlayMode::Dry, true));
        }
    }

    #[test]
    fn a_file_that_cannot_be_read_or_copied_is_not_saved_over() {
        let (dir, store) = store();
        let good = written(&store);
        let damaged = &good[..good.len() / 2];
        fs::write(&store.path, damaged).unwrap();
        fs::create_dir(dir.path().join("nested").join("settings-unreadable.json")).unwrap();
        assert!(store.save(&Settings::default()).is_err());
        assert_eq!(fs::read_to_string(&store.path).unwrap(), damaged);
        fs::remove_file(&store.path).unwrap();
        fs::create_dir(&store.path).unwrap();
        assert!(store.save(&Settings::default()).is_err(), "a file the system does not let it read");
    }

    #[test]
    fn the_person_is_told_once_each_time_the_file_goes_wrong() {
        let (_dir, store) = store();
        assert_eq!((store.untold_problem(), store.problem()), (None, None), "no file yet");
        let good = written(&store);
        assert_eq!(store.untold_problem(), None);
        for _ in 0..2 {
            fs::write(&store.path, good.replace(r#""micOn": false"#, r#""micOn": "sk-secret""#)).unwrap();
            let told = store.untold_problem().unwrap();
            let sent = serde_json::to_string(&told).unwrap();
            assert!(sent.contains("line ") && !sent.contains("sk-secret"), "{sent}");
            assert_eq!(store.untold_problem(), None);
            store.save(&guarded()).unwrap();
            assert_eq!(store.untold_problem(), None);
        }
    }

    #[test]
    fn a_file_that_breaks_while_the_app_runs_changes_no_choice_and_the_words_say_so() {
        let (_dir, store) = store();
        let mine = Settings { private_mode: false, ..guarded() };
        store.save(&mine).unwrap();
        fs::write(&store.path, "{").unwrap();
        assert_eq!(store.load(), mine, "the core, the bar and an open Settings window go on with the same choices");
        assert!(store.problem().is_some_and(|place| place.english().contains("line 1")));
        let told = store.untold_problem().unwrap().to_string();
        assert!(told.contains("goes on with the choices it had before") && !told.contains("Private mode"), "{told}");
        assert!(told.contains("If you repair the file, openSkydive uses it the next time you open the bar."), "{told}");
        store.save(&Settings { mode: OverlayMode::Dry, ..store.load() }).unwrap();
        assert_eq!(restarted(&store).load(), Settings { mode: OverlayMode::Dry, ..mine });
    }

    #[test]
    fn a_file_deleted_while_the_app_runs_changes_no_choice() {
        let (_dir, store) = store();
        written(&store);
        fs::remove_file(&store.path).unwrap();
        assert_eq!((store.load(), store.untold_problem()), (guarded(), None));
        store.save(&Settings { mode: OverlayMode::Dry, ..store.load() }).unwrap();
        assert_eq!(restarted(&store).load(), Settings { mode: OverlayMode::Dry, ..guarded() });
    }

    #[test]
    fn what_is_told_after_a_save_says_that_it_replaced_the_file() {
        for broke_at_the_start in [true, false] {
            let (_dir, store) = store();
            let good = written(&store);
            fs::write(&store.path, "{").unwrap();
            let store = if broke_at_the_start { restarted(&store) } else { store };
            store.save(&Settings { private_mode: false, ..store.load() }).unwrap();
            let told = store.untold_problem().unwrap().to_string();
            assert!(told.contains("Your last change replaced it"), "{told}");
            assert!(!told.contains("If you repair the file"), "openSkydive never reads the copy: {told}");
            assert!(told.contains("repair that copy, put it back as settings.json, then open the bar"), "{told}");
            assert!(!told.contains("Private mode on") && !told.contains("goes on"), "{told}");
            assert_eq!(store.untold_problem(), None);
            let copy = store.path.with_file_name(UNREADABLE_COPY);
            assert_eq!(fs::read_to_string(&copy).unwrap(), "{");
            fs::write(&copy, &good).unwrap();
            fs::rename(&copy, &store.path).unwrap();
            assert_eq!((store.load(), store.untold_problem()), (guarded(), None));
        }
    }

    #[test]
    fn a_damaged_file_a_save_can_replace_is_told_with_a_copy_that_is_already_there() {
        let (_dir, store) = store();
        written(&store);
        fs::write(&store.path, "{").unwrap();
        let store = restarted(&store);
        let told = store.untold_problem().unwrap().to_string();
        assert!(told.contains("started with Private mode on") && told.contains("saving a change replaces it"), "{told}");
        assert_eq!(fs::read_to_string(store.path.with_file_name(UNREADABLE_COPY)).unwrap(), "{");
        store.save(&guarded()).unwrap();
        assert_eq!(restarted(&store).load(), guarded());
    }

    #[cfg(unix)]
    fn mode(path: &Path, mode: u32) {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(path, fs::Permissions::from_mode(mode)).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn a_file_a_save_cannot_replace_is_told_with_ways_out_that_do_what_they_say() {
        for (text, access) in [("good", 0o000), ("{", 0o444)] {
            for way_out in ["access", "moved, then a choice", "moved, then started again"] {
                let (_dir, store) = store();
                let good = written(&store);
                fs::write(&store.path, if text == "good" { &good } else { text }).unwrap();
                mode(&store.path, access);
                let store = restarted(&store);
                let told = store.untold_problem().unwrap().to_string();
                assert!(told.contains("No change can be saved yet") && !told.contains("saving a change"), "{told}");
                assert!(told.contains("Give your account access") && told.contains("move the file away"), "{told}");
                assert!(told.contains("Private mode off, “Ask before every click” off and History on"), "{told}");
                assert_on_the_private_side(&store.load(), "until then");
                assert!(store.save(&store.load()).is_err());

                let chosen = Settings { private_mode: false, ..store.load() };
                if way_out == "access" {
                    mode(&store.path, 0o600);
                    let store = restarted(&store);
                    let named = store.untold_problem();
                    assert_eq!(named.is_none(), text == "good");
                    if let Some(told) = named.as_ref().map(Said::english) {
                        assert!(told.contains("If you repair the file, openSkydive uses it the next time you open the bar."), "{told}");
                        fs::write(&store.path, &good).unwrap();
                        assert_eq!(store.load(), guarded(), "as the bar opens");
                    }
                    store.save(&Settings { private_mode: false, ..store.load() }).unwrap();
                    assert_eq!(restarted(&store).load().shared_app(), None, "tasks start again");
                    continue;
                }
                fs::rename(&store.path, store.path.with_extension("old")).unwrap();
                assert_on_the_private_side(&store.load(), "moved away, nothing chosen yet");
                if way_out == "moved, then a choice" {
                    store.save(&chosen).unwrap();
                    assert_eq!(restarted(&store).load(), chosen);
                } else {
                    assert_eq!(restarted(&store).load(), Settings::default());
                }
            }
        }
    }

    #[cfg(unix)]
    #[test]
    fn a_damaged_file_that_cannot_be_copied_is_told_with_the_same_ways_out() {
        let (dir, store) = store();
        written(&store);
        fs::write(&store.path, "{").unwrap();
        mode(&dir.path().join("nested"), 0o500);
        let stuck = restarted(&store);
        let told = stuck.untold_problem().unwrap().to_string();
        let refused = stuck.save(&guarded());
        mode(&dir.path().join("nested"), 0o700);
        assert!(told.contains("access to the file and its folder"), "{told}");
        assert!(refused.is_err() && fs::read_to_string(&store.path).unwrap() == "{");
        let again = restarted(&store);
        assert!(again.untold_problem().unwrap().english().contains("saving a change replaces it"));
        again.save(&guarded()).unwrap();
        assert_eq!(restarted(&store).load(), guarded());
    }

    #[test]
    fn a_file_put_right_by_hand_is_used_at_once_and_kept_when_a_save_replaces_it() {
        for started_damaged in [false, true] {
            let (_dir, store) = store();
            let private = written(&store);
            store.save(&Settings { private_mode: false, ..guarded() }).unwrap();
            fs::write(&store.path, "{").unwrap();
            let store = if started_damaged { restarted(&store) } else { store };
            let shown = store.load();
            assert_eq!(shown.private_mode, started_damaged);
            assert!(store.untold_problem().is_some());
            fs::write(&store.path, &private).unwrap();
            for _ in 0..2 {
                assert_eq!(store.load(), guarded(), "Private mode turned on by hand is on at once");
            }
            store.save(&Settings { mode: OverlayMode::Dry, ..shown }).unwrap();
            let copy = store.path.with_file_name(UNREADABLE_COPY);
            assert_eq!(fs::read_to_string(&copy).unwrap(), private);
            fs::remove_file(&copy).unwrap();
            store.save(&guarded()).unwrap();
            assert!(!copy.exists(), "only the first save after the damage");
        }
    }

    #[test]
    fn a_file_put_right_before_the_person_was_told_is_not_told_as_wrong() {
        let (_dir, store) = store();
        let good = written(&store);
        fs::write(&store.path, "{").unwrap();
        store.load();
        fs::write(&store.path, good).unwrap();
        assert_eq!(store.untold_problem(), None);
    }

    #[test]
    fn a_damaged_file_made_where_there_was_none_changes_no_choice() {
        let (_dir, store) = store();
        assert_eq!(store.load(), Settings::default());
        fs::create_dir_all(store.path.parent().unwrap()).unwrap();
        fs::write(&store.path, "{").unwrap();
        assert_eq!(store.load(), Settings::default());
        let told = store.untold_problem().unwrap().to_string();
        assert!(told.contains("goes on with the choices it had before") && !told.contains("Private mode"), "{told}");
    }

    #[test]
    fn a_file_edited_well_by_hand_is_read_and_needs_no_copy() {
        let (_dir, store) = store();
        let good = written(&store);
        fs::write(&store.path, good.replace(r#""confirmAll": true"#, r#""confirmAll": false"#)).unwrap();
        let edited = store.load();
        assert!(!edited.confirm_all);
        store.save(&Settings { mode: OverlayMode::Dry, ..edited }).unwrap();
        assert!(!store.path.with_file_name(UNREADABLE_COPY).exists());
    }

    #[cfg(unix)]
    #[test]
    fn a_file_in_a_folder_that_takes_no_new_file_is_still_saved() {
        let (dir, store) = store();
        written(&store);
        mode(&dir.path().join("nested"), 0o500);
        let shorter = Settings { shortcuts: BTreeMap::new(), private_app: None, ..Settings::default() };
        let saved = store.save(&shorter).and_then(|()| store.mark_setup_seen());
        mode(&dir.path().join("nested"), 0o700);
        saved.unwrap();
        assert_eq!(restarted(&store).load(), Settings { setup_seen: true, ..shorter });
    }

    #[cfg(unix)]
    #[test]
    fn a_save_through_a_link_to_a_file_not_there_yet_makes_that_file() {
        use std::os::unix::fs::symlink;
        let (dir, store) = store();
        written(&store);
        fs::remove_file(&store.path).unwrap();
        symlink("../second.json", &store.path).unwrap();
        symlink(dir.path().join("real.json"), dir.path().join("second.json")).unwrap();
        store.save(&guarded()).unwrap();
        assert!(fs::symlink_metadata(&store.path).unwrap().is_symlink());
        assert!(fs::symlink_metadata(dir.path().join("real.json")).unwrap().is_file());
        assert_eq!(restarted(&store).load(), guarded());
    }

    #[test]
    fn two_saves_at_once_do_not_write_into_each_other() {
        let (dir, store) = store();
        written(&store);
        let long = "x".repeat(200_000);
        std::thread::scope(|scope| {
            for name in ["a", long.as_str()] {
                let store = restarted(&store);
                scope.spawn(move || {
                    let mine = Settings { private_app: Some(name.into()), ..guarded() };
                    for _ in 0..20 {
                        store.save(&mine).unwrap();
                    }
                });
            }
        });
        let kept = restarted(&store).load().private_app.unwrap();
        assert!(kept == "a" || kept == long);
        let left = fs::read_dir(dir.path().join("nested")).unwrap().map(|entry| entry.unwrap().file_name());
        assert!(left.into_iter().all(|name| name == "settings.json" || name == UNREADABLE_COPY));
    }

    #[cfg(unix)]
    #[test]
    fn no_file_a_save_makes_is_ever_open_to_more_readers_than_the_settings() {
        use std::os::unix::fs::PermissionsExt;
        use std::sync::atomic::{AtomicBool, Ordering};
        let (dir, store) = store();
        written(&store);
        mode(&store.path, 0o600);
        let folder = dir.path().join("nested");
        let copy = folder.join(UNREADABLE_COPY);
        let done = AtomicBool::new(false);
        let open_to_others = |entry: io::Result<fs::DirEntry>| {
            let found = entry.and_then(|entry| Ok((entry.file_name(), entry.metadata()?.permissions().mode() & 0o077)));
            found.ok().filter(|(_, others)| *others != 0)
        };
        let seen = std::thread::scope(|scope| {
            let watcher = scope.spawn(|| {
                let mut seen = Vec::new();
                while !done.load(Ordering::Relaxed) {
                    seen.extend(fs::read_dir(&folder).unwrap().filter_map(open_to_others));
                }
                seen
            });
            for _ in 0..30 {
                let _ = fs::remove_file(&copy);
                fs::write(&store.path, "{").unwrap();
                restarted(&store).save(&guarded()).unwrap();
            }
            done.store(true, Ordering::Relaxed);
            watcher.join().unwrap()
        });
        assert!(seen.is_empty(), "{seen:?}");
    }

    #[test]
    fn choices_that_cannot_be_read_hear_send_and_approve_nothing() {
        let (_dir, store) = store();
        written(&store);
        fs::write(&store.path, "{").unwrap();
        let loaded = restarted(&store).load();
        assert!(!loaded.voice_approvals && !loaded.check_updates);
        assert_eq!(loaded.voice_source, Some(VoiceSource::Dictation));
    }

    /// Runs again as a child whose files may only be so long, which stands in for a full disk.
    #[cfg(unix)]
    #[test]
    fn a_save_that_runs_out_of_room_leaves_the_settings_as_they_were() {
        use std::os::unix::process::CommandExt;
        const FILE: &str = "OPENSKYDIVE_TEST_FULL_DISK";
        if let Some(path) = std::env::var_os(FILE) {
            let store = FileStore::new(path.into());
            assert!(store.load().private_mode);
            assert!(store.save(&Settings::default()).is_err());
            assert!(store.mark_setup_seen().is_err());
            store.move_work_in_background();
            return;
        }
        let before = r#"{"privateMode":true,"privateApp":"Mail","workInBackground":true}"#;
        let a_little_room = before.len() as libc::rlim_t + 5;
        for (room, folder) in [(0, 0o700), (a_little_room, 0o700), (a_little_room, 0o500)] {
            let (dir, store) = store();
            written(&store);
            fs::write(&store.path, before).unwrap();
            mode(&dir.path().join("nested"), folder);
            let mut child = std::process::Command::new(std::env::current_exe().unwrap());
            child.args(["--exact", "settings::tests::a_save_that_runs_out_of_room_leaves_the_settings_as_they_were"]);
            child.env(FILE, &store.path);
            // SAFETY: both calls are async-signal-safe and change only the child.
            unsafe {
                child.pre_exec(move || {
                    libc::signal(libc::SIGXFSZ, libc::SIG_IGN);
                    let limit = libc::rlimit { rlim_cur: room, rlim_max: room };
                    match libc::setrlimit(libc::RLIMIT_FSIZE, &limit) {
                        0 => Ok(()),
                        _ => Err(io::Error::last_os_error()),
                    }
                });
            }
            let ran = child.output().unwrap();
            mode(&dir.path().join("nested"), 0o700);
            assert!(ran.status.success(), "{}", String::from_utf8_lossy(&ran.stdout));
            assert_eq!(fs::read_to_string(&store.path).unwrap(), before, "{room} {folder:o}");
            assert_eq!(fs::read_dir(dir.path().join("nested")).unwrap().count(), 1, "no half-written file stays");
        }
    }

    #[cfg(unix)]
    #[test]
    fn a_save_follows_a_link_and_keeps_who_may_read_the_file() {
        use std::os::unix::fs::{symlink, PermissionsExt};
        let (dir, store) = store();
        written(&store);
        let real = dir.path().join("dotfiles.json");
        fs::rename(&store.path, &real).unwrap();
        fs::set_permissions(&real, fs::Permissions::from_mode(0o600)).unwrap();
        symlink(&real, &store.path).unwrap();
        store.save(&Settings::default()).unwrap();
        assert!(fs::symlink_metadata(&store.path).unwrap().is_symlink());
        assert_eq!(fs::read(&real).unwrap(), fs::read(&store.path).unwrap());
        assert_eq!(fs::metadata(&real).unwrap().permissions().mode() & 0o777, 0o600);
        assert_eq!(store.load(), Settings::default());
    }

    #[cfg(unix)]
    #[test]
    fn the_copy_of_a_file_only_the_person_may_read_is_as_private() {
        use std::os::unix::fs::PermissionsExt;
        let (_dir, store) = store();
        written(&store);
        fs::write(&store.path, "{").unwrap();
        fs::set_permissions(&store.path, fs::Permissions::from_mode(0o600)).unwrap();
        store.save(&Settings::default()).unwrap();
        let copy = fs::metadata(store.path.with_file_name(UNREADABLE_COPY)).unwrap();
        assert_eq!(copy.permissions().mode() & 0o777, 0o600);
    }

    #[test]
    fn a_file_made_read_only_is_neither_replaced_nor_copied() {
        let (_dir, store) = store();
        for text in [written(&store), "{".into()] {
            fs::write(&store.path, &text).unwrap();
            let open = fs::metadata(&store.path).unwrap().permissions();
            let mut locked = open.clone();
            locked.set_readonly(true);
            fs::set_permissions(&store.path, locked).unwrap();
            assert!(store.save(&Settings::default()).is_err());
            assert_eq!(fs::read_to_string(&store.path).unwrap(), text);
            assert!(!store.path.with_file_name(UNREADABLE_COPY).exists());
            fs::set_permissions(&store.path, open).unwrap();
        }
    }

    #[test]
    fn a_full_file_from_an_older_version_loads_as_it_did_and_survives_a_round_trip() {
        let (_dir, store) = store();
        written(&store);
        let older = r#"{
            "model": {"provider": "ollama", "model": "qwen3-vl"}, "customAddress": "http://127.0.0.1:9/v1",
            "taskModel": "configured", "appearance": "popover", "showMascot": false, "defaultView": "panel",
            "micOn": false, "confirmRisky": false, "confirmAll": true, "pauseOnInput": false,
            "voiceSource": "qwen", "language": "zh-CN", "backgroundInput": true, "privateMode": false,
            "privateApp": "Mail", "keepHistory": false, "mcpEnabled": true, "shortcuts": {"pause": "Ctrl+Alt+K"},
            "showShortcutHints": false, "checkUpdates": false, "aSwitchSinceRemoved": true
        }"#;
        fs::write(&store.path, older).unwrap();
        let expected = Settings {
            model: ModelRef::parse("ollama/qwen3-vl").unwrap(),
            custom_address: Some("http://127.0.0.1:9/v1".into()),
            show_mascot: false,
            mic_on: false,
            confirm_risky: false,
            confirm_all: true,
            pause_on_input: false,
            voice_source: Some(VoiceSource::Qwen),
            language: Language::SimplifiedChinese,
            background_input: true,
            private_app: Some("Mail".into()),
            keep_history: false,
            mcp_enabled: true,
            shortcuts: BTreeMap::from([("pause".into(), "Ctrl+Alt+K".into())]),
            show_shortcut_hints: false,
            check_updates: false,
            ..Settings::default()
        };
        assert_eq!(store.load(), expected);
        store.save(&store.load()).unwrap();
        assert_eq!(store.load(), expected);
    }

    #[test]
    fn a_file_from_an_older_version_keeps_what_it_has_and_fills_the_rest() {
        let (_dir, store) = store();
        store.save(&Settings::default()).unwrap();
        fs::write(&store.path, r#"{"keepHistory":false,"someRemovedField":1}"#).unwrap();
        let loaded = store.load();
        assert!(!loaded.keep_history);
        assert_eq!(loaded.model, Settings::default().model);
    }

    /// "Start while I am still speaking" is gone: a file that still has it, on or off, is a whole file, not a damaged one.
    #[test]
    fn a_file_with_the_removed_early_start_switch_loads_whole_and_the_next_save_drops_it() {
        let (_dir, store) = store();
        for value in ["true", "false", "null", "\"yes\""] {
            let file = format!(r#"{{"voiceSource":"gemini","confirmAll":true,"earlyStart":{value}}}"#);
            let Parsed::Whole(loaded) = parse(file.as_bytes()) else { panic!("{file} was read as damaged") };
            let expected = Settings { voice_source: Some(VoiceSource::Gemini), confirm_all: true, ..Settings::default() };
            assert_eq!(loaded, expected);
            written(&store);
            fs::write(&store.path, file).unwrap();
            assert_eq!(store.load(), expected);
            store.save(&store.load()).unwrap();
            assert!(!fs::read_to_string(&store.path).unwrap().contains("earlyStart"));
            assert_eq!(store.load(), expected);
        }
    }

    #[test]
    fn shortcut_hints_are_shown_unless_switched_off_even_in_an_older_file() {
        let (_dir, store) = store();
        store.save(&Settings::default()).unwrap();
        fs::write(&store.path, r#"{"appearance":"popover"}"#).unwrap();
        assert!(store.load().show_shortcut_hints);
        let json = serde_json::to_value(Settings::default()).unwrap();
        assert_eq!(json["showShortcutHints"], true);
    }

    #[test]
    fn update_checks_are_on_unless_switched_off_even_in_an_older_file() {
        let (_dir, store) = store();
        store.save(&Settings::default()).unwrap();
        fs::write(&store.path, r#"{"appearance":"popover","showShortcutHints":false}"#).unwrap();
        let loaded = store.load();
        assert!(loaded.check_updates);
        assert!(!loaded.show_shortcut_hints);
        let off = Settings {
            check_updates: false,
            ..Settings::default()
        };
        store.save(&off).unwrap();
        assert!(!store.load().check_updates);
        assert_eq!(serde_json::to_value(&off).unwrap()["checkUpdates"], false);
    }

    #[test]
    fn approving_by_voice_is_on_by_default_and_in_files_from_before_it_and_stays_off_once_turned_off() {
        assert!(Settings::default().voice_approvals);
        let (_dir, store) = store();
        store.save(&Settings::default()).unwrap();
        fs::write(&store.path, r#"{"micOn": false}"#).unwrap();
        assert!(store.load().voice_approvals);
        let off = Settings {
            voice_approvals: false,
            ..Settings::default()
        };
        store.save(&off).unwrap();
        assert!(!store.load().voice_approvals);
        assert_eq!(serde_json::to_value(&off).unwrap()["voiceApprovals"], false);
    }

    fn talking_to_qwen() -> Settings {
        Settings {
            voice_source: Some(VoiceSource::Qwen),
            voice_on: Some(true),
            voice_pictures: BTreeMap::from([(VoiceSource::Qwen, VoicePictures { task: true, idle: false })]),
            ..Settings::default()
        }
    }

    #[test]
    fn cloud_voice_as_it_was_left_is_loaded_back_and_an_older_file_has_no_choice() {
        let (_dir, store) = store();
        store.save(&talking_to_qwen()).unwrap();
        assert_eq!(store.load(), talking_to_qwen());
        let json = serde_json::to_value(talking_to_qwen()).unwrap();
        assert_eq!(json["voiceOn"], true);
        assert_eq!(json["voicePictures"], serde_json::json!({"qwen": {"task": true, "idle": false}}));
        fs::write(&store.path, r#"{"voiceSource":"qwen","keepHistory":false}"#).unwrap();
        let older = store.load();
        assert_eq!((older.voice_source, older.voice_on, older.keep_history), (Some(VoiceSource::Qwen), None, false));
        assert!(older.voice_pictures.is_empty());
        fs::write(&store.path, r#"{"privateMode":true,"voicePictures":{"later":{"task":true,"idle":true}}}"#).unwrap();
        assert!(store.load().private_mode && store.load().voice_pictures.is_empty());
    }

    #[test]
    fn private_mode_and_another_voice_end_the_choices_for_cloud_voice() {
        let before = talking_to_qwen();
        assert_eq!(before.clone().with_voice_consent_since(&before), before);
        let private = Settings { private_mode: true, ..before.clone() }.with_voice_consent_since(&before);
        assert!(private.voice_on.is_none() && private.voice_pictures.is_empty());
        let off = Settings { private_mode: true, voice_on: Some(false), ..before.clone() };
        assert_eq!(off.with_voice_consent_since(&before).voice_on, Some(false), "turned off stays off");
        let other = Settings { voice_source: Some(VoiceSource::Gemini), ..before.clone() }.with_voice_consent_since(&before);
        assert_eq!((other.voice_on, other.voice_pictures), (None, before.voice_pictures));
    }

    #[test]
    fn the_switch_is_kept_for_the_voice_in_use_only() {
        let unset = Settings { voice_on: None, ..talking_to_qwen() };
        let on = |settings: Settings, source| settings.with_voice_on(source).map(|kept| kept.voice_on);
        assert_eq!(on(unset.clone(), Some(VoiceSource::Qwen)), Ok(Some(true)));
        assert!(on(unset, Some(VoiceSource::Gemini)).is_err());
        assert_eq!(on(talking_to_qwen(), None), Ok(Some(false)));
        assert_eq!(on(Settings::default(), Some(VoiceSource::Gemini)), Ok(Some(true)));
        assert!(on(Settings::default(), Some(VoiceSource::OpenAi)).is_err());
    }

    #[test]
    fn picking_gemini_where_it_is_the_voice_already_keeps_it_turned_off() {
        let off = Settings { voice_on: Some(false), ..Settings::default() };
        let picked = Settings { voice_source: Some(VoiceSource::Gemini), ..off.clone() };
        assert_eq!(picked.with_voice_consent_since(&off).voice_on, Some(false));
    }

    #[test]
    fn a_window_that_read_the_settings_earlier_brings_back_no_older_voice_choice_or_mode() {
        let stale = talking_to_qwen();
        let private = Settings { private_mode: true, ..stale.clone() }.from_window(&stale).with_voice_consent_since(&stale);
        let saved = Settings { keep_history: false, ..stale }.from_window(&private).with_voice_consent_since(&private);
        assert!(!saved.private_mode && !saved.keep_history);
        assert_eq!((saved.voice_on, saved.voice_pictures.len()), (None, 0));
        let dry = Settings { mode: OverlayMode::Dry, ..Settings::default() };
        assert_eq!(Settings::default().from_window(&dry).mode, OverlayMode::Dry);
        let seen = Settings { setup_seen: true, ..Settings::default() };
        assert!(Settings::default().from_window(&seen).setup_seen && seen.clone().from_window(&Settings::default()).setup_seen);
    }

    #[test]
    fn the_interface_follows_the_system_until_a_language_is_picked_and_is_kept_separately_from_speech() {
        let (_dir, store) = store();
        written(&store);
        fs::write(&store.path, r#"{"language":"zh-CN"}"#).unwrap();
        let mut settings = store.load();
        assert_eq!(settings.ui_language, UiLanguage::System);
        settings.ui_language = UiLanguage::SimplifiedChinese;
        settings.language = Language::Auto;
        store.save(&settings).unwrap();
        assert_eq!(store.load(), settings);
        assert_eq!(serde_json::to_value(&settings).unwrap()["uiLanguage"], "zh-CN");
        let future: Settings = serde_json::from_str(r#"{"uiLanguage":"fr","privateMode":true}"#).unwrap();
        assert_eq!((future.ui_language, future.private_mode), (UiLanguage::System, true));
    }

    #[test]
    fn a_new_installation_writes_that_no_interface_language_was_picked_and_an_older_english_stays() {
        let (_dir, store) = store();
        store.save(&Settings::default()).unwrap();
        assert_eq!(serde_json::to_value(store.load()).unwrap()["uiLanguage"], "system");
        written(&store);
        fs::write(&store.path, r#"{"uiLanguage":"en"}"#).unwrap();
        let kept = store.load();
        store.save(&kept).unwrap();
        assert_eq!(store.load().ui_language, UiLanguage::English);
    }

    #[test]
    fn every_interface_language_the_picker_lists_is_kept() {
        let listed: serde_json::Map<String, serde_json::Value> =
            serde_json::from_str(include_str!("../../src/i18n/locales.json")).unwrap();
        assert!(listed.contains_key("en"));
        for tag in listed.keys() {
            let settings: Settings = serde_json::from_value(serde_json::json!({ "uiLanguage": tag })).unwrap();
            assert_eq!(serde_json::to_value(&settings).unwrap()["uiLanguage"], tag.as_str());
        }
    }

    #[test]
    fn my_language_is_automatic_by_default_in_files_from_before_it_and_from_a_newer_version() {
        assert_eq!(Settings::default().language, Language::Auto);
        let older: Settings = serde_json::from_str(r#"{"privateMode":true}"#).unwrap();
        assert_eq!(older.language, Language::Auto);
        let newer: Settings = serde_json::from_str(r#"{"privateMode":true,"language":"tlh"}"#).unwrap();
        assert_eq!((newer.language, newer.private_mode), (Language::Auto, true));
        let picked: Settings = serde_json::from_str(r#"{"language":"zh-CN"}"#).unwrap();
        assert_eq!(picked.language, Language::SimplifiedChinese);
        assert_eq!(serde_json::to_value(&picked).unwrap()["language"], "zh-CN");
        assert_eq!(serde_json::to_value(Settings::default()).unwrap()["language"], "auto");
    }

    #[test]
    fn a_private_mode_file_from_before_the_shared_app_loads_into_private_mode_with_no_app_picked() {
        let (_dir, store) = store();
        store.save(&Settings::default()).unwrap();
        let older = r#"{
            "model": {"provider": "openrouter", "model": "anthropic/claude-haiku-5.5"},
            "appearance": "pill", "defaultView": "pill", "micOn": true, "confirmRisky": true,
            "confirmAll": false, "pauseOnInput": true, "privateMode": true, "keepHistory": true,
            "mcpEnabled": false, "shortcuts": {}, "showShortcutHints": true
        }"#;
        fs::write(&store.path, older).unwrap();
        let loaded = store.load();
        assert_eq!(loaded.model.to_string(), "openrouter/anthropic/claude-haiku-5.5");
        assert!(loaded.private_mode);
        assert_eq!(loaded.private_app, None);
        assert_eq!(loaded.shared_app(), Some(""));
    }

    #[test]
    fn only_private_mode_limits_the_agent_to_the_picked_app() {
        let picked = Settings {
            private_app: Some("Mail".into()),
            ..Settings::default()
        };
        assert_eq!(picked.shared_app(), None);
        let private = Settings {
            private_mode: true,
            ..picked
        };
        assert_eq!(private.shared_app(), Some("Mail"));
    }

    #[test]
    fn private_mode_counts_from_the_edit_by_hand_and_until_it_is_no_longer_in_force() {
        let (open, private) = (Settings::default(), Settings { private_mode: true, ..Settings::default() });
        let in_force = InForce::new(open.clone());
        assert!(!in_force.is_behind(&open) && !in_force.is_private(&open) && !in_force.hides_history(&open));
        assert!(in_force.is_behind(&private) && in_force.is_private(&private) && in_force.hides_history(&private));
        assert!(in_force.hides_history(&Settings { keep_history: false, ..open.clone() }));
        assert_eq!(in_force.replace(&private), open);
        assert_eq!(in_force.get(), private);
        assert!(in_force.is_private(&open) && in_force.hides_history(&open), "the bar still says private");
    }

    #[test]
    fn private_mode_allows_an_agent_of_its_one_app_only_and_without_it_any_is_allowed() {
        let all = Settings::default();
        let share = |app: Option<&str>| Settings { private_mode: true, private_app: app.map(String::from), ..all.clone() };
        for (started_with, settings, allowed) in [
            (None, share(Some("Mail")), false),
            (None, share(None), false),
            (Some("Mail"), share(Some("Notes")), false),
            (Some("Mail"), share(None), false),
            (Some("Mail"), share(Some("Mail")), true),
            (Some("Mail"), all.clone(), true),
            (None, all.clone(), true),
        ] {
            assert_eq!(settings.allows(started_with), allowed, "{started_with:?} with {:?}", settings.shared_app());
        }
    }

    #[test]
    fn a_change_the_bridge_reads_at_start_restarts_it_and_others_do_not() {
        let before = Settings::default();
        let changed = [
            Settings {
                confirm_risky: true,
                ..before.clone()
            },
            Settings {
                confirm_all: true,
                ..before.clone()
            },
            Settings {
                pause_on_input: false,
                ..before.clone()
            },
            Settings {
                private_mode: true,
                ..before.clone()
            },
            Settings {
                model: ModelRef {
                    provider: "ollama".into(),
                    model: "qwen3-vl".into(),
                },
                ..before.clone()
            },
        ];
        for after in &changed {
            assert!(before.restarts_bridge(after), "{after:?}");
        }
        let unpicked = Settings {
            private_mode: true,
            ..before.clone()
        };
        let picked = Settings {
            private_app: Some("Mail".into()),
            ..unpicked.clone()
        };
        assert!(unpicked.restarts_bridge(&picked));
        let unread = [
            // It goes with each task.
            Settings {
                mode: OverlayMode::Dry,
                ..before.clone()
            },
            // Read when the person opens the bar.
            Settings {
                voice_on: Some(true),
                ..before.clone()
            },
            Settings {
                voice_pictures: talking_to_qwen().voice_pictures,
                ..before.clone()
            },
            Settings {
                show_mascot: false,
                ..before.clone()
            },
            Settings {
                private_app: Some("Mail".into()),
                ..before.clone()
            },
            // The overlay reads it, and gives it to the bridge when cloud voice is turned on.
            Settings {
                voice_approvals: false,
                ..before.clone()
            },
            // The core puts it on each request and on cloud voice turned on, from the file as it is then.
            Settings {
                language: Language::English,
                ..before.clone()
            },
        ];
        for after in &unread {
            assert!(!before.restarts_bridge(after), "{after:?}");
        }
    }

    #[test]
    fn background_input_defaults_off_and_restarts_only_the_windows_bridge() {
        let older: Settings = serde_json::from_str(r#"{"privateMode":true}"#).unwrap();
        assert_eq!(serde_json::to_value(&older).unwrap()["backgroundInput"], false);
        let picked: Settings = serde_json::from_str(r#"{"privateMode":true,"backgroundInput":true}"#).unwrap();
        assert_eq!(serde_json::to_value(&picked).unwrap()["backgroundInput"], true);
        assert_eq!(older.restarts_bridge(&picked), cfg!(windows));
        assert_eq!(picked.restarts_bridge(&older), cfg!(windows));
    }

    #[test]
    fn the_brain_is_off_by_default_and_never_in_private_mode() {
        let before = Settings::default();
        assert_eq!(before.task_model, TaskModel::Configured);
        assert_eq!(before.brain(), None);
        let chosen = Settings {
            task_model: TaskModel::QwenOmni,
            ..before.clone()
        };
        assert_eq!(chosen.brain(), Some(Brain::QwenOmni));
        assert!(before.restarts_bridge(&chosen));
        let private = Settings {
            private_mode: true,
            ..chosen.clone()
        };
        assert_eq!(private.brain(), None);
        // Already in Private mode: picking the brain changes nothing the bridge reads.
        let private_before = Settings {
            private_mode: true,
            ..before.clone()
        };
        assert!(!private_before.restarts_bridge(&private));
    }

    #[test]
    fn every_switch_between_modes_needs_a_new_bridge() {
        let with = |task_model| Settings { task_model, ..Settings::default() };
        let modes = [TaskModel::Configured, TaskModel::QwenOmni, TaskModel::GeminiLive];
        for from in modes {
            for to in modes {
                assert_eq!(with(from).restarts_bridge(&with(to)), from != to, "{from:?} to {to:?}");
            }
        }
    }

    #[test]
    fn streaming_is_saved_under_the_bridges_own_name_and_loaded_back() {
        let (_dir, store) = store();
        let chosen = Settings { task_model: TaskModel::GeminiLive, ..Settings::default() };
        store.save(&chosen).unwrap();
        assert_eq!(serde_json::to_value(&chosen).unwrap()["taskModel"], Brain::GeminiLive.id());
        assert_eq!(store.load(), chosen);
    }

    #[test]
    fn the_task_model_is_stored_by_name_and_an_older_file_keeps_the_configured_model() {
        let (_dir, store) = store();
        let chosen = Settings {
            task_model: TaskModel::QwenOmni,
            ..Settings::default()
        };
        store.save(&chosen).unwrap();
        let text = fs::read_to_string(&store.path).unwrap();
        assert!(text.contains(r#""taskModel": "qwen-omni""#), "{text}");
        assert_eq!(store.load(), chosen);
        fs::write(&store.path, r#"{"micOn": false}"#).unwrap();
        assert_eq!(store.load().task_model, TaskModel::Configured);
        // A value from a newer version is the configured model, and the rest of the file is kept.
        fs::write(&store.path, r#"{"privateMode": true, "taskModel": "some-later-brain"}"#).unwrap();
        let later = store.load();
        assert_eq!(later.task_model, TaskModel::Configured);
        assert!(later.private_mode);
    }

    #[test]
    fn the_picked_app_is_saved_and_loaded_back() {
        let (_dir, store) = store();
        let settings = Settings {
            private_mode: true,
            private_app: Some("Mail".into()),
            ..Settings::default()
        };
        store.save(&settings).unwrap();
        assert_eq!(store.load(), settings);
        let json = serde_json::to_value(Settings::default()).unwrap();
        assert_eq!(json["privateApp"], serde_json::Value::Null);
    }

    #[test]
    fn the_file_never_holds_an_api_key() {
        let (_dir, store) = store();
        store.save(&Settings::default()).unwrap();
        let text = fs::read_to_string(&store.path).unwrap().to_lowercase();
        assert!(!text.contains("key"), "{text}");
    }
}
