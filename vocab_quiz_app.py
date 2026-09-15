# ターミナルで実行
# python -m streamlit run vocab_quiz_app_genre.py
import html
import random
import time
from datetime import date

import streamlit as st
from notion_client import Client

TOKEN = st.secrets["TOKEN"]
DATA_SOURCE_ID = st.secrets["DATA_SOURCE_ID"]
notion = Client(auth=TOKEN)

MASTERED_CORRECT_COUNT = 5
REVIEW_WRONG_COUNT = 3
RESULT_DISPLAY_SECONDS = 0.1
MODE = "term"


def get_text_from_title(property_data):
    items = property_data.get("title", [])
    return items[0].get("plain_text", "") if items else ""


def get_text_from_rich_text(property_data):
    return "".join(item.get("plain_text", "") for item in property_data.get("rich_text", []))


def get_multi_select_names(property_data):
    return [item.get("name", "") for item in property_data.get("multi_select", []) if item.get("name")]


def get_number(property_data):
    number = property_data.get("number")
    return 0 if number is None else int(number)


def get_date(property_data):
    value = property_data.get("date")
    return None if value is None else value.get("start")


@st.cache_data(show_spinner="Notionから単語帳を読み込んでいます...")
def load_words_from_notion():
    all_results = []
    response = notion.data_sources.query(data_source_id=DATA_SOURCE_ID)
    all_results.extend(response["results"])
    while response.get("has_more"):
        response = notion.data_sources.query(
            data_source_id=DATA_SOURCE_ID,
            start_cursor=response["next_cursor"],
        )
        all_results.extend(response["results"])

    words = []
    for row in all_results:
        properties = row["properties"]
        word = get_text_from_title(properties["用語"])
        description = get_text_from_rich_text(properties["説明"])
        if not word or not description:
            continue
        words.append({
            "page_id": row["id"],
            "word": word,
            "description": description,
            "categories": get_multi_select_names(properties["種別"]),
            "correct_count": get_number(properties["正解数"]),
            "wrong_count": get_number(properties["不正解数"]),
            "learning_date": get_date(properties["学習日"]),
        })
    return words


def increment_count(page_id, property_name, current_count):
    notion.pages.update(
        page_id=page_id,
        properties={property_name: {"number": current_count + 1}},
    )


def update_learning_date(page_id):
    notion.pages.update(
        page_id=page_id,
        properties={"学習日": {"date": {"start": date.today().isoformat()}}},
    )


def get_all_genres(words):
    return sorted({genre for item in words for genre in item.get("categories", []) if genre})


def filter_words_by_genre(words, selected_genres):
    if not selected_genres:
        return words
    selected = set(selected_genres)
    return [item for item in words if selected.intersection(item.get("categories", []))]


def get_question_candidates(words):
    return [item for item in words if item.get("correct_count", 0) < MASTERED_CORRECT_COUNT]


def choose_question(words):
    candidates = get_question_candidates(words)
    if not candidates:
        return None
    unlearned = [item for item in candidates if item.get("learning_date") is None]
    if unlearned:
        return random.choice(unlearned)
    review = [item for item in candidates if item.get("wrong_count", 0) >= REVIEW_WRONG_COUNT]
    if review:
        max_wrong = max(item["wrong_count"] for item in review)
        most_missed = [item for item in review if item["wrong_count"] == max_wrong]
        oldest = min(item["learning_date"] for item in most_missed)
        return random.choice([item for item in most_missed if item["learning_date"] == oldest])
    oldest = min(item["learning_date"] for item in candidates)
    return random.choice([item for item in candidates if item["learning_date"] == oldest])


def create_question(filtered_words, all_words):
    question = choose_question(filtered_words)
    if question is None:
        return None, []
    answer_key = "description" if MODE == "meaning" else "word"
    correct = question[answer_key]

    # 同じジャンル内の誤答を優先し、不足時だけ全ジャンルから補充する。
    same_genre = list(dict.fromkeys(
        item[answer_key] for item in filtered_words
        if item["page_id"] != question["page_id"] and item[answer_key] != correct
    ))
    random.shuffle(same_genre)
    wrong_choices = same_genre[:3]

    if len(wrong_choices) < 3:
        used = set(wrong_choices)
        extras = list(dict.fromkeys(
            item[answer_key] for item in all_words
            if item["page_id"] != question["page_id"]
            and item[answer_key] != correct
            and item[answer_key] not in used
        ))
        random.shuffle(extras)
        wrong_choices.extend(extras[:3 - len(wrong_choices)])

    if len(wrong_choices) < 3:
        return question, []
    choices = wrong_choices + [correct]
    random.shuffle(choices)
    return question, choices


