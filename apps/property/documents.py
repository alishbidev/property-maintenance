"""Project documents: questions about how the project works, answered from its own documents with the source."""

import re

import streamlit as st
from shared import AUDIT_FILE, connection, connection_error, text

from property_ai.docs_answers import DocsAnswer, DocsAssistant, Source
from property_ai.docs_search import DocsIndex, load_sections
from property_ai.engine import MAX_QUESTION_CHARS

EXAMPLES = ["What does overdue mean here?", "Why are the newest six months left out of cost comparisons?",
            "Can the app change the data?"]


@st.cache_resource(show_spinner=False)
def index() -> DocsIndex:
    return DocsIndex(load_sections())


def quoted(quote: str) -> str:
    """The quote as plain text: its markdown would otherwise be drawn as tables, links or headings."""
    quote = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", quote)
    return " ".join(re.sub(r"[*`\\]", "", quote).split())


def show_sources(sources: list[Source]) -> None:
    by_section: dict[str, list[Source]] = {}
    for source in sources:
        by_section.setdefault(source.url, []).append(source)
    for url, group in by_section.items():
        st.markdown(f"[{group[0].label}]({url})")
        for source in group:
            if source.quote:
                st.text(f"“{quoted(source.quote)}”")


def show_answer(answer: DocsAnswer) -> None:
    words = text(answer.text)
    if answer.status == "answered":
        st.markdown(f"##### {words}")
        st.markdown("**From the documents**")
        show_sources(answer.sources)
    elif answer.status == "error":
        st.error(words, icon=":material/error:")
    else:
        st.info(words, icon=":material/help:")
        if answer.related:
            if answer.status == "not_covered":
                st.markdown("**The closest sections**, in case one helps:")
            show_sources(answer.related)
        st.page_link("ask.py", label="For figures, use Ask your data", icon=":material/query_stats:")
    st.caption(f"Request `{answer.request_id}` · {answer.seconds:.1f} s · {answer.tokens:,} tokens · `{answer.model}`")


st.title("Project documents")
st.caption("Ask how the project works or what a term means. An AI answers only from the project's documents, and each quote "
           "is checked against them. The AI can still misread a document, so read the quote.")

if "docs_question" not in st.session_state:
    st.session_state.docs_question = ""
for example in EXAMPLES:
    if st.button(example, type="tertiary"):
        st.session_state.docs_question, st.session_state.docs_submitted = example, True
with st.form("documents", border=False):
    st.text_input("Your question", key="docs_question", max_chars=MAX_QUESTION_CHARS,
                  placeholder="For example: What happens if a daily run is missed?")
    if st.form_submit_button("Ask", type="primary"):
        st.session_state.docs_submitted = True

if st.session_state.pop("docs_submitted", False) and st.session_state.docs_question.strip():
    with st.spinner("Reading the documents..."):
        try:
            st.session_state.docs_answer = DocsAssistant(connection()[1], index(), AUDIT_FILE).ask(
                st.session_state.docs_question)
        except Exception as error:  # signing in failed
            st.session_state.docs_answer = None
            connection_error(error)
if st.session_state.get("docs_answer"):
    st.divider()
    show_answer(st.session_state.docs_answer)
