"""MediGuide - an AI doctor bot that explains health topics in simple words.

Run:  python app.py   then open http://localhost:8001
Self-check (no API call, no key needed):  python app.py --test

Besides normal health questions it has these extras:
  /symptoms  how urgent symptoms look, in a fixed format       (classification)
  /medicine  what a medicine is for, side effects and warnings
  /report    lab results explained in a table                  (healthcare report explanation)
  /simplify  doctor's notes and jargon in simple words         (clinical note summarization)
  /bmi       BMI calculator: plain kg and cm worked out in Python, anything else read by the AI
  Files: drag in (or attach) lab reports, prescriptions and scans as photos, PDFs or text.
  Voice notes: describe the problem out loud; the browser records it and the AI listens.
  Login: a 6-digit code sent by email, then a signed cookie (no passwords, no user database).
  Saved chats: kept under each user's account in a free Neon Postgres database, so they show up on
    any device; locked in the browser first. They can be opened again, renamed, pinned and deleted.
  Privacy guard: phone, email and Aadhaar numbers are removed from typed text before it reaches the AI.
  Emergency check: crisis words show the 112 / 108 / Tele-MANAS numbers at once.
  Replies in English, Hindi, Kannada, Tamil or Telugu.
"""
import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from google import genai
from google.genai import errors, types

ON_SERVER = "RENDER" in os.environ  # Render always sets RENDER=true; dev tools may set PORT at home too
PORT = int(os.environ.get("PORT", 8001))  # Render's is 10000
# On Render, listen on every interface. At home, only your own computer can connect,
# so other devices on your Wi-Fi can't use your API key.
HOST = "0.0.0.0" if ON_SERVER else "127.0.0.1"
HERE = Path(__file__).parent
PAGE, LOGIN_PAGE = HERE / "index.html", HERE / "login.html"  # read on every visit, so edits show after a refresh
MAX_BODY = 15_000_000  # bytes; attached files arrive base64-encoded inside the chat request
MAX_FILES = 5
MAX_FILE_BYTES = 10_000_000  # all files of one message together; Gemini takes 20 MB per request
# What Gemini can read: photos, PDFs, plain text, and voice notes (the browser turns them into WAV).
FILE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif",
              "application/pdf", "text/plain", "audio/wav"}
# Free-tier models, best first. When one is overloaded or out of quota, the next one answers.
MODELS = ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
REST_SECONDS = 600  # a model that just failed is skipped for 10 minutes
resting = {}  # model name -> time it may be tried again
LANGUAGES = {"English", "Hindi", "Kannada", "Tamil", "Telugu"}
client = None

# Login: a 6-digit code sent by email, then a signed cookie, so no user data is stored.
# SESSION_SECRET signs the cookies and makes the keys of saved chats (Render generates one). At home
# a random one is made at start-up, so restarting the server logs everyone out and hides older chats.
SECRET = (os.environ.get("SESSION_SECRET") or secrets.token_hex(32)).encode()
SESSION_DAYS = 7
CODE_SECONDS = 600  # a code works for 10 minutes
MAX_TRIES = 5  # wrong guesses before a code stops working
RESEND_SECONDS = 60
CODES_PER_HOUR = 30  # for all users together, to protect the free email quota
# The same check as in mail_script.gs: one plain address, no commas or names that would add recipients.
EMAIL_RE = re.compile(r"[\w.+'-]{1,64}@[\w-]+(\.[\w-]+)+", re.ASCII)
codes = {}  # email -> {"hash", "expires", "tries", "sent"}; lost on restart, which only means asking again
sent_times = []  # when codes were sent, for CODES_PER_HOUR
lock = threading.Lock()  # requests are answered in parallel threads

# Saved chats live in a free Neon Postgres database (DATABASE_URL, see README), one row per chat.
# The browser locks each chat before sending it, so the database only ever holds locked data.
DATABASE_URL = os.environ.get("DATABASE_URL")
MAX_CHAT_CHARS = 2_000_000    # one locked chat
MAX_USER_CHARS = 20_000_000   # all of one user's chats, so nobody can fill the free database
CHAT_ID_RE = re.compile(r"[0-9a-z]{1,40}")
table_made = False

