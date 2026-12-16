"""A message being answered counts once against the day's limit (found when the suite ran on four cores, 16 Dec).

The engine stores and commits the visitor's message before the model is asked (db.free), and the web chat also kept
it among the answers in flight: while the model thought, the message counted twice. A visitor near the business's day
limit (and the site demo's) was refused while another visitor was being answered; under load the burst test of the
business's limit let two visitors through instead of three."""

import dataclasses
import threading

from joop.agent.llm import AgentReply
from joop.web import demo, webchat

from .conftest import FakeLLM
from .test_review_fixes_21 import ask_demo, say, site, site_chat  # noqa: F401 (fixtures)


class HeldFirst(FakeLLM):
    """The first answer waits until the test lets it go; the others come at once."""

    def __init__(self):
        super().__init__()
        self.asked, self.go, self.calls = threading.Event(), threading.Event(), 0

    def respond(self, system, messages, schema=None):
        self.calls += 1
        if self.calls == 1:
            self.asked.set()
            assert self.go.wait(10)
        return AgentReply("Здравствуйте!")


def _while_one_is_answered(start_first, ask_second, model):
    codes = []
    first = threading.Thread(target=lambda: codes.append(start_first()))
    first.start()
    try:
        assert model.asked.wait(10)  # the first message is stored and the model is thinking
        second = ask_second()
    finally:
        model.go.set()
        first.join(10)
    return codes + [second]


def test_a_visitor_is_not_refused_while_another_is_answered(site_chat, monkeypatch):
    monkeypatch.setattr(webchat, "PER_BUSINESS", 2)
    model = HeldFirst()
    with site_chat(model) as c:
        assert _while_one_is_answered(lambda: say(c, visitor="a" * 24), lambda: say(c, visitor="b" * 24), model) == [200, 200]
        assert say(c, visitor="c" * 24) == 429  # two messages today: the limit holds
    assert webchat._answering == {} or all(not v for v in webchat._answering.values())


def test_the_site_demo_counts_an_answer_in_flight_once(site, monkeypatch, rt):
    model = HeldFirst()
    rt.get_llm = lambda: model
    monkeypatch.setattr(site.app.state, "settings", dataclasses.replace(site.app.state.settings, site_demo_daily_limit=2))
    codes = _while_one_is_answered(lambda: ask_demo(site), lambda: ask_demo(site, "hotel"), model)
    assert codes == [200, 200] and ask_demo(site, "hotel") == 429
    assert not demo._answering