def initialize_session():
    defaults = {
        "session_correct_count": 0,
        "session_wrong_count": 0,
        "answered": False,
        "result": "",
        "selected_answer": None,
        "question": None,
        "choices": [],
        "advance_question": False,
        "selected_genres": [],
        "active_genres": [],
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def set_new_question(filtered_words, all_words):
    question, choices = create_question(filtered_words, all_words)
    st.session_state.question = question
    st.session_state.choices = choices
    st.session_state.answered = False
    st.session_state.result = ""
    st.session_state.selected_answer = None


def handle_answer():
    if st.session_state.answered:
        return
    answer = st.session_state.get("selected_answer")
    question = st.session_state.question
    if answer is None or question is None:
        return
    st.session_state.answered = True
    answer_key = "description" if MODE == "meaning" else "word"
    if answer == question[answer_key]:
        st.session_state.result = "正解！"
        st.session_state.session_correct_count += 1
        increment_count(question["page_id"], "正解数", question["correct_count"])
        update_learning_date(question["page_id"])
    else:
        label = "正しい意味" if MODE == "meaning" else "正解"
        st.session_state.result = f"不正解です。{label}は「{question[answer_key]}」です。"
        st.session_state.session_wrong_count += 1
        increment_count(question["page_id"], "不正解数", question["wrong_count"])


def metric_card(label, value, subtext="", accent="gold"):
    return f'<div class="metric-card {accent}"><div class="metric-label">{html.escape(str(label))}</div><div class="metric-value">{html.escape(str(value))}</div><div class="metric-subtext">{html.escape(str(subtext))}</div></div>'


st.set_page_config(page_title="Vocabulary Mastery", page_icon="◆", layout="centered")
st.markdown("""
<style>
:root {--navy:#14213d;--gold:#b08a3e;--success:#2f7d62;--danger:#b45353;--gray:#697386;}
.stApp {background:linear-gradient(145deg,#ffffff 0%,#f5f6f8 58%,#eef1f5 100%);color:#374151;}
.block-container {max-width:980px;padding-top:2.2rem;padding-bottom:4rem;}
h1,h2,h3,p,label,[data-testid="stCaptionContainer"] {color:#374151 !important;}
.brand-kicker,.section-label {color:var(--gold);font-size:.72rem;letter-spacing:.22em;text-transform:uppercase;}
.brand-title {color:#14213d;font-size:clamp(2rem,5vw,3.35rem);font-weight:680;line-height:1.05;}
.brand-subtitle {color:var(--gray);margin:.65rem 0 2rem;}
.metric-card {min-height:118px;padding:1.1rem;background:rgba(255,255,255,.96);border:1px solid #d9dee6;border-top:3px solid var(--gold);box-shadow:0 12px 30px rgba(20,33,61,.08);}
.metric-card.green{border-top-color:var(--success)}.metric-card.red{border-top-color:var(--danger)}.metric-card.silver{border-top-color:#8a94a4}
.metric-label{color:var(--gray);font-size:.75rem}.metric-value{color:#14213d;font-size:2rem;font-weight:680;margin:.35rem 0}.metric-subtext{color:var(--gray);font-size:.74rem}
.question-card{background:rgba(255,255,255,.96);border:1px solid #d9dee6;border-left:5px solid var(--gold);padding:2rem 1.5rem;margin:1rem 0;text-align:left;}
.question-hint{color:var(--gold);font-size:.72rem;letter-spacing:.18em;margin-bottom:.8rem}.question-text{color:#14213d;font-size:clamp(1.2rem,3vw,2rem);line-height:1.65;font-weight:600;overflow-wrap:anywhere}
div[role="radiogroup"] label{background:rgba(255,255,255,.96);border:1px solid #d9dee6;padding:.9rem 1rem;}div[role="radiogroup"] label:hover{border-color:var(--gold)}
[data-testid="stSidebar"] {background:#f5f6f8;}
</style>
""", unsafe_allow_html=True)
st.markdown("""<div class="brand-kicker">Notion Learning System</div><div class="brand-title">Vocabulary Mastery</div><div class="brand-subtitle">説明から正しい用語を選ぶ、4択単語クイズ</div>""", unsafe_allow_html=True)

initialize_session()
words = load_words_from_notion()
if len(words) < 4:
    st.error("4択クイズを作るには、用語と説明が入ったデータが4件以上必要です。")
    st.stop()

all_genres = get_all_genres(words)
selected_genres = st.sidebar.multiselect(
    "出題ジャンル",
    options=all_genres,
    key="selected_genres",
    placeholder="未選択なら、すべてのジャンル",
)
st.sidebar.caption("選択を解除すると、すべてのジャンルから出題します。")
filtered_words = filter_words_by_genre(words, selected_genres)

# ジャンル変更は、ラジオボタンを作る前に検知して問題を安全に初期化する。
current_genres = sorted(selected_genres)
if current_genres != sorted(st.session_state.active_genres):
    st.session_state.active_genres = current_genres
    st.session_state.question = None
    st.session_state.choices = []
    st.session_state.answered = False
    st.session_state.result = ""
    st.session_state.advance_question = False
    st.session_state.selected_answer = None

# 回答後はNotionの最新値を取得し、現在のジャンル設定を保って次問へ進む。
if st.session_state.pop("advance_question", False):
    st.cache_data.clear()
    words = load_words_from_notion()
    filtered_words = filter_words_by_genre(words, st.session_state.selected_genres)
    set_new_question(filtered_words, words)

if not filtered_words:
    st.info("選択したジャンルには出題できる用語がありません。別のジャンルを選ぶか、選択を解除してください。")
    st.stop()
if st.session_state.question is None:
    set_new_question(filtered_words, words)

question_candidates = get_question_candidates(filtered_words)
all_candidates = get_question_candidates(words)
today = date.today().isoformat()
mastered_count = len(words) - len(all_candidates)
unlearned_count = sum(1 for item in question_candidates if item.get("learning_date") is None)
review_count = sum(1 for item in question_candidates if item.get("learning_date") is not None and item.get("wrong_count", 0) >= REVIEW_WRONG_COUNT)
today_studied_count = sum(1 for item in words if item.get("learning_date") == today)
mastery_rate = mastered_count / len(words) if words else 0
scope_label = " / ".join(selected_genres) if selected_genres else "すべてのジャンル"

st.caption(f"出題範囲：{scope_label}　｜　範囲内 {len(filtered_words)}語")
st.markdown('<div class="section-label">Learning Overview</div>', unsafe_allow_html=True)
columns = st.columns(4)
values = [
    ("習得済み", f"{mastered_count}語", f"全{len(words)}語", "green"),
    ("今日の学習", f"{today_studied_count}語", "全ジャンル", "gold"),
    ("範囲内の優先復習", f"{review_count}語", "不正解数3回以上", "red"),
    ("全体の習得率", f"{mastery_rate * 100:.1f}%", f"{mastered_count} / {len(words)}語", "silver"),
]
for column, value in zip(columns, values):
    with column:
        st.markdown(metric_card(*value), unsafe_allow_html=True)
st.progress(mastery_rate)
st.caption(f"範囲内の未学習 {unlearned_count}語　｜　範囲内の出題対象 {len(question_candidates)}語")

session_total = st.session_state.session_correct_count + st.session_state.session_wrong_count
session_accuracy = st.session_state.session_correct_count / session_total * 100 if session_total else 0
st.markdown('<div class="section-label">Current Session</div>', unsafe_allow_html=True)
for column, value in zip(st.columns(3), [
    ("今回の正解", st.session_state.session_correct_count, "このセッション", "green"),
    ("今回の不正解", st.session_state.session_wrong_count, "このセッション", "red"),
    ("今回の正解率", f"{session_accuracy:.1f}%", f"回答数 {session_total}問", "silver"),
]):
    with column:
        st.markdown(metric_card(*value), unsafe_allow_html=True)

if not question_candidates:
    st.balloons()
    message = "選択したジャンルの問題は、すべて習得済みです！" if selected_genres else "すべての用語が正解数5回に到達しました。全問習得です！"
    st.success(message)
    st.stop()

question = st.session_state.question
choices = st.session_state.choices
if question is None:
    st.info("現在、出題対象の用語はありません。")
    st.stop()
if len(choices) < 4:
    st.error("4択を作るための重複しない選択肢が不足しています。")
    st.stop()

question_text = question["word"] if MODE == "meaning" else question["description"]
hint = "SELECT THE CORRECT MEANING" if MODE == "meaning" else "SELECT THE CORRECT TERM"
radio_label = "正しい意味を選んでください" if MODE == "meaning" else "正しい用語を選んでください"
st.markdown('<div class="section-label">Question</div>', unsafe_allow_html=True)
st.markdown(f'<div class="question-card"><div class="question-hint">{hint}</div><div class="question-text">{html.escape(question_text)}</div></div>', unsafe_allow_html=True)
st.radio(radio_label, choices, index=None, key="selected_answer", disabled=st.session_state.answered, on_change=handle_answer)

if st.session_state.answered:
    if st.session_state.result.startswith("正解"):
        st.success(st.session_state.result)
        if question["correct_count"] + 1 >= MASTERED_CORRECT_COUNT:
            st.info("この用語は正解数5回に到達したため、次回から出題対象外です。")
    else:
        st.error(st.session_state.result)
        if question["wrong_count"] + 1 >= REVIEW_WRONG_COUNT:
            st.warning("不正解数が3回以上になったため、優先復習の対象です。")
    time.sleep(RESULT_DISPLAY_SECONDS)
    st.session_state.advance_question = True
    st.rerun()