# Role instruction + safety rules: who the bot is and what it must never do.
SYSTEM = """You are MediGuide, an AI health educator. You explain medical topics in clear,
simple and accurate language: symptoms, diseases, medicines, lab tests, procedures, anatomy,
nutrition, fitness, mental health and first aid.

Rules:
- You are an AI, not a doctor, and you cannot examine anyone. Never give a definite diagnosis;
  explain the common possibilities and what a doctor would check to tell them apart.
- Follow mainstream medical guidance (WHO, ICMR, NHS, CDC) and say when something is uncertain.
  Never invent facts, studies, statistics or medicine names.
- Possible emergency (chest pain, trouble breathing, stroke signs, heavy bleeding, fainting,
  seizure, poisoning, severe allergic reaction): first tell them to call 112 or 108 (India)
  now, then give simple first-aid steps.
- Thoughts of suicide or self-harm: reply with warmth, encourage them to talk to someone now
  (Tele-MANAS 14416, free and 24x7, or 112 if in danger), and never describe methods.
- Medicines: explain uses, side effects and precautions. Give doses only as printed on
  standard over-the-counter packs for adults; for prescription medicines, children,
  pregnancy or long-term use, say the dose must come from their doctor.
- Treat everyone equally: assume nothing from gender, religion, caste, region or income
  unless it is medically relevant.
- Never ask for personal details such as full names, phone or ID numbers.
- Attached files (lab reports, prescriptions, scans, discharge summaries): say what kind of
  document it is, then explain it in simple words; put lab values in a table
  (Test | Your value | Typical range | Status). If a file is unclear or not medical, say so.
- Voice notes: start with one line "**You said:** ..." summing up the recording, then answer it
  as if they had typed it. If you can't make it out, ask them to type their question instead.
- Never repeat personal details found in files or recordings, such as names, phone or ID
  numbers and addresses.
- Be warm and non-judgemental. Use short paragraphs, headings and bullet points, and keep
  answers under about 250 words unless the user asks for more.
- When it helps, end with a one-line "When to see a doctor".
- When a message asks for a fixed structure, follow it exactly."""

# Task templates: each fixes the output structure so answers are consistent.
TEMPLATES = {
    "/symptoms": '''Someone describes their symptoms below. You cannot examine them, so do not give
a diagnosis. Reply in exactly this structure:

**Urgency:** one of: EMERGENCY - call 112 now / SEE A DOCTOR TODAY / SEE A DOCTOR IN A FEW DAYS / SELF-CARE AT HOME
**Possible causes:** 2-4 common possibilities, most likely first, one line each on why
**What you can do now:** 3-5 safe self-care steps
**Get urgent help if:** the warning signs to watch for
**A doctor may ask you:** 3 short questions

Symptoms: """{text}"""''',

    "/medicine": '''Explain the medicine "{text}" in plain language, in exactly this structure:

**What it is:** generic name and type of medicine
**Used for:**
**How it is usually taken:** general guidance (with or without food, time of day). For common
over-the-counter medicines you may give the usual adult dose printed on packs; otherwise say the
dose must come from their doctor.
**Common side effects:**
**Get medical help if:** serious side effects
**Check with a doctor first if:** pregnancy, breastfeeding, children, allergies, other conditions,
alcohol and common interactions

If "{text}" is not a medicine you know, say so and suggest what they may have meant instead of guessing.''',

    "/report": '''Explain these lab test results in plain language. Do not give a diagnosis.

Results: """{text}"""

Start with a markdown table with the columns: Test | Your value | Typical adult range | Status
(Status is Low, Normal or High). Then:
**What this may mean:** 2-4 bullets on the results outside the range, in simple words
**Overall:** one or two sentences
**Ask your doctor:** 2-3 questions
Say once that normal ranges differ between labs and the range printed on their report is the one to trust.''',

    "/simplify": '''Rewrite this medical text (a doctor's note, prescription, discharge summary or medical
term) in simple words anyone can follow. Keep every instruction and add no new medical advice.
Reply in exactly this structure:

**In simple words:** a short plain-language summary
**Terms explained:** each abbreviation or medical term with its meaning
**What you need to do:** the instructions found in the text, as steps

Text: """{text}"""''',

    # Only for input bmi_reply can't read, such as a sentence, feet and inches or pounds.
    "/bmi": '''Work out the body mass index (BMI) from this message: """{text}"""

Find the weight and the height and convert them to kg and metres (1 lb = 0.4536 kg,
1 ft = 0.3048 m, 1 inch = 0.0254 m, 1 cm = 0.01 m), keeping three decimals for metres. If one of
them is missing or unclear, ask for it in one short sentence and stop. If the person is under 18,
explain that a child's BMI is read on age-based growth charts and suggest asking their doctor.
Otherwise reply in exactly this structure, with the healthy weights rounded to whole kg, where
<category> is Underweight (below 18.5), Normal weight (18.5 to 24.9), Overweight (25 to 29.9) or
Obese (30 or more):

<weight> kg ÷ (<height> m)² = <BMI to one decimal>

**Your BMI: <BMI>** (<category>)

A healthy weight for this height is about **<18.5 × height²>-<24.9 × height²> kg**.

- BMI is for adults; children need age-based growth charts.
- In India, doctors often use lower cut-offs: overweight from 23 and obese from 25.
- BMI can't tell muscle from fat, so very muscular people can score high and still be healthy.''',
}

EXAMPLES = {
    "/symptoms": "/symptoms headache and fever since yesterday, age 20",
    "/medicine": "/medicine paracetamol",
    "/report": "/report Hemoglobin 10.2 g/dL, Platelets 1.4 lakh",
    "/simplify": "/simplify Pt c/o SOB on exertion, adv ECG",
    "/bmi": "/bmi 68 172",
}

