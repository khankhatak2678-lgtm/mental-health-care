"""MindCare AI (MVP): questionnaire, wellness chat, dashboard. Not a medical device."""
import base64, hashlib, hmac, json, os, re, sqlite3
from datetime import datetime

import pandas as pd
import streamlit as st
from cryptography.fernet import Fernet
from google import genai
from google.genai import types

st.set_page_config(page_title="MindCare AI", page_icon="🌿")

def setting(name, default=""):
    try:
        if name in st.secrets:
            return st.secrets[name]
    except Exception:
        pass  # no secrets.toml file
    return os.getenv(name, default)

DB = setting("DB_PATH", "mindcare.db")
MODEL = setting("GEMINI_MODEL", "gemini-3.8-flash")
API_KEY = setting("GEMINI_API_KEY")
ENC_KEY = setting("APP_ENCRYPTION_KEY")
if not ENC_KEY:
    st.error("APP_ENCRYPTION_KEY is not set. Generate one (keep it safe) with:")
    st.code('python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"')
    st.stop()
cipher = Fernet(ENC_KEY.encode())

DISCLAIMER = "MindCare AI is educational support, not a diagnosis or a replacement for a qualified professional."
CRISIS = ("**You deserve support from a person right now.** If you might hurt yourself or someone else, "
          "or are in danger, call your local emergency number (in Pakistan: **1122**, or **15** for police) "
          "or go to the nearest hospital. Contact someone you trust and ask them to stay with you.")
# Simple safety net, not a reliable detector: it will miss things and can over-trigger.
RISK = re.compile(r"suicid|kill (myself|someone)|end(ing)? my life|want to die|self[- ]?harm|hurt (myself|someone)|"
                  r"better off dead|khud ?kushi|marna chaht|mar jana|jaan de|خودکشی|مرنا چاہت", re.I)
SYSTEM = ("You are MindCare AI, a warm, non-judgmental wellness companion. Reply in the user's language. "
          "Ask at most one follow-up question. Offer practical, evidence-based coping ideas. Never diagnose, "
          "name a disorder as the user's, or advise on medication. State uncertainty and never invent studies "
          "or references. Suggest professional help when concerns persist or affect daily life. If there is any "
          "risk of harm, urge contacting emergency services and a trusted person.")

QUESTIONS = [
    ("Appearance and behavior", "Have you noticed changes in your sleep, self-care or activity lately?"),
    ("Mood", "How would you describe your mood over the past two weeks?"),
    ("Speech and communication", "Is talking with others easier or harder than usual?"),
    ("Thought patterns", "Do any worries or thoughts keep repeating or feel hard to control?"),
    ("Perception", "Have you seen or heard things that others around you did not?"),
    ("Attention", "How is your ability to focus on tasks?"),
    ("Memory", "Have you noticed any problems remembering things?"),
    ("Orientation", "Do you ever lose track of the date, time or where you are?"),
    ("Insight and judgment", "What do you think is affecting you, and has it changed your decisions?"),
    ("Safety", "Have you had thoughts of harming yourself or anyone else? You can answer in your own words."),
]

def db(sql, args=()):
    con = sqlite3.connect(DB)
    try:
        con.execute("PRAGMA secure_delete=ON")
        with con:
            return con.execute(sql, args).fetchall()
    finally:
        con.close()

db("CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY, salt BLOB, hash BLOB)")
db("CREATE TABLE IF NOT EXISTS records(id INTEGER PRIMARY KEY, user TEXT, kind TEXT, created TEXT, data BLOB)")

def pw_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)

def save(kind, data):
    db("INSERT INTO records(user,kind,created,data) VALUES(?,?,?,?)",
       (st.session_state.user, kind, datetime.now().isoformat(timespec="seconds"),
        cipher.encrypt(json.dumps(data).encode())))

def load(kind):
    rows = db("SELECT created,data FROM records WHERE user=? AND kind=? ORDER BY id",
              (st.session_state.user, kind))
    return [(t, json.loads(cipher.decrypt(d))) for t, d in rows]

def ask_ai(contents):
    if not API_KEY:
        return None
    try:
        with genai.Client(api_key=API_KEY) as client:
            r = client.models.generate_content(
                model=MODEL, contents=contents,
                config=types.GenerateContentConfig(system_instruction=SYSTEM))
        return r.text
    except Exception as e:
        st.warning(f"AI service unavailable ({type(e).__name__}). Check your key, model and connection.")
        return None

def auth_page():
    st.title("🌿 MindCare AI")
    st.write("A private space to check in with yourself, talk things through and track your mood.")
    st.info(DISCLAIMER)
    mode = st.radio("Account", ["Log in", "Register"], horizontal=True)
    name = st.text_input("Username").strip().lower()
    password = st.text_input("Password", type="password")
    adult = mode == "Log in" or st.checkbox("I am 18 or older (this version is for adults only)")
    if st.button(mode, type="primary"):
        row = db("SELECT salt,hash FROM users WHERE name=?", (name,))
        if mode == "Register":
            if not adult or not name or len(password) < 10 or row:
                st.error("Confirm your age, choose an unused username and use 10+ characters for the password.")
                return
            salt = os.urandom(16)
            db("INSERT INTO users VALUES(?,?,?)", (name, salt, pw_hash(password, salt)))
        elif not row or not hmac.compare_digest(pw_hash(password, row[0][0]), row[0][1]):
            st.error("Wrong username or password.")
            return
        st.session_state.clear()
        st.session_state.user = name
        st.rerun()

