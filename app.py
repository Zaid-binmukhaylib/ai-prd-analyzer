import re
import uuid
from pathlib import Path

import streamlit as st

from config import OUTPUT_DIR, TEMP_DIR, UPLOAD_DIR, WORKSPACE_RETENTION_DAYS
from document_processing_pipeline import process_document
from services import document_ai_services
from storage import document_cache
from utils.workspace_cleanup import purge_expired

st.set_page_config(page_title="AI PRD/BRD Analyzer", layout="wide")
st.title("محلّل مستندات المتطلبات (BRD / PRD)")
st.markdown(
    """
    <style>
    section[data-testid="stMain"] [data-testid="stMarkdownContainer"] {
        direction: rtl;
        text-align: right;
    }
    section[data-testid="stMain"] [data-testid="stMarkdownContainer"] h1,
    section[data-testid="stMain"] [data-testid="stMarkdownContainer"] h2,
    section[data-testid="stMain"] [data-testid="stMarkdownContainer"] h3,
    section[data-testid="stMain"] [data-testid="stMarkdownContainer"] h4,
    section[data-testid="stMain"] [data-testid="stMarkdownContainer"] h5,
    section[data-testid="stMain"] [data-testid="stMarkdownContainer"] h6,
    section[data-testid="stMain"] [data-testid="stMarkdownContainer"] ul,
    section[data-testid="stMain"] [data-testid="stMarkdownContainer"] ol {
        direction: rtl;
        text-align: right;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


_SOURCE_HEADING = re.compile(r"^[^\S\n]*#*[^\S\n]*النص المستخرج[^\S\n]*:?", re.MULTILINE)


def rtl(text: str) -> None:
    st.markdown(str(text))


def _split_source(answer: str) -> tuple[str, str]:
    match = _SOURCE_HEADING.search(str(answer))
    if match is None:
        return str(answer), ""
    return answer[: match.start()].rstrip(), answer[match.end() :].strip()


def render_answer(answer: str) -> None:
    body, source = _split_source(answer)
    rtl(body)
    if source:
        with st.expander("النص المستخرج"):
            rtl(source)


def _copy_panel(text: str) -> None:
    # st.code carries Streamlit's own copy button, which copies in the reader's
    # browser. The old win32 clipboard call wrote to the machine running the
    # server, so it only ever worked when that was the same machine.
    with st.expander("نسخ الإجابة"):
        st.code(text, language=None)


def _analyze_upload(uploaded_file):
    run_upload_directory = UPLOAD_DIR / uuid.uuid4().hex
    run_upload_directory.mkdir(parents=True)
    saved_path = run_upload_directory / Path(uploaded_file.name).name
    saved_path.write_bytes(uploaded_file.getbuffer())
    return process_document(str(saved_path))


def _clear_analysis_outputs() -> None:
    for key in (
        "result",
        "result_a",
        "result_b",
        "comparison",
        "document_summary",
        "chat_history",
    ):
        st.session_state.pop(key, None)


@st.cache_resource
def _purge_stale_workspace() -> int:
    # Streamlit reruns this script on every interaction; caching the resource
    # keeps the sweep to once per server start. The extraction cache is left
    # alone on purpose — it is small, and losing it means paying the API again.
    return purge_expired(
        [OUTPUT_DIR, TEMP_DIR, UPLOAD_DIR],
        WORKSPACE_RETENTION_DAYS,
    )


_purge_stale_workspace()

analysis_version = (
    document_cache.source_fingerprint(),
    Path(__file__).stat().st_mtime_ns,
)
if st.session_state.get("analysis_cache_version") != analysis_version:
    _clear_analysis_outputs()
    st.session_state["analysis_cache_version"] = analysis_version


with st.sidebar:
    mode = st.radio("الوضع", ["تحليل مستند", "مقارنة مستندين"])
    st.divider()

    if mode == "تحليل مستند":
        uploaded_file = st.file_uploader("اختر ملف PDF أو DOCX", type=["pdf", "docx"])
        process_clicked = st.button("تحليل المستند", disabled=uploaded_file is None)
    else:
        file_a = st.file_uploader("المستند (أ)", type=["pdf", "docx"], key="a")
        file_b = st.file_uploader("المستند (ب)", type=["pdf", "docx"], key="b")
        compare_clicked = st.button(
            "قارن المستندين", disabled=file_a is None or file_b is None
        )


if mode == "تحليل مستند":
    if process_clicked and uploaded_file is not None:
        try:
            with st.spinner("جارٍ استخراج المحتوى عبر Qwen-VL..."):
                result = _analyze_upload(uploaded_file)
            _clear_analysis_outputs()
            st.session_state["result"] = result
            st.session_state["chat_history"] = []
        except Exception as error:
            st.session_state.pop("result", None)
            st.error(f"تعذر تحليل المستند: {error}")

    result = st.session_state.get("result")

    if result is None:
        st.info("ارفع مستنداً وابدأ التحليل من الشريط الجانبي.")
    else:
        store = result.store

        st.success(f"تمت معالجة {result.processed_pages} صفحة.")
        if result.failed_pages:
            st.warning(f"صفحات فشل استخراجها: {result.failed_pages}")
        for warning in result.warnings:
            if warning != "loaded from cache":
                st.warning(warning)

        tab_summary, tab_chat = st.tabs(["ملخص", "محادثة"])

        with tab_summary:
            if st.button("إنشاء ملخص"):
                try:
                    with st.spinner("جارٍ التلخيص..."):
                        st.session_state["document_summary"] = (
                            document_ai_services.summarize(store)
                        )
                except Exception as error:
                    st.error(f"تعذر إنشاء الملخص: {error}")

            summary = st.session_state.get("document_summary")
            if summary:
                rtl(summary)

        with tab_chat:
            chat_history = st.session_state.setdefault("chat_history", [])

            for message in chat_history:
                with st.chat_message(message["role"]):
                    if message["role"] == "assistant":
                        render_answer(message["content"])
                        _copy_panel(message["content"])
                    else:
                        rtl(message["content"])

            question = st.chat_input("اسأل عن المستند")
            if question:
                with st.chat_message("user"):
                    rtl(question)

                with st.chat_message("assistant"):
                    try:
                        with st.spinner("جارٍ الإجابة..."):
                            answer = document_ai_services.chat(
                                store, question, history=chat_history
                            )
                        render_answer(answer)
                    except Exception as error:
                        answer = None
                        st.error(f"تعذر الحصول على الإجابة: {error}")

                if answer is not None:
                    chat_history.append({"role": "user", "content": question})
                    chat_history.append({"role": "assistant", "content": answer})

else:
    if compare_clicked and file_a is not None and file_b is not None:
        try:
            with st.spinner("جارٍ تحليل المستند (أ)..."):
                st.session_state["result_a"] = _analyze_upload(file_a)
            with st.spinner("جارٍ تحليل المستند (ب)..."):
                st.session_state["result_b"] = _analyze_upload(file_b)
            with st.spinner("جارٍ اكتشاف الفروقات..."):
                st.session_state["comparison"] = document_ai_services.compare(
                    st.session_state["result_a"].store,
                    st.session_state["result_b"].store,
                )
        except Exception as error:
            st.session_state.pop("comparison", None)
            st.error(f"تعذرت مقارنة المستندين: {error}")

    comparison = st.session_state.get("comparison")

    if comparison is None:
        st.info("ارفع مستندين (أ) و (ب) واضغط «قارن المستندين» لاكتشاف الفروقات.")
    else:
        result_a = st.session_state["result_a"]
        result_b = st.session_state["result_b"]

        st.success(
            f"المستند (أ): {result_a.processed_pages} صفحة  |  "
            f"المستند (ب): {result_b.processed_pages} صفحة"
        )
        st.subheader("تقرير الفروقات")
        rtl(comparison)