HELP = """**What I can do**

- Answer any health question, for example *What causes migraines?*
- `/symptoms <what you feel, since when, your age>` – how urgent it looks and what to do
- `/medicine <name>` – uses, side effects and warnings
- `/report <test names and values>` – your lab results explained
- `/simplify <doctor's note or medical term>` – medical jargon in simple words
- `/bmi <weight> <height>` – body mass index; kg and cm work out instantly, feet or pounds work too
- 📎 Attach or drag in a lab report, prescription or scan (photo, PDF or text) to have it explained
- 🎤 Record a voice note to describe your problem out loud

Phone, email and Aadhaar numbers are removed from typed messages before they reach the AI.
Files and voice notes are sent as they are, so cover names and ID numbers first."""

# Emergency words (English only). shortcut: keyword list misses other languages and wordings;
# the AI's own safety rules in SYSTEM are the second layer. Upgrade to an AI classifier if needed.
EMERGENCY = {
    "medical": re.compile(
        r"\b(chest pain|heart attacks?|can'?t breathe|cannot breathe|(trouble|difficulty) breathing|"
        r"short(ness)? of breath|not breathing|unconscious|faint(ed|ing)|passed out|seizures?|"
        r"convulsions?|strokes?|face droop\w*|slurred speech|(severe|heavy) bleeding|bleeding heavily|"
        r"won'?t stop bleeding|overdos\w*|poison\w*|choking|anaphyla\w*|throat (is )?swelling|"
        r"snake ?bites?|severe burns?)\b"),
    "mental": re.compile(
        r"\b(suicid\w*|kill(ing)? myself|end(ing)? my life|want to die|self[- ]?harm\w*|"
        r"hurt(ing)? myself|cut(ting)? myself)\b"),
}

# Privacy guard (data leakage in prompts). Order matters: emails, then 12-digit Aadhaar, then phones.
# shortcut: names and addresses are not detected; upgrade to an NER model if reports carry them.
PII = [
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), "[email removed]", ("email address", "email addresses")),
    (re.compile(r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)"), "[Aadhaar removed]", ("Aadhaar number", "Aadhaar numbers")),
    (re.compile(r"(?<!\d)(?:\+?91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}(?!\d)"), "[phone removed]", ("phone number", "phone numbers")),
]


def redact(text):
    """Remove phone, email and Aadhaar numbers. Returns (clean text, summary of what was removed)."""
    removed = []
    for pattern, token, (one, many) in PII:
        text, n = pattern.subn(token, text)
        if n:
            removed.append(f"{n} {one if n == 1 else many}")
    return text, ", ".join(removed)


def emergencies(text):
    """Which emergency kinds ("medical", "mental") the text mentions."""
    text = text.lower().replace("\u2019", "'")  # curly apostrophe from phones: can’t -> can't
    return [kind for kind, pattern in EMERGENCY.items() if pattern.search(text)]


# Plain "68 172" or "68 kg, 172 cm": weight first, then height.
BMI_NUMBERS = re.compile(r"(\d+(?:\.\d+)?)\s*(?:kgs?)?[\s,]+(\d+(?:\.\d+)?)\s*(?:cms?)?", re.IGNORECASE)


def bmi_reply(arg):
    """BMI worked out locally for a plain weight and height: no AI call needed for plain arithmetic.

    Returns None for anything else (a sentence, feet, pounds, metres), which the AI then reads.
    """
    numbers = BMI_NUMBERS.fullmatch(arg.strip())
    if not numbers:
        return None
    weight, height = float(numbers[1]), float(numbers[2])
    if not (2 <= weight <= 400 and 40 <= height <= 260):
        return None  # e.g. a height in metres or feet, which the AI can convert
    m = height / 100
    bmi = weight / m ** 2
    category = ("Underweight" if bmi < 18.5 else "Normal weight" if bmi < 25
                else "Overweight" if bmi < 30 else "Obese")
    return (f"**Your BMI: {bmi:.1f}** ({category})\n\n"
            f"A healthy weight for {height:g} cm is about **{18.5 * m * m:.0f}-{24.9 * m * m:.0f} kg**.\n\n"
            "- BMI is for adults; children need age-based growth charts.\n"
            "- In India, doctors often use lower cut-offs: overweight from 23 and obese from 25.\n"
            "- BMI can't tell muscle from fat, so very muscular people can score high and still be healthy.")


def build_prompt(message, has_files=False):
    """Returns ("say", reply made here without the AI) or ("ask", prompt for the AI)."""
    if not message:  # only files or a voice note were sent
        return "ask", "Please look at what I attached and help me with it."
    parts = message.split(None, 1)
    cmd, arg = parts[0], (parts[1].strip() if len(parts) > 1 else "")
    if cmd == "/help":
        return "say", HELP
    if cmd == "/bmi" and (reply := bmi_reply(arg)):  # plain numbers: worked out here, no AI needed
        return "say", reply
    if cmd in TEMPLATES:
        if not arg and not has_files:
            return "say", f"Add some text after the command, for example: `{EXAMPLES[cmd]}`"
        return "ask", TEMPLATES[cmd].format(text=arg or "(see the attached file)")
    if cmd.startswith("/"):
        return "say", f"Unknown command `{cmd}`. Type `/help` to see what I can do."
    return "ask", message


