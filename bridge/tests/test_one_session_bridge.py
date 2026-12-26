"""One Gemini Live session in the whole bridge: who gets it, and a spoken task through cloud voice and DeepAgent."""


from openskydive_bridge import __main__ as bridge_main
from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.one_session import MARK, OneSession, SessionBrain, SessionVoice

from .fake_gemini_live import Call, gemini, speech
from .jiuwen_stand_ins import Connection
from .test_jiuwen_agent import needs_computer_use  # noqa: F401 - a fixture
from .test_one_session import KEY, until
from .voice_stand_ins import voice_app

FIRST, WHOLE = "Open Calculator, and", "Open Calculator, and add 5 and 6."


def _set(monkeypatch, **env):
    for name in ("OPENSKYDIVE_BRAIN", "OPENSKYDIVE_AGENT", "GEMINI_API_KEY", "DASHSCOPE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)


def _args(*argv):
    return bridge_main._arguments(list(argv))


def _voice(args, session):
    return bridge_main._live_voice(args, session)(None, lambda event: None).providers["gemini"]()


def test_the_voice_and_the_brain_get_the_same_session(monkeypatch):
    _set(monkeypatch, OPENSKYDIVE_BRAIN="gemini-live", GEMINI_API_KEY=KEY)
    session = bridge_main._one_session(_args())
    assert isinstance(_voice(_args(), session), SessionVoice)
    brain = bridge_main._agent(_args(), session, None)._shared_wire()
    assert isinstance(brain, SessionBrain) and brain._session is session is _voice(_args(), session)._session


def test_every_other_choice_leaves_the_voice_on_a_connection_of_its_own(monkeypatch):
    for argv, env in (((), {}), ((), {"OPENSKYDIVE_BRAIN": "qwen-omni"}), ((), {"OPENSKYDIVE_BRAIN": "gemini"}),
                      (("--private-app", "Mail"), {"OPENSKYDIVE_BRAIN": "gemini-live"}),
                      ((), {"OPENSKYDIVE_BRAIN": "gemini-live", "OPENSKYDIVE_AGENT": "classic"})):
        _set(monkeypatch, GEMINI_API_KEY=KEY, **env)
        assert bridge_main._one_session(_args(*argv)) is None
        assert type(_voice(_args(*argv), None)) is GeminiLive
    _set(monkeypatch, OPENSKYDIVE_BRAIN="gemini-live")
    assert bridge_main._one_session(_args()) is None  # no key: the task says what to do
    _set(monkeypatch, OPENSKYDIVE_BRAIN="gemini-live", GEMINI_API_KEY=KEY)
    assert bridge_main._one_session(_args("--fake")) is None


def desk():
    """A driver whose Calculator runs once it was opened."""
    opened = []

    def answer(name, inputs):
        if "list_apps" in inputs["code"]:
            return "[app=1 'Calculator' (running) · 1 window 'Calculator']" if opened else "[app=0 'Dock' (running) · 0 windows]"
        if "computer.app(" not in inputs["code"]:
            return "ok"  # the driver getting ready opens nothing
        opened.append(inputs["title"])
        return 'Window 0: "Calculator", App: "Calculator"\nTree: full\n3 button 5'

    return answer


class Hands:
    """The model: takes the sentence as a request, opens Calculator and adds."""

    def __init__(self):
        self.asked = []
        self.rest = [Call("apps"), Call("type", {"app": 1, "text": "5+6=", "title": "Type the sum"}),
                     Call("finish", {"answer": "It is 11."})]

    def __call__(self, turn):
        if not turn.text.startswith(MARK):
            return [Call("start_task", {"text": "x"})]
        self.asked.append(turn)
        if len(self.asked) == 1:
            return [Call("open", {"app_name": "Calculator", "title": "Open Calculator"})]
        return [self.rest.pop(0)]


async def test_one_session_hears_the_sentence_and_does_the_task(needs_computer_use):  # noqa: F811
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    model, connection = Hands(), Connection(desk())
    async with gemini(model) as server:
        env = {"OPENSKYDIVE_BRAIN": "gemini-live", "OPENSKYDIVE_RUN_LOGS": "off", "OPENSKYDIVE_LOCATE": "off",
               "GEMINI_API_KEY": KEY}
        session = OneSession(env, server.url)
        agent = JiuwenAgent(env, session.brain)
        agent._agent = agent._build()
        agent._agent.toolkit.connection = connection
        app = await voice_app(agent)
        app.live._factory = session.voice
        await app.live._connect()

        def ran(title):
            return any(inputs.get("title") == title for _, inputs in connection.calls)

        try:
            await app.live.speech_start()
            app.live._spotter.partial = FIRST
            await app.live.audio(speech(FIRST))
            await app.live.audio(speech(" add 5 and 6."))
            assert not app.of("voice_request") and not app.session._running()  # the sentence is not over
            app.live._spotter.final = WHOLE
            await app.live.speech_end()
            await until(lambda: app.of("done") or app.of("failed"), 10)
            assert not app.of("failed") and app.of("done")[0].fields["summary"] == "It is 11."
            assert ran("Open Calculator") and ran("Type the sum") and not server.wrong
            assert len(app.of("voice_request")) == 1
        finally:
            await app.session.close()
            await agent.close()
