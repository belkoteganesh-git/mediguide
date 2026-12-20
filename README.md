# MediGuide – AI Doctor Bot

A chat website that explains health topics in simple words: symptoms, diseases, medicines,
lab reports, doctor's notes, nutrition, mental health and first aid. You can type, record a
voice note, or drop in a lab report, prescription or scan. Built for the course
**Prompt Engineering** (V-Sem, CSE-AI & DS, SNPSU) as an example of Module V,
*Industry Applications: Healthcare*.

> MediGuide is an AI health educator, **not a doctor**. It does not diagnose and can make
> mistakes. In an emergency, call 112.

## Features

| Feature | How to use | Prompt-engineering idea | Module |
|---|---|---|---|
| Health Q&A | Type any question | Role instruction with safety rules (system prompt) | II, V |
| Symptom check | 🤒 Symptoms, or `/symptoms …` | Urgency classification with a fixed output format | III, V |
| Medicine info | 💊 Medicine, or `/medicine …` | Structured template; safe dosing rules | II, V |
| Lab report explainer | 🧪 Lab report, or `/report …` | Report generation: table + summary | V |
| Doctor's note simplifier | 📝 Simplify, or `/simplify …` | Clinical note summarization | V |
| Files | 📎, or drag photos, PDFs or text files onto the page | Multimodal prompt: the file plus instructions for explaining it | V |
| Voice notes | 🎤, speak for up to 2 minutes | Multimodal prompt: audio in, a "You said:" summary first | V |
| BMI calculator | ⚖️ BMI, or `/bmi 68 172` | Plain kg and cm are worked out in Python with no AI; anything else (a sentence, feet, pounds) goes to the AI with a fixed template that shows its working | II |
| 5 languages | Language menu (English, Hindi, Kannada, Tamil, Telugu) | Controlling the output language | III |
| Emergency check | Automatic | Rule-based safety layer in front of the AI: 112 / 108 / Tele-MANAS 14416 | IV |
| Privacy guard | Automatic | Phone, email and Aadhaar numbers removed from typed text; the AI is told never to repeat personal details from files (data leakage) | IV |
| Bias rule | Automatic | System prompt forbids assumptions from gender, religion, caste, region or income | IV |
| Login | Email and a 6-digit code | Only logged-in people can use the AI quota | – |
| Saved chats | List on the left (☰ on phones): open, 📌 pin, ✏️ rename or 🗑️ delete | Conversation memory: a reopened chat sends its earlier turns back as context; saved encrypted to the user's account, so it shows up on any device | II, IV |

## Setup

In the `mediguide` folder:

```powershell
pip install -r requirements.txt
```

MediGuide uses the same free Gemini key as PromptCoach (the `GEMINI_API_KEY` environment
variable). On a new computer, get a key at https://aistudio.google.com, then run this and
paste the key when asked:

```powershell
[Environment]::SetEnvironmentVariable('GEMINI_API_KEY', (Read-Host 'Paste your Gemini key'), 'User')
```

Open a new terminal afterwards so it sees the key. Never put the key in the code.

### Email for login codes

A small Google Apps Script, `mail_script.gs`, sends the login codes from your own Gmail. It's
free, needs no card and sends up to 100 codes a day. Render's free plan blocks the normal email
ports, so the server hands each code to the script over HTTPS. Without it, the code is printed
in the terminal instead, which is fine at home.

1. Open https://script.google.com, signed in with the Gmail the codes should come from, and
   click **New project**.
2. Replace the sample code with everything in `mail_script.gs`. On the `KEY` line, put a long
   random password between the quotes (`[guid]::NewGuid().ToString('N')` in PowerShell makes
   one), then save with Ctrl+S.
3. Click **Deploy > New deployment**, click the gear next to "Select type" and choose
   **Web app**. Set **Execute as** to **Me** and **Who has access** to **Anyone**, then click
   **Deploy**.
4. Click **Authorize access** and pick your account. Google warns that it hasn't verified the
   app, because it's your own script: click **Advanced**, then **Go to … (unsafe)**, then
   **Allow**. The script can send email as you, but it can't read your mail.
5. Copy the **Web app URL** (it ends in `/exec`). Set `MAIL_URL` to it and `MAIL_KEY` to the
   password from step 2, the same way as the Gemini key.

After editing the script, deploy it again (**Deploy > Manage deployments**, edit, **New
version**); until then the old version keeps running. The URL stays the same.

### Database for saved chats