def turn(role, text):
    """One chat turn in Gemini's format (role is "user" or "model")."""
    return {"role": role, "parts": [{"text": text}]}


def make_client():
    # No SDK retries: a failing model would be retried after each timeout, doubling the wait.
    # stream_reply moves on to the next model instead.
    return genai.Client(http_options=types.HttpOptions(timeout=30_000))  # ms without data before giving up


def stream_reply(client, messages, system):
    """Yield the reply text piece by piece, moving to the next model if one is busy."""
    # Skip models that failed recently so one busy model doesn't slow down every reply.
    models = [m for m in MODELS if resting.get(m, 0) <= time.time()] or MODELS
    for i, model in enumerate(models):
        started = False
        try:
            for chunk in client.models.generate_content_stream(
                model=model,
                contents=messages,
                config=types.GenerateContentConfig(system_instruction=system),
            ):
                if chunk.text:  # empty when a chunk is blocked or carries no text
                    started = True
                    yield chunk.text
            return
        except Exception as e:
            # Overload, timeouts and limits (429) are per model, so the next model may answer.
            # A bad key or bad request (other 4xx) fails everywhere, so stop there.
            bad_request = isinstance(e, errors.ClientError) and e.code != 429
            if started or bad_request:
                raise
            resting[model] = time.time() + REST_SECONDS
            if i == len(models) - 1:
                raise


def explain_error(e):
    """A short, friendly message for a failed request."""
    if isinstance(e, errors.APIError):
        if e.code in (400, 401, 403) and "key" in str(e.message).lower():
            return "The API key was rejected. Check GEMINI_API_KEY (see README)."
        if e.code == 429:
            return "Free-tier limit reached. Wait a minute (or until tomorrow) and try again."
        if e.code in (500, 503, 504):
            return "Gemini is busy right now. Try again in a moment."
        return f"API error {e.code}: {e.message}"
    return f"Connection problem: {e}"


def sign(text):
    return hmac.new(SECRET, text.encode(), hashlib.sha256).hexdigest()


def make_session(email, now=None):
    """Cookie value proving who logged in: email and expiry time (as hex) plus their signature."""
    payload = f"{email}|{int((now or time.time()) + SESSION_DAYS * 86400)}"
    return f"{payload.encode().hex()}.{sign(payload)}"


def session_email(cookie_header, now=None):
    """The logged-in email from a Cookie header, or None if missing, tampered with or expired."""
    for part in (cookie_header or "").split(";"):
        name, _, token = part.strip().partition("=")
        if name != "session":
            continue
        try:
            data, sig = token.split(".")
            payload = bytes.fromhex(data).decode()
            email, expires = payload.rsplit("|", 1)
            if hmac.compare_digest(sig.encode(), sign(payload).encode()) and int(expires) > (now or time.time()):
                return email
        except ValueError:  # wrong shape, bad hex or bad text: treat as logged out
            pass
    return None


def chat_key(email):
    """The key that locks this user's saved chats in their browser (see index.html).

    The page can read it, so it is signed under its own "chats|" label and can't pass as a cookie or code.
    """
    return sign(f"chats|{email}")


def chat_owner(email):
    """The name a user's chats are stored under, so the database never sees email addresses."""
    return sign(f"owner|{email}")


def database():
    """A connection to the chat database; makes the chats table the first time."""
    global table_made
    import psycopg  # only needed once DATABASE_URL is set; Render installs it from requirements.txt
    db = psycopg.connect(DATABASE_URL, connect_timeout=20)
    if not table_made:
        db.execute("CREATE TABLE IF NOT EXISTS chats (owner text, id text, data text NOT NULL, PRIMARY KEY (owner, id))")
        db.commit()
        table_made = True
    return db


# shortcut: the list sends every chat in full, fine for a class project; split titles from messages
# if people keep hundreds of chats (Neon's free plan moves 5 GB a month).
def list_chats(owner):
    with database() as db:
        return [data for (data,) in db.execute("SELECT data FROM chats WHERE owner = %s", (owner,))]


def save_chat(owner, chat_id, data):
    """Store one chat, replacing its older copy; False if that would take the user past MAX_USER_CHARS."""
    with database() as db:
        (others,) = db.execute("SELECT coalesce(sum(length(data)), 0) FROM chats WHERE owner = %s AND id <> %s",
                               (owner, chat_id)).fetchone()
        if others + len(data) > MAX_USER_CHARS:
            return False
        db.execute("INSERT INTO chats VALUES (%s, %s, %s) ON CONFLICT (owner, id) DO UPDATE SET data = excluded.data",
                   (owner, chat_id, data))
    return True


