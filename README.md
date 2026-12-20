# MediGuide – AI Doctor Bot

A chat website that explains health topics in simple words: symptoms, diseases, medicines,
lab reports, doctor's notes, nutrition, mental health and first aid. Built for the course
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
| BMI calculator | ⚖️ BMI, or `/bmi 68 172` | Worked out in Python; no AI needed | – |
| 5 languages | Language menu (English, Hindi, Kannada, Tamil, Telugu) | Controlling the output language | III |
| Emergency check | Automatic | Rule-based safety layer in front of the AI: 112 / 108 / Tele-MANAS 14416 | IV |
| Privacy guard | Automatic | Phone, email and Aadhaar numbers removed before sending (data leakage) | IV |
| Bias rule | Automatic | System prompt forbids assumptions from gender, religion, caste, region or income | IV |

## Setup

```powershell
pip install google-genai
```

MediGuide uses the same free Gemini key as PromptCoach (the `GEMINI_API_KEY` environment
variable). On a new computer, get a key at https://aistudio.google.com, then run this and
paste the key when asked:

```powershell
[Environment]::SetEnvironmentVariable('GEMINI_API_KEY', (Read-Host 'Paste your Gemini key'), 'User')
```

Open a new terminal afterwards so it sees the key. Never put the key in the code.

## Run

In the `mediguide` folder:

```powershell
python app.py
```

Then open http://localhost:8001.

Self-check (no AI call, no key needed):

```powershell
python app.py --test
```

## Deploy on Render (free)

`render.yaml` already holds the settings (a free Python web service in Singapore), so the
only thing to enter is the key:

1. Push this folder to a GitHub repository.
2. In the [Render Dashboard](https://dashboard.render.com) click **New > Blueprint**, connect
   GitHub and pick the repository.
3. Paste your Gemini key when Render asks for `GEMINI_API_KEY`, then click **Deploy Blueprint**.
   This command copies the key without showing it:

   ```powershell
   [Environment]::GetEnvironmentVariable('GEMINI_API_KEY','User') | Set-Clipboard
   ```

Every push to `main` redeploys the site. On the free plan it sleeps after 15 minutes without
visitors, and the next visit takes about a minute to wake it. The site is public, so anyone
with the link uses your free Gemini quota.

## How it works

- `app.py` holds the prompts, the safety checks, the Gemini calls and a small web server
  (Python standard library only). `index.html` is the chat page.
- Every message first goes through the **privacy guard** and the **emergency check** in Python.
  Emergency numbers appear immediately, before the AI answers.
- Replies stream in word by word. Free Gemini models are often busy or out of daily quota, so
  `MODELS` lists four models, best first. A model that fails is skipped for 10 minutes. The
  first reply after a busy spell can take about 30 seconds; the ones after it take a few seconds.
- The API key stays on the server. Run at home, the server only accepts connections from your
  own computer; on Render (which sets `PORT`) it accepts visitors from anywhere.

## Limits

- The privacy guard does not catch names or addresses.
- The emergency check matches English words only; the AI's own safety rules are the second layer.
- Emergency numbers are for India. For other countries, change them in `app.py` (`SYSTEM`) and
  `index.html` (`NOTES`).
- The backup "lite" models write regional languages less cleanly than the main models.