Saved chats are kept in a free [Neon](https://neon.com) Postgres database, so they follow each
user to any device. Neon's free plan needs no card and doesn't pause idle projects.

1. Sign up at https://neon.com with GitHub or Google.
2. Create a project. Pick the region **AWS Asia Pacific (Singapore)**, next to the Render server.
3. On the project's dashboard click **Connect** and copy the connection string (it starts with
   `postgresql://`).
4. Set `DATABASE_URL` to it on Render (see *Deploy on Render*). MediGuide makes its table by itself.

Without `DATABASE_URL` everything else works, but chats aren't saved. To save chats at home
too, set it the same way as the Gemini key.

## Run

In the `mediguide` folder:

```powershell
python app.py
```

Then open http://localhost:8001 and log in with your email. Without an email service, the
code is printed in the terminal.

Self-check (no AI call, no key needed):

```powershell
python app.py --test
```

## Deploy on Render (free)

`render.yaml` already holds the settings (a free Python web service in Singapore):

1. Push this folder to a GitHub repository.
2. In the [Render Dashboard](https://dashboard.render.com) click **New > Blueprint**, connect
   GitHub and pick the repository.
3. Paste your Gemini key when Render asks for `GEMINI_API_KEY`, then click **Deploy Blueprint**.
   This command copies the key without showing it:

   ```powershell
   [Environment]::GetEnvironmentVariable('GEMINI_API_KEY','User') | Set-Clipboard
   ```

4. On the service's **Environment** page, add `MAIL_URL` and `MAIL_KEY` (see *Email for login
   codes*) and `DATABASE_URL` (see *Database for saved chats*). Render makes `SESSION_SECRET`
   by itself.

Don't add a card on Render: without one, going over a free limit pauses the site until next
month instead of billing you.

Every push to `main` redeploys the site. On the free plan it sleeps after 15 minutes without
visitors, and the next visit takes about a minute to wake it.

## How it works

- `app.py` holds the prompts, the safety checks, the login, the Gemini calls and a small web
  server (Python standard library, plus psycopg for the chat database). `index.html` is the chat
  page and `login.html` the login page.
- **Login:** the server makes a 6-digit code that works once, for 10 minutes, with 5 guesses,
  and `mail_script.gs` emails it from your Gmail. Then the server sets a cookie signed with
  `SESSION_SECRET` that lasts 7 days. No passwords or user list are stored.
- **Saved chats** are kept in the Neon database, one row per chat, under a name signed from
  the email (the database never sees email addresses). The browser encrypts each chat with
  AES-GCM before sending it, using a key the server makes from `SESSION_SECRET` and the email,
  so the database only holds locked data. Files and voice notes aren't saved, only their names.
- Every typed message first goes through the **privacy guard** and the **emergency check** in
  Python. Emergency numbers appear immediately, before the AI answers.
- **Files and voice notes** go to Gemini with the message. The browser turns voice notes into
  16 kHz WAV, a format Gemini always reads. Up to 5 files and 10 MB per message.
- Replies stream in word by word. Free Gemini models are often busy or out of daily quota, so
  `MODELS` lists four models, best first. A model that fails is skipped for 10 minutes. The
  first reply after a busy spell can take about 30 seconds; the ones after it take a few seconds.
- The API key stays on the server. Run at home, the server only accepts connections from your
  own computer; on Render (which sets `RENDER`) it accepts visitors from anywhere.

## Limits

- The privacy guard does not catch names or addresses, and it can't look inside files or
  voice notes, so cover personal details before attaching.
- The emergency check matches typed English words only; for voice notes, files and other
  languages the AI's own safety rules are the only layer.
- Files are sent with one message only. Follow-up questions rely on the AI's earlier answer.
- Logging out clears the cookie in that browser; a copied cookie keeps working until it expires.
- Each user can save about 20 MB of chats (hundreds of long chats). The chat list downloads every
  chat in full; Neon's free plan moves 5 GB a month, plenty for a class project.
- Render's own free database is deleted after 30 days and its disk resets on every restart,
  which is why the chats live on Neon.
- If `SESSION_SECRET` changes, chats saved before can't be opened any more. At home it changes
  on every restart unless you set it yourself.
- Gmail lets the script send 100 login codes a day. People who log in see the Gmail address
  the codes come from; to keep yours private, set the script up in a separate Gmail account.
- On Gemini's free tier, Google may use what is sent to improve its products, and people may
  read it. Use sample reports, not real patients' records.
- Emergency numbers are for India. For other countries, change them in `app.py` (`SYSTEM`) and
  `index.html` (`NOTES`).
- The backup "lite" models write regional languages less cleanly than the main models.