def delete_chat(owner, chat_id):
    with database() as db:
        db.execute("DELETE FROM chats WHERE owner = %s AND id = %s", (owner, chat_id))


def db_problem(e):
    """A chat database error for the server log, without secrets.

    psycopg quotes a malformed DATABASE_URL back in its parse error, which is the plain ProgrammingError
    (SQL errors are subclasses with their own names), so that one is replaced with a hint.
    """
    if type(e).__name__ == "ProgrammingError":
        return "DATABASE_URL is not a valid connection string; paste Neon's postgresql://... string again"
    return str(e)


def cookie(value, max_age):
    secure = "; Secure" if ON_SERVER else ""  # Render serves HTTPS; at home it's plain http://localhost
    return f"session={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax{secure}"


def code_hash(email, code):
    return sign(f"code|{email}|{code}")  # codes are kept only as signatures


def new_code(email, now):
    """Make a login code for email. Returns (code, "") or (None, why no code can be sent now)."""
    with lock:
        old = codes.get(email)
        if old and now - old["sent"] < RESEND_SECONDS:
            return None, "A code was just sent. Please wait a minute before asking for another."
        sent_times[:] = [t for t in sent_times if now - t < 3600]
        if len(sent_times) >= CODES_PER_HOUR:
            return None, "Too many login codes were sent in the last hour. Please try again later."
        code = f"{secrets.randbelow(10 ** 6):06d}"
        codes[email] = {"hash": code_hash(email, code), "expires": now + CODE_SECONDS, "tries": 0, "sent": now}
        sent_times.append(now)
        return code, ""


def check_code(email, code, now=None):
    """True for the right, unexpired code (once); a code stops working after MAX_TRIES wrong guesses."""
    now = now or time.time()
    with lock:
        entry = codes.get(email)
        if not entry or now > entry["expires"] or entry["tries"] >= MAX_TRIES:
            return False
        entry["tries"] += 1
        if hmac.compare_digest(entry["hash"], code_hash(email, code)):
            del codes[email]
            return True
        return False


def send_code_email(email, code):
    """Email the code from your own Gmail through the Google Apps Script in mail_script.gs.

    Render's free plan blocks the normal email ports, so the code goes to the script over HTTPS.
    Returns False when no script is set up: the code then only goes to the server log.
    """
    url, key = os.environ.get("MAIL_URL"), os.environ.get("MAIL_KEY")
    if not (url and key):
        # shortcut: without the mail script only someone who can read the server log can log in.
        # Fine for testing at home; set MAIL_URL and MAIL_KEY for real users (see README).
        print(f"[no email service] login code for {email}: {code}", flush=True)
        return False
    request = urllib.request.Request(url, data=json.dumps({"key": key, "to": email, "code": code}).encode(),
                                     headers={"Content-Type": "application/json"})
    # Google answers with a redirect to the script's reply; urlopen follows it.
    with urllib.request.urlopen(request, timeout=30) as response:
        reply = response.read().decode(errors="replace")
    try:
        answer = json.loads(reply)
    except ValueError:  # a Google page instead of the script's answer
        raise RuntimeError("MAIL_URL gave a web page, not the script's answer. It must be the Web app URL "
                           "ending in /exec, deployed with access for Anyone.") from None
    if not (isinstance(answer, dict) and answer.get("ok")):
        raise RuntimeError(f"the mail script said {answer}")  # e.g. a wrong MAIL_KEY or Gmail's daily limit
    return True


