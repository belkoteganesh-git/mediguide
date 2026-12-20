"""MediGuide - an AI doctor bot that explains health topics in simple words.

Run:  python app.py   then open http://localhost:8001
Self-check (no API call, no key needed):  python app.py --test

Besides normal health questions it has these extras:
  /symptoms  how urgent symptoms look, in a fixed format       (classification)
  /medicine  what a medicine is for, side effects and warnings
  /report    lab results explained in a table                  (healthcare report explanation)
  /simplify  doctor's notes and jargon in simple words         (clinical note summarization)
  /bmi       BMI calculator, worked out in Python without the AI
  Privacy guard: phone, email and Aadhaar numbers are removed before anything reaches the AI.
  Emergency check: crisis words show the 112 / 108 / Tele-MANAS numbers at once.
  Replies in English, Hindi, Kannada, Tamil or Telugu.
"""
import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from google import genai
from google.genai import errors, types

PORT = int(os.environ.get("PORT", 8001))  # Render sets PORT; at home it is 8001
# On a host that sets PORT, listen on every interface. At home, only your own computer can
# connect, so other devices on your Wi-Fi can't use your API key.
HOST = "0.0.0.0" if "PORT" in os.environ else "127.0.0.1"
PAGE = Path(__file__).parent / "index.html"  # read on every visit, so edits show after a refresh
MAX_BODY = 200_000  # bytes; a chat request is never this big
# Free-tier models, best first. When one is overloaded or out of quota, the next one answers.
MODELS = ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
REST_SECONDS = 600  # a model that just failed is skipped for 10 minutes
resting = {}  # model name -> time it may be tried again
LANGUAGES = {"English", "Hindi", "Kannada", "Tamil", "Telugu"}
client = None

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
}

EXAMPLES = {
    "/symptoms": "/symptoms headache and fever since yesterday, age 20",
    "/medicine": "/medicine paracetamol",
    "/report": "/report Hemoglobin 10.2 g/dL, Platelets 1.4 lakh",
    "/simplify": "/simplify Pt c/o SOB on exertion, adv ECG",
}

HELP = """**What I can do**

- Answer any health question, for example *What causes migraines?*
- `/symptoms <what you feel, since when, your age>` – how urgent it looks and what to do
- `/medicine <name>` – uses, side effects and warnings
- `/report <test names and values>` – your lab results explained
- `/simplify <doctor's note or medical term>` – medical jargon in simple words
- `/bmi <weight in kg> <height in cm>` – body mass index, worked out instantly

Phone, email and Aadhaar numbers are removed before anything is sent to the AI."""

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


def bmi_reply(arg):
    """BMI worked out locally: no AI call needed for plain arithmetic."""
    try:
        weight, height = (float(x) for x in arg.replace(",", " ").split())
    except ValueError:
        return "Usage: `/bmi <weight in kg> <height in cm>`, for example `/bmi 68 172`"
    if not (2 <= weight <= 400 and 40 <= height <= 260):
        return "Please give weight in **kg** and height in **cm**, for example `/bmi 68 172`."
    m = height / 100
    bmi = weight / m ** 2
    category = ("Underweight" if bmi < 18.5 else "Normal weight" if bmi < 25
                else "Overweight" if bmi < 30 else "Obese")
    return (f"**Your BMI: {bmi:.1f}** ({category})\n\n"
            f"A healthy weight for {height:g} cm is about **{18.5 * m * m:.0f}-{24.9 * m * m:.0f} kg**.\n\n"
            "- BMI is for adults; children need age-based growth charts.\n"
            "- In India, doctors often use lower cut-offs: overweight from 23 and obese from 25.\n"
            "- BMI can't tell muscle from fat, so very muscular people can score high and still be healthy.")


def build_prompt(message):
    """Returns ("say", reply made here without the AI) or ("ask", prompt for the AI)."""
    parts = message.split(None, 1)
    cmd, arg = parts[0], (parts[1].strip() if len(parts) > 1 else "")
    if cmd == "/help":
        return "say", HELP
    if cmd == "/bmi":
        return "say", bmi_reply(arg)
    if cmd in TEMPLATES:
        if not arg:
            return "say", f"Add some text after the command, for example: `{EXAMPLES[cmd]}`"
        return "ask", TEMPLATES[cmd].format(text=arg)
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


def parse(body):
    """Check the browser's JSON and remove personal numbers.

    Returns (message, language, history turns, what was removed); raises ValueError if malformed.
    """
    message, language = body.get("message"), body.get("language", "English")
    history = body.get("history", [])
    if not isinstance(message, str) or not message.strip() or language not in LANGUAGES:
        raise ValueError("bad message or language")
    if not isinstance(history, list):
        raise ValueError("bad history")
    turns = []
    for h in history[-40:]:  # the last 20 exchanges are plenty of context
        if not (isinstance(h, dict) and h.get("role") in ("user", "model") and isinstance(h.get("text"), str)):
            raise ValueError("bad history item")
        # Earlier user messages are cleaned again: the browser keeps what the user typed.
        text = redact(h["text"])[0] if h["role"] == "user" else h["text"]
        turns.append(turn(h["role"], text))
    message, removed = redact(message.strip())
    return message, language, turns, removed


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/":
            return self.send_error(404)
        page = PAGE.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self):
        if self.path != "/chat":
            return self.send_error(404)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= MAX_BODY:
                raise ValueError("bad size")
            message, language, history, removed = parse(json.loads(self.rfile.read(size)))
        except (ValueError, AttributeError):  # bad JSON, wrong shape, too big
            return self.send_error(400, "Bad request")

        kind, text = build_prompt(message)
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
            for chunk in stream_reply(client, history + [turn("user", text)], system):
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
    assert bmi_reply("seventy").startswith("Usage")
    assert "**cm**" in bmi_reply("68 1.72")  # height typed in metres

    assert build_prompt("/help") == ("say", HELP)
    assert build_prompt("/medicine")[0] == "say"
    kind, prompt = build_prompt("/medicine\nparacetamol")
    assert kind == "ask" and '"paracetamol"' in prompt
    assert build_prompt("/xyz hi")[1].startswith("Unknown command")
    assert build_prompt("What is BP?") == ("ask", "What is BP?")

    msg, lang, turns, removed = parse({
        "message": " my number is 9876543210 ", "language": "Kannada",
        "history": [{"role": "user", "text": "mail me at a@b.co"}, {"role": "model", "text": "ok"}]})
    assert msg == "my number is [phone removed]" and lang == "Kannada" and removed == "1 phone number"
    assert turns == [turn("user", "mail me at [email removed]"), turn("model", "ok")]
    for bad in ({"message": ""}, {"message": "x", "language": "French"}, {"message": "x", "history": "no"},
                {"message": "x", "history": [{"role": "system", "text": "x"}]}, {"message": 5}):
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
    print("self-check passed")


if __name__ == "__main__":
    if "--test" in sys.argv:
        self_check()
    elif not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        sys.exit("Set GEMINI_API_KEY first (see README).")  # exit code 1, so a deploy without the key fails visibly
    else:
        client = make_client()
        print(f"MediGuide is running: open http://localhost:{PORT}  (Ctrl+C to stop)", flush=True)
        try:
            ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
        except KeyboardInterrupt:
            pass