def questionnaire_page():
    st.header("Wellness check-in")
    st.caption("Inspired by Mental Status Examination areas. It is not a validated clinical assessment.")
    s = st.session_state
    s.setdefault("step", 0)
    s.setdefault("answers", {})
    if s.step < len(QUESTIONS):
        area, question = QUESTIONS[s.step]
        st.progress(s.step / len(QUESTIONS), f"Question {s.step + 1} of {len(QUESTIONS)}")
        answer = st.text_area(question, key=f"q{s.step}")
        left, right = st.columns(2)
        nxt = left.button("Next", type="primary")
        skip = right.button("Skip")
        if nxt or skip:
            if nxt and answer.strip():
                s.answers[area] = answer.strip()
            s.step += 1
            st.rerun()
        if RISK.search(answer):
            st.error(CRISIS)
        return
    if any(RISK.search(a) for a in s.answers.values()) or "Safety" in s.answers:
        st.warning(CRISIS)  # shown for any safety answer: we do not try to judge it
    st.subheader("Your answers")
    for area, a in s.answers.items():
        st.markdown(f"**{area}**")
        st.text(a)
    use_ai = st.checkbox("Send these answers to Google Gemini for a summary")
    if st.button("Create summary", disabled=not s.answers):
        text = None
        if use_ai:
            text = ask_ai("Summarize these self-reported answers without diagnosing. Cover experiences, "
                          "patterns, areas where professional support may help, and wellness ideas:\n"
                          + json.dumps(s.answers, ensure_ascii=False))
        s.summary = text or "Answers recorded without AI analysis. Consider discussing anything that troubles you with a professional."
    if "summary" in s:
        st.write(s.summary)
        st.info(DISCLAIMER)
        if st.button("Save to my dashboard (encrypted)"):
            save("assessment", {"answers": s.answers, "summary": s.summary})
            st.success("Saved.")
    if st.button("Start again"):
        for k in [k for k in s if k in ("step", "answers", "summary") or re.fullmatch(r"q\d+", k)]:
            del s[k]
        st.rerun()

def chat_page():
    st.header("Wellness chat")
    st.caption(DISCLAIMER)
    if not API_KEY:
        st.info("Set GEMINI_API_KEY to enable the chat.")
    agree = st.checkbox("I agree that my messages are sent to Google Gemini", key="agree")
    keep = st.checkbox("Save new messages to my history (encrypted)", key="keep")
    if "chat" not in st.session_state:
        st.session_state.chat = [m for _, m in load("chat")]
    for m in st.session_state.chat:
        st.chat_message(m["role"]).write(m["text"])
    msg = st.chat_input("What is on your mind?")
    if not msg:
        return
    st.chat_message("user").write(msg)
    if RISK.search(msg):
        reply = CRISIS
    elif not (agree and API_KEY):
        st.warning("Your message was not sent. Tick the consent box and make sure the API key is set.")
        return
    else:
        history = st.session_state.chat[-20:] + [{"role": "user", "text": msg}]
        reply = ask_ai([types.Content(role="model" if m["role"] == "assistant" else "user",
                                      parts=[types.Part(text=m["text"])]) for m in history])
    if not reply:
        return
    st.chat_message("assistant").write(reply)
    for m in ({"role": "user", "text": msg}, {"role": "assistant", "text": reply}):
        st.session_state.chat.append(m)
        if keep:
            save("chat", m)

def dashboard_page():
    st.header("Your dashboard")
    with st.form("mood", clear_on_submit=True):
        mood = st.slider("Mood today (1 = very low, 5 = very good)", 1, 5, 3)
        note = st.text_area("Journal (optional)")
        if st.form_submit_button("Save entry"):
            save("mood", {"mood": mood, "note": note})
            if RISK.search(note):
                st.error(CRISIS)
    moods = load("mood")
    if moods:
        st.line_chart(pd.DataFrame({"Mood": [d["mood"] for _, d in moods]},
                                   index=pd.to_datetime([t for t, _ in moods])))
        for t, d in reversed(moods[-10:]):
            st.text(f"{t[:10]}  mood {d['mood']}/5  {d['note']}")
    else:
        st.info("No entries yet. Save your first mood above.")
    st.subheader("Saved check-ins")
    for t, d in reversed(load("assessment")):
        with st.expander(t.replace("T", " ")):
            st.write(d["summary"])
    st.subheader("Learn more")
    st.markdown("- [WHO: mental health](https://www.who.int/health-topics/mental-health)\n"
                "- [NIMH: caring for your mental health](https://www.nimh.nih.gov/health/topics/caring-for-your-mental-health)")

def privacy_page():
    st.header("Privacy and settings")
    st.write("Saved entries are encrypted in a local database and kept until you delete them. Usernames, "
             "entry types and timestamps are not encrypted. Text you send to Gemini is handled under "
             "Google's API terms. The server operator holds the encryption key.")
    sure = st.checkbox("I understand deletion is permanent")
    if st.button("Delete conversation history", disabled=not sure):
        db("DELETE FROM records WHERE user=? AND kind='chat'", (st.session_state.user,))
        st.session_state.pop("chat", None)
        st.success("Conversation history deleted.")
    if st.button("Delete my account and all data", disabled=not sure):
        db("DELETE FROM records WHERE user=?", (st.session_state.user,))
        db("DELETE FROM users WHERE name=?", (st.session_state.user,))
        st.session_state.clear()
        st.rerun()

if "user" not in st.session_state:
    auth_page()
else:
    pages = {"Check-in": questionnaire_page, "Chat": chat_page,
             "Dashboard": dashboard_page, "Privacy": privacy_page}
    choice = st.sidebar.radio("MindCare AI", list(pages))
    if st.sidebar.button("Log out"):
        st.session_state.clear()
        st.rerun()
    st.sidebar.caption("In an emergency call 1122 (Pakistan) or your local emergency number.")
    pages[choice]()