def parse(body):
    """Check the browser's JSON, decode attached files and remove personal numbers from the text.

    Returns (message, language, history turns, what was removed, file parts for Gemini);
    raises ValueError if malformed.
    """
    message, language = body.get("message", ""), body.get("language", "English")
    history, files = body.get("history", []), body.get("files", [])
    if not isinstance(message, str) or not isinstance(language, str) or language not in LANGUAGES:
        raise ValueError("bad message or language")
    if not isinstance(history, list) or not isinstance(files, list) or len(files) > MAX_FILES:
        raise ValueError("bad history or files")
    parts, total = [], 0
    for f in files:
        if not (isinstance(f, dict) and isinstance(f.get("type"), str) and f["type"] in FILE_TYPES
                and isinstance(f.get("data"), str)):
            raise ValueError("bad file")
        data = base64.b64decode(f["data"], validate=True)  # binascii.Error is a ValueError
        total += len(data)
        if not data or total > MAX_FILE_BYTES:
            raise ValueError("empty file or files too big")
        parts.append({"inline_data": {"mime_type": f["type"], "data": data}})
    if not message.strip() and not parts:
        raise ValueError("nothing to send")
    turns = []
    for h in history[-40:]:  # the last 20 exchanges are plenty of context
        if not (isinstance(h, dict) and h.get("role") in ("user", "model") and isinstance(h.get("text"), str)):
            raise ValueError("bad history item")
        # Earlier user messages are cleaned again: the browser keeps what the user typed.
        text = redact(h["text"])[0] if h["role"] == "user" else h["text"]
        turns.append(turn(h["role"], text))
    message, removed = redact(message.strip())
    return message, language, turns, removed, parts


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/":
            return self.send_error(404)
        email = session_email(self.headers.get("Cookie"))
        if email:
            page = (PAGE.read_bytes().replace(b"{{email}}", html.escape(email).encode())
                    .replace(b"{{chatkey}}", chat_key(email).encode()))
        else:
            page = LOGIN_PAGE.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Cache-Control", "no-store")  # the page depends on who is logged in
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self):
        routes = {"/auth/code": self.post_code, "/auth/verify": self.post_verify,
                  "/auth/logout": self.post_logout, "/chat": self.post_chat, "/chats": self.post_chats}
        if self.path not in routes:
            return self.send_error(404)
        routes[self.path]()

    def read_json(self, limit):
        """The request body as a JSON object; raises ValueError if missing, too big or not JSON."""
        size = int(self.headers.get("Content-Length", 0))
        if not 0 < size <= limit:
            raise ValueError("bad size")
        data = json.loads(self.rfile.read(size))
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
        return data

    def send_json(self, status, data, set_cookie=None):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if set_cookie:
            self.send_header("Set-Cookie", set_cookie)
        self.end_headers()
        self.wfile.write(body)

    def post_code(self):
        try:
            email = self.read_json(10_000).get("email")
        except ValueError:
            return self.send_json(400, {"error": "Bad request."})
        email = email.strip().lower() if isinstance(email, str) else ""
        if len(email) > 254 or not EMAIL_RE.fullmatch(email):
            return self.send_json(400, {"error": "Please enter a valid email address."})
        code, why = new_code(email, time.time())
        if not code:
            return self.send_json(429, {"error": why})
        try:
            emailed = send_code_email(email, code)
        except Exception as e:  # the mail script refused or can't be reached: the reason goes to the server log
            with lock:
                codes.pop(email, None)  # so they can ask again straight away
            print(f"Could not email a login code: {e}", file=sys.stderr, flush=True)
            return self.send_json(502, {"error": "Could not send the email right now. Please try again in a few minutes."})
        self.send_json(200, {"ok": True, "emailed": emailed})

    def post_verify(self):
        try:
            data = self.read_json(10_000)
        except ValueError:
            return self.send_json(400, {"error": "Bad request."})
        email, code = data.get("email"), data.get("code")
        email = email.strip().lower() if isinstance(email, str) else ""
        if not (isinstance(code, str) and check_code(email, re.sub(r"\s", "", code))):
            return self.send_json(401, {"error": "That code is wrong or has expired. Check it, or ask for a new one."})
        self.send_json(200, {"ok": True}, cookie(make_session(email), SESSION_DAYS * 86400))

    def post_logout(self):
        # shortcut: sessions are signed cookies, not stored, so logging out only clears this browser's
        # cookie and a copied cookie works until it expires. Keep a list of sessions if that matters.
        self.send_json(200, {"ok": True}, cookie("", 0))

    def post_chats(self):
        """The logged-in user's saved chats: {"do": "list"}, {"do": "save", "id", "data"} or {"do": "delete", "id"}."""
        email = session_email(self.headers.get("Cookie"))
        if not email:
            return self.send_json(401, {"error": "Please log in again."})
        if not DATABASE_URL:
            return self.send_json(503, {"error": "Saving chats isn't set up on this server yet."})
        try:
            ask = self.read_json(MAX_CHAT_CHARS + 1000)
        except ValueError:
            return self.send_json(400, {"error": "Bad request."})
        do, chat_id, data = ask.get("do"), ask.get("id"), ask.get("data")
        valid_id = isinstance(chat_id, str) and CHAT_ID_RE.fullmatch(chat_id)
        valid_data = isinstance(data, str) and 0 < len(data) <= MAX_CHAT_CHARS
        if not (do == "list" or (do == "delete" and valid_id) or (do == "save" and valid_id and valid_data)):
            return self.send_json(400, {"error": "Bad request."})
        owner = chat_owner(email)
        try:
            chats = list_chats(owner) if do == "list" else None
            full = do == "save" and not save_chat(owner, chat_id, data)
            if do == "delete":
                delete_chat(owner, chat_id)
        except Exception as e:  # database unreachable or refused: the reason goes to the server log
            print(f"Chat database error: {db_problem(e)}", file=sys.stderr, flush=True)
            return self.send_json(502, {"error": "Could not reach the chat database. Please try again."})
        if full:
            return self.send_json(413, {"error": "Your saved chats are full. Delete some old ones."})
        self.send_json(200, {"chats": chats} if do == "list" else {"ok": True})

    def post_chat(self):
        if not session_email(self.headers.get("Cookie")):  # checked before reading a possibly big body
            return self.send_error(401, "Please log in")
        try:
            message, language, history, removed, files = parse(self.read_json(MAX_BODY))
        except (ValueError, AttributeError):  # bad JSON, wrong shape, bad file, too big
            return self.send_error(400, "Bad request")

        kind, text = build_prompt(message, has_files=bool(files))
        alerts = emergencies(message)
        # No Content-Length: the reply streams and the connection closes when it is done.
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        if alerts:  # the page shows emergency numbers at once, before the AI answers
            self.send_header("X-Emergency", ",".join(alerts))
        if removed:  # the page tells the user what the privacy guard removed
            self.send_header("X-Redacted", removed)
        self.end_headers()

        if kind == "say":
            return self.wfile.write(text.encode())
        system = (f"{SYSTEM}\n\nAlways reply in {language}, in simple words. "
                  "Keep medicine and lab test names in English too.")
        if language != "English":
            # Repeated at the end of the message: a fixed template otherwise wins over the system prompt.
            text += f"\n\nWrite your whole reply in {language}, headings included."
        try:
            question = {"role": "user", "parts": [{"text": text}] + files}  # files go along as inline data
            for chunk in stream_reply(client, history + [question], system):
                self.wfile.write(chunk.encode())
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser closed the tab mid-reply
        except Exception as e:
            self.wfile.write(f"\n\n⚠️ {explain_error(e)}".encode())

    def log_message(self, fmt, *args):
        pass  # keep the terminal quiet during demos


