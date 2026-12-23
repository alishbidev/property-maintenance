import json
from pathlib import Path

import pytest
from test_ai_engine import FakeModel
from test_docs_links import anchors

from property_ai.clients import ModelUnavailable
from property_ai.docs_answers import DocsAnswer, DocsAssistant, Source
from property_ai.docs_search import ALWAYS, LEFT_OUT, ROOT, DocsIndex, Section, load_sections, split_page
from property_ai.evaluate_docs import CASES, passed

PAGE = """# Shop guide

Intro.

## Returns

A return is accepted within **30 days**. The shop pays the postage.

```sh
# not a heading
shop returns --list
```

## Opening hours

| Day | Hours |
| --- | --- |
| Monday | 9 to 17 |
"""
INDEX = DocsIndex(split_page("docs/GUIDE.md", PAGE))


def reply(answer="Returns are accepted for 30 days.", quote="accepted within 30 days", passage=1, status="answered"):
    quotes = [{"passage": passage, "text": quote}] if quote else []
    return json.dumps({"status": status, "quotes": quotes, "answer": answer})


def ask(*replies, question="How long can I return something?", **options):
    model = FakeModel(*replies)
    return DocsAssistant(model, INDEX, **options).ask(question), model


def test_pages_are_split_at_headings_but_not_at_comments_in_code():
    assert [s.heading for s in INDEX.sections] == ["Shop guide", "Returns", "Opening hours"]
    assert "shop returns --list" in INDEX.sections[1].text
    assert INDEX.sections[2].url.endswith("/docs/GUIDE.md#opening-hours")


def test_every_section_of_the_real_documents_has_a_working_link():
    sections = load_sections()
    assert len(sections) > 40
    for path in {s.path for s in sections}:
        assert {s.anchor for s in sections if s.path == path} <= anchors(ROOT / path)


def test_the_scores_are_left_out_and_the_limits_are_always_included():
    sections = load_sections()
    keys = {s.key for s in sections}
    assert keys >= ALWAYS and not keys & LEFT_OUT
    for name in LEFT_OUT:  # a renamed heading must not quietly bring them back
        path, _, anchor = name.partition("#")
        assert anchor in {s.anchor for s in split_page(path, (ROOT / path).read_text(encoding="utf-8"))}
    assert {s.key for s in DocsIndex(sections).search("Tell me about the weather")} >= ALWAYS


def test_search_matches_word_forms_and_ignores_common_words():
    assert INDEX.search("returning")[0].heading == "Returns"
    assert INDEX.search("what is the") == []


def test_answer_shows_its_source():
    answer, model = ask(reply())
    assert (answer.status, answer.text) == ("answered", "Returns are accepted for 30 days.")
    assert answer.sources[0].label == "Shop guide → Returns" and answer.sources[0].quote == "accepted within 30 days"
    assert "[Passage 1: Shop guide → Returns]" in model.seen[0][1]["content"]


@pytest.mark.parametrize("bad, reason", [
    (reply(quote="accepted within 60 days"), "not in passage"),
    (reply(quote="accepted ... 30 days ... the shop refuses"), "not in passage"),
    (reply(quote="pays the postage ... accepted within 30 days"), "not in passage"),  # the wrong order
    (reply(quote="ccepted within 30 day"), "not in passage"),  # must match whole words
    (reply(quote="30 days"), "too short"),
    (reply(quote=""), "Quote the passage"),
    (reply(passage=9), "no passage 9"),
    (reply(answer="Returns are accepted for 45 days."), "45"),
    (reply(answer=""), "empty"),
    ("Sure! 30 days.", "not a JSON object")])
def test_an_answer_the_documents_do_not_support_is_never_shown(bad, reason):
    answer, model = ask(bad, bad)
    assert answer.status == "unchecked" and answer.sources == [] and answer.related
    assert "45" not in answer.text and "Returns are" not in answer.text
    assert reason in model.seen[1][-1]["content"]
    fixed, _ = ask(bad, reply())
    assert fixed.status == "answered" and fixed.attempts == 2


def test_a_quote_may_skip_words_and_formatting():
    assert ask(reply(quote="A return is accepted … The shop pays the postage"))[0].status == "answered"
    guide = DocsIndex(split_page("docs/G.md", "# Returns replace whole orders\n\n## Rules\n\nReturns take 30 days."))
    title = FakeModel(reply(answer="Whole orders are replaced.", quote="Returns replace whole orders"))
    assert DocsAssistant(title, guide).ask("returns?").status == "answered"  # the model sees the title as well


def test_not_covered_offers_the_closest_sections():
    answer, _ = ask(reply(status="not_covered", answer="", quote=""))
    assert answer.status == "not_covered" and answer.sources == [] and answer.related[0].label.endswith("Returns")


def test_a_stated_limit_answers_no():
    key = sorted(ALWAYS)[0]
    path, _, anchor = key.partition("#")
    index = DocsIndex([*INDEX.sections, Section(path, "Limits", "Limits", anchor, "Only the north side is covered.")])
    not_covered = reply(status="not_covered", answer="", quote="")
    model = FakeModel(not_covered, reply(answer="No, only the north side.", quote="Only the north side"))
    answer = DocsAssistant(model, index).ask("Are returns from the south side covered?")
    assert (answer.status, answer.text, answer.attempts) == ("answered", "No, only the north side.", 2)
    invented = reply(answer="No.", quote="The south side is closed")
    answer = DocsAssistant(FakeModel(not_covered, invented, invented), index).ask("Are returns from the south covered?")
    assert (answer.status, answer.text, answer.sources) == ("not_covered", "The documents don't cover that.", [])


def test_a_question_that_matches_nothing_never_reaches_the_model():
    answer, model = ask(question="Zebra?")
    assert answer.status == "not_covered" and model.seen == []
    assert "under" in ask(question="return " * 200)[0].text


def test_model_failure_is_a_clear_state_and_every_question_is_logged(tmp_path):
    log = tmp_path / "audit" / "requests.jsonl"
    assert ask(ModelUnavailable("busy"), audit_file=log)[0].status == "error"
    assert "RuntimeError" in ask(RuntimeError("secret detail"), audit_file=log)[0].text
    records = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [r["status"] for r in records] == ["error", "error"] and records[0]["kind"] == "documents"


def test_scoring():
    def answer(status, text="", path="docs/A.md"):
        return DocsAnswer(request_id="1", question="", status=status, text=text,
                          sources=[Source(label="", path=path, url="")])
    covered = {"source": ["docs/A.md"], "facts": ["\\b30\\b"]}
    assert passed(covered, answer("answered", "It is 30 days"))
    assert not passed(covered, answer("answered", "It is 300 days"))
    assert not passed(covered, answer("answered", "It is 30 days", "docs/B.md"))
    assert not passed(covered, answer("not_covered"))
    assert passed({"source": [], "facts": []}, answer("not_covered"))
    assert not passed({"source": [], "facts": []}, answer("answered", "Sure"))


def test_the_question_file_is_sound():
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    assert len({c["id"] for c in cases}) == len({c["question"] for c in cases}) == len(cases)
    assert all((Path(ROOT) / source).exists() for c in cases for source in c["source"])