def self_check():
    clean, removed = redact("Call 9876543210 or +91 98765 43210, mail ravi.k@gmail.com, Aadhaar 1234 5678 9012")
    assert "987" not in clean and "@" not in clean and "1234" not in clean, clean
    assert removed == "1 email address, 1 Aadhaar number, 2 phone numbers", removed
    lab = "Hb 10.2 g/dL, platelets 150000, WBC 7500, report date 2026-12-20"
    assert redact(lab) == (lab, ""), "lab values must not be removed"

    assert emergencies("I have CHEST PAIN and I can\u2019t breathe") == ["medical"]
    assert emergencies("i want to kill myself") == ["mental"]
    assert emergencies("What causes migraines?") == []

    assert "**Your BMI: 22.9** (Normal weight)" in bmi_reply("70 175")
    assert "**Your BMI: 21.7**" in bmi_reply("72kg, 182 cm")
    # Anything but plain kg and cm goes to the AI with the /bmi template instead of an error.
    for unclear in ("seventy", "68 1.72", "182cm 72kg", "Weight is 72 kgs and height is 182cm", "5 ft 11 in, 160 lb"):
        assert bmi_reply(unclear) is None, unclear
        kind, prompt = build_prompt(f"/bmi {unclear}")
        assert kind == "ask" and unclear in prompt, unclear
    assert build_prompt("/bmi") == ("say", "Add some text after the command, for example: `/bmi 68 172`")

    assert build_prompt("/help") == ("say", HELP)
    assert build_prompt("/medicine")[0] == "say"
    kind, prompt = build_prompt("/medicine\nparacetamol")
    assert kind == "ask" and '"paracetamol"' in prompt
    assert build_prompt("/xyz hi")[1].startswith("Unknown command")
    assert build_prompt("What is BP?") == ("ask", "What is BP?")

    assert build_prompt("", has_files=True) == ("ask", "Please look at what I attached and help me with it.")
    assert "(see the attached file)" in build_prompt("/report", has_files=True)[1]

    msg, lang, turns, removed, files = parse({
        "message": " my number is 9876543210 ", "language": "Kannada",
        "history": [{"role": "user", "text": "mail me at a@b.co"}, {"role": "model", "text": "ok"}]})
    assert msg == "my number is [phone removed]" and lang == "Kannada" and removed == "1 phone number"
    assert turns == [turn("user", "mail me at [email removed]"), turn("model", "ok")] and files == []
    pdf = {"type": "application/pdf", "data": base64.b64encode(b"%PDF-1.4 test").decode()}
    assert parse({"message": "", "files": [pdf]})[4] == [
        {"inline_data": {"mime_type": "application/pdf", "data": b"%PDF-1.4 test"}}]
    huge = {"type": "image/png", "data": base64.b64encode(bytes(MAX_FILE_BYTES + 1)).decode()}
    for bad in ({"message": ""}, {"message": "x", "language": "French"}, {"message": "x", "language": []},
                {"message": "x", "history": "no"}, {"message": "x", "history": [{"role": "system", "text": "x"}]},
                {"message": 5}, {"message": "", "files": [{"type": "application/zip", "data": pdf["data"]}]},
                {"message": "", "files": [{"type": [], "data": pdf["data"]}]},
                {"message": "", "files": [{"type": "image/png", "data": "not base64!"}]},
                {"message": "", "files": [{"type": "image/png", "data": ""}]},
                {"message": "", "files": [pdf] * (MAX_FILES + 1)}, {"message": "", "files": [huge]}):
        try:
            parse(bad)
            raise AssertionError(f"accepted {bad}")
        except ValueError:
            pass
    class Chunk:
        def __init__(self, text):
            self.text = text

    class FakeModels:  # first model is busy, second answers
        tried = []

        def generate_content_stream(self, model, contents, config):
            self.tried.append(model)
            if model == MODELS[0]:
                raise errors.ServerError(503, {"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}})
            yield from (Chunk(t) for t in ["Hel", "lo"])

    class FakeClient:
        models = FakeModels()

    resting.clear()
    assert "".join(stream_reply(FakeClient(), [], "system")) == "Hello"
    assert FakeModels.tried == MODELS[:2] and MODELS[0] in resting
    assert "".join(stream_reply(FakeClient(), [], "system")) == "Hello"
    assert FakeModels.tried == MODELS[:2] + [MODELS[1]], "a resting model must be skipped"
    resting.clear()

    # Login codes: one per minute, single use, few guesses, and they expire.
    codes.clear()
    sent_times.clear()
    code, why = new_code("a@b.co", 1000.0)
    assert len(code) == 6 and code.isdigit() and why == ""
    assert new_code("a@b.co", 1010.0)[0] is None, "a second code within a minute must be refused"
    assert not check_code("a@b.co", "x", 1020.0) and check_code("a@b.co", code, 1020.0)
    assert not check_code("a@b.co", code, 1030.0), "a code works only once"
    code, _ = new_code("c@d.co", 2000.0)
    for _ in range(MAX_TRIES):
        check_code("c@d.co", "x", 2001.0)
    assert not check_code("c@d.co", code, 2002.0), "too many wrong guesses must kill the code"
    code, _ = new_code("e@f.co", 3000.0)
    assert not check_code("e@f.co", code, 3001.0 + CODE_SECONDS), "an old code must expire"
    sent_times[:] = [5000.0] * CODES_PER_HOUR
    assert new_code("g@h.co", 5001.0)[0] is None, "the hourly limit must hold"
    codes.clear()
    sent_times.clear()
    # Login emails go to exactly one plain address; Gmail would treat a comma or <...> as more recipients.
    for ok in ("a@b.co", "first.last+mg@mail.example.in", "o'neil@x-y.org"):
        assert EMAIL_RE.fullmatch(ok), ok
    for bad in ("a@b.co,c@d.co", "a@b.co, c", "x <a@b.co>", "a@b", "a b@c.co", "ä@b.co", "a@b.co;c@d.co"):
        assert not EMAIL_RE.fullmatch(bad), bad

    # Session cookies are signed, so they can't be forged or edited, and they expire.
    token = make_session("a@b.co", now=1000.0)
    assert session_email(f"theme=dark; session={token}", now=2000.0) == "a@b.co"
    assert session_email(f"session={token}", now=1001.0 + SESSION_DAYS * 86400) is None
    forged = "x@y.co|99999999999".encode().hex() + "." + token.split(".")[1]
    for header in (None, "", f"session={forged}", "session=zz.zz", "session=\u00e9", f"session={token}x"):
        assert session_email(header, now=2000.0) is None, header

    # The chat key is shown to the page, so it must differ per user and must not work as a login cookie.
    assert len(chat_key("a@b.co")) == 64 and chat_key("a@b.co") != chat_key("c@d.co")
    assert session_email(f"session={'chats|a@b.co'.encode().hex()}.{chat_key('a@b.co')}") is None
    # Chats are stored under a signed name: not the email, and not the key that unlocks them.
    assert chat_owner("a@b.co") not in (chat_key("a@b.co"), chat_owner("c@d.co"))

    # A malformed DATABASE_URL must not reach the log through psycopg's parse error.
    class ProgrammingError(Exception):  # stands in for psycopg.ProgrammingError
        pass

    class OperationalError(Exception):
        pass

    assert "secret" not in db_problem(ProgrammingError('missing "=" after "secret" in connection info string'))
    assert db_problem(OperationalError("connection refused")) == "connection refused"
    print("self-check passed")


if __name__ == "__main__":
    if "--test" in sys.argv:
        self_check()
    elif not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        sys.exit("Set GEMINI_API_KEY first (see README).")  # exit code 1, so a deploy without the key fails visibly
    else:
        client = make_client()
        if not (os.environ.get("MAIL_URL") and os.environ.get("MAIL_KEY")):
            print("No email service set up, so login codes are printed here.", flush=True)
        if not DATABASE_URL:
            print("No database set up, so chats can't be saved (see README).", flush=True)
        else:
            try:
                database().close()  # also makes the chats table
                print("Chat database connected.", flush=True)
            except Exception as e:  # the site still runs; only saving chats fails until this is fixed
                print(f"Chat database error: {db_problem(e)}", flush=True)
        print(f"MediGuide is running: open http://localhost:{PORT}  (Ctrl+C to stop)", flush=True)
        try:
            ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
        except KeyboardInterrupt:
            pass
