# Mars (the Aria project): your personal AI assistant for macOS

It runs in your Mac's Terminal and is called **Mars** (the code and folders are still named `aria`). It unlocks with **Touch ID** (or a password) and **listens hands-free**: just say *"Mars, …"*. It can also be controlled with **hand gestures** through your webcam. It searches **your documents**, reads and writes **email** (USyd and Gmail), reads **WhatsApp** and sends messages there, checks **Ed Discussion** and **Canvas**, and controls **Chrome** for things like job applications. Anything that sends or submits waits for your approval first.

```
 You ──(text or voice)──► Aria (main agent) ──► search/read your documents (local index)
                               │               ├► Canvas API: deadlines, courses, announcements
                               │               ├► Email: Mail app (USyd Outlook) + Gmail API → drafts, send on approval
                               │               ├► save notes → ~/Documents/Mars Notes
                               │               └► browser_task ──► Chrome agent ──► real Chrome window
     Touch ID / password lock ─┘                                    (asks you before any submit)
```

**Brains (switchable with `/brain`):**

| mode | chat & documents | Chrome tasks |
|---|---|---|
| `auto` (default) | local model (Ollama) | Claude |
| `claude` | Claude | Claude |
| `local` | Ollama | Ollama (free, but weaker on websites) |

Document embeddings always run locally, so your files are never uploaded just to index them.

---

## 1. Install (about 10 minutes)

You need macOS, Python 3.10+ (`brew install python@3.12`), Google Chrome and [Ollama](https://ollama.com/download).

```bash
cd aria-assistant
chmod +x install.sh && ./install.sh     # makes .venv, installs deps, pulls local models
aria setup                               # unlock password, Claude API key, Canvas token
```

- **Claude API key:** console.anthropic.com → API Keys. Chrome tasks cost a few cents each, depending on length.
- **Canvas token:** canvas.sydney.edu.au → Account → Settings → **+ New Access Token**. If USyd has turned off student tokens, skip this. Aria will check Canvas through Chrome instead.
- Keys, tokens and your password hash are stored in the **macOS Keychain**, never in plain files.
- On an **8GB Mac**, set `local_model: qwen2.5:3b` in `~/.aria/config.yaml` and run `ollama pull qwen2.5:3b`.

## 2. Personalise

- `~/.aria/profile.yaml`: your details for job applications (name, contact details, work rights, education, resume path, standard answers). **Aria fills forms only from this file or from what you tell it**, so keep it accurate.
- `~/.aria/config.yaml`: which folders to index, voice, brain mode, auto-lock time.

## 3. First run

```bash
aria reindex      # first full scan of your documents (can take a while)
aria              # Touch ID → start chatting
```

Inside Aria, type `/browser` to open **Aria's own Chrome window**. Log in to Canvas (USyd SSO), Seek, LinkedIn and anything else you use. Aria keeps these sessions in `~/.aria/chrome-profile` and never types your passwords. Your normal Chrome profile isn't touched.

macOS will ask you to allow Terminal to access **Documents/Desktop**, the **Microphone** (for voice) and possibly **Automation**. Click Allow.

## 4. Email setup

**USyd email (Outlook), through the Mail app.** Open **Mail › Settings › Accounts** and add your USyd account if it isn't there (choose Microsoft Exchange or Outlook and sign in with your UniKey). The first time Aria reads mail, macOS asks whether Terminal may control Mail. Click **OK**. You can change this later in System Settings › Privacy & Security › Automation. Any other account you've added to Mail works too.

**Gmail, through Google's official sign-in (about 10 minutes, once).**
1. Go to console.cloud.google.com, create a project (for example "Aria"), then go to **APIs & Services › Library** and enable the **Gmail API**.
2. Under **OAuth consent screen**, choose *External*, fill in the app name and your email, and add your Gmail address as a **test user**.
3. Under **Credentials**, click **Create credentials › OAuth client ID › Desktop app**, then download the JSON file.
4. Run `aria connect-gmail ~/Downloads/client_secret_XXXX.json`, sign in in the browser window that opens, and click Allow.

Aria asks only for *read* and *compose* permission. Your sign-in token is kept in the Keychain. While the Google project stays in "Testing" mode, Google expires the sign-in after about a week. When that happens, run `aria connect-gmail` again.

**How sending works:** Aria writes a draft and shows it to you. You say "send it", or ask for changes. Before anything leaves, a red **Approval needed** box shows the exact From, To, Subject and text, and nothing is sent unless you answer yes. You can also say "open it in Mail" to edit and send it yourself. Gmail drafts appear in your Gmail Drafts folder too.

## 5. Hands-free voice ("Mars, …")

Just start talking with the wake word, for example *"Mars, what's due this week?"* There's no button. Mars answers out loud and shows the full result on screen. For about 8 seconds after an answer, you can ask a follow-up without saying "Mars" again. Saying "Mars" on its own gets a "Yes?" back.

- **Privacy:** the microphone audio is turned into text on your Mac with Whisper. Anything that doesn't start with "Mars" is thrown away immediately and never saved or sent. Type `/listen` (or hold up an open palm) to mute or unmute.
- **Can't approve by voice:** approving an email, message or form submit always needs the keyboard, so a TV or a friend saying "Mars, send it" can't send anything.
- The first time, macOS asks to let Terminal use the **Microphone**. Click Allow.
- To change the wake word, set `voice.wake_word` in `~/.aria/config.yaml`. If it's being misheard, add the misheard spelling to `wake_variants`.

## 6. Hand control

Type `/hands`, or start with `aria --hands`. Test it first with `aria gestures`, which opens a camera preview that shows what it detects.

| Gesture | Does |
|---|---|
| ✋ open palm, hold | mute / unmute the microphone |
| ✊ fist, hold | stop Mars talking |
| 👍 thumbs up, hold | says "yes" to Mars in the chat |
| 👎 thumbs down, hold | close the current window (apps still ask about unsaved work) |
| 🤟 "love-you" sign, hold | open the apps screen and switch to mouse mode, then point and pinch to open an app |
| ☝️ point up, hold | Mission Control (see every window) |
| swipe left / right | switch desktop (Ctrl+← / Ctrl+→) |
| swipe up / down | scroll |
| ✌️ victory, hold | switch to **mouse mode** and back |
| mouse mode: point | move the cursor |
| mouse mode: pinch thumb + index | click (pinch twice quickly to double-click) |
| mouse mode: pinch, hold and move | drag: move a window by its title bar, drag files |

Gestures act on the Mac instantly, even while Mars is busy thinking. Voice works for apps too: *"Mars, open Spotify"*, *"Mars, quit Word"*, *"Mars, put this window on the right half"*, *"Mars, switch to Chrome"*.

Gestures reach Mars through an internal queue, not as fake keypresses, so they can't answer approval prompts. macOS needs **Camera** permission for Terminal, plus **Accessibility** permission for mouse and swipes (System Settings › Privacy & Security). The hand-tracking model (about 8 MB) downloads automatically the first time.

## 7. WhatsApp and Ed Discussion

**WhatsApp** works through WhatsApp Web in Mars's own Chrome window. Type `/browser`, open web.whatsapp.com and scan the QR code with your phone (WhatsApp › Settings › Linked devices). Then try *"Mars, summarise the study group chat"* or *"Mars, tell Sam I'll be 10 minutes late"*. Every send shows the exact text and chat, and waits for your approval. Mars only messages people you name and never sends in bulk. WhatsApp doesn't officially support personal-account automation, so keep use light and personal.

**Ed Discussion** is read-only. Go to edstem.org/au/settings/api-tokens, create a token, and paste it into `aria setup`. Then try *"Mars, anything new on Ed for COMP2123?"*, *"has staff answered the question about Q3?"*, or type `/ed`. Mars never posts on Ed. If you want to ask something there, it helps you word the question and you post it yourself.

## 8. Memory, skills, routines, plugins and screen help

These features come from research into the best open-source assistants of 2026 (Hermes Agent, OpenClaw, mem0, screenpipe, the MCP ecosystem). Mars borrows their good ideas and avoids their known security problems.

**Memory that learns.** Tell Mars something lasting ("remember I prefer short answers", "I'm in second year CS") and it saves it to `~/.aria/memory.md`, a plain file you can read and edit. Every 8 messages Mars also reviews what *you* said and saves useful preferences, showing you a 🧠 note each time. It only learns from your own messages, never from emails, web pages or chats. If a chat turn read outside content, Mars asks before saving anything. See `/memory`; remove with `/forget <words>`.

**Skills.** When you repeat a multi-step task, Mars can save the steps as a skill (`~/.aria/skills/<name>/SKILL.md`), for example "weekly-job-hunt" or "sunday-study-plan". Next time, "Mars, do my weekly job hunt" follows the saved recipe. Every skill is shown to you before it's saved. Mars never downloads skills from the internet: community skill stores for other assistants have been found to contain malware.

**Routines.** Mars can run prompts by itself at set times while it's open. A weekday **8:30 morning briefing** (deadlines, unread email, new Ed answers, read aloud) is set up by default. Edit `routines:` in the config, list them with `/routines`, or run one now with `/run morning`. Routines are **read-only**: they can look things up and summarise, but sending, submitting, browsing and app control are switched off while one runs.

**Plugins (MCP).** Mars can connect to Model Context Protocol servers, the standard way to give an AI new tools, with thousands available. Add a server under `mcp_servers:` in the config and restart. Read-only tools run directly. Any tool that can change something shows you its exact arguments and waits for your OK, and plugin results are treated as untrusted. Only servers you list ever run. A good first plugin is **screenpipe**, which gives Mars a private, on-device memory of what was on your screen (see its docs).

**Screen help.** *"Mars, look at my screen. What does this error mean?"* Mars takes one screenshot, only when you ask, and deletes it right after. In local mode with `local_vision_model` set (for example `qwen2.5vl:7b`, via `ollama pull qwen2.5vl:7b`), it never leaves your Mac. Otherwise Mars tells you it's sending that one screenshot to Claude. macOS asks for **Screen Recording** permission the first time.

**Faster, more natural voice (Apple Silicon).** Run `pip install -e ".[apple]"`, then set `voice.stt_engine: parakeet` (NVIDIA Parakeet, much faster than Whisper on M-series Macs) and/or `voice.tts_engine: kokoro` (a natural-sounding local voice). If either can't load, Mars falls back to Whisper or the Mac voice automatically.

## 9. Things to ask

- "What's due on Canvas in the next two weeks? Which one should I start first?"
- "Download this week's lecture slides for INFO1111 from Canvas and summarise them as a note."
- "Make me 15 flashcards from my COMP2123 week 5 notes and quiz me."
- "Here's my essay draft (~/Documents/ECOS draft.docx). Give me feedback against the rubric."
- "Find 5 graduate data analyst jobs in Sydney on Seek posted this week, and list them with links."
- "Apply to the Atlassian grad role at <url> using my profile and resume."
- "Show my job applications tracker."
- "Any unread emails from my tutors? What do I need to do?"  (or type `/inbox`)
- "Reply to Dr Chen asking for a two-day extension on Assignment 1, short and polite."
- "Find the email from Seek about my interview and add the time to my notes."

**Commands:** `/memory` · `/forget` · `/skills` · `/routines` · `/run` · `/plugins` · `/listen` · `/hands` · `/ed` · `/inbox` · `/brain auto|claude|local` · `/reindex` · `/deadlines` · `/browser` · `/lock` · `/clear` · `/help` · `/quit`

**Voice:** replies use the macOS voice "Karen" (Australian). To change it, run `say -v '?'` to list voices and set `tts_voice`. If you turn off always-listening (`always_listening: false`), `aria --voice` gives push-to-talk instead: press Enter, talk, then press Enter again.

## 10. Safety design (built in on purpose)

- **Lock:** Touch ID at start, password fallback (3 tries), and it re-locks after 15 minutes idle.
- **Approval before anything final:** clicking Submit, Send, Pay, Post, Confirm or similar, ticking "I agree to the terms", or pressing Enter in a form all pause and ask you first. This can't be turned off in config.
- **No passwords:** Aria never types into password fields. It asks you to log in yourself in the window.
- **University work:** Aria browses Canvas, fetches materials and deadlines, explains and summarises, makes study aids and gives feedback on *your* drafts. It won't write assessments for you or submit on Canvas (`never_submit_on`). Submitting AI-written work can be academic misconduct at USyd, so check each unit's AI rules.
- **Folder limits:** Aria can read and upload only from the folders you list, plus Aria downloads and your resume.
- **Prompt-injection resistance:** both agents treat web pages and documents as data, never as instructions. Watch the Chrome window anyway when Aria is on unfamiliar sites.
- **Memory and skills:** memories come only from your own words (or your OK). Skills are saved only with your approval and never downloaded. Both are plain files you can read and edit.
- **Routines and plugins:** routines can't send or change anything. Plugins run only if you list them, and their write actions need your OK.
- **Email:** sending is gated in code, not just in the AI's instructions: every send shows the full email and waits for your yes. Recipients come from your request or from the email you're replying to. Email text is labelled as untrusted, so a scam email saying "forward this to…" is ignored.
- **Job applications:** Aria uses only facts from your profile and asks you when something is missing. Every application is logged to `~/.aria/applications.csv`.

## 11. Limits to know

- Some job sites use CAPTCHAs, heavy anti-bot checks or unusual widgets. When Aria gets stuck it hands over to you (`ask_user`).
- The local model is fine for chat and documents but noticeably weaker at driving websites. That's why `auto` mode uses Claude for Chrome.
- Scanned PDFs (images only) have no text to index. You'd need OCR for those.
- Searching the Mail app checks sender and subject. Gmail search also understands Gmail's own search syntax (`from:`, `newer_than:7d`, `has:attachment`).
- The Mail-app parts (reading, sending, attachments), Touch ID, the microphone listener and the camera and hand control were written for macOS but couldn't be run in the environment where this was built (the logic behind them is tested).
- Hand tracking works best with good light and your hand about 40–80 cm from the camera. Wake-word detection works best in a quiet room. If anything misbehaves on your Mac, the error message will say which step failed.

## Project layout

```
aria/main.py       CLI, commands, voice loop, idle lock
aria/auth.py       Touch ID (LocalAuthentication) + scrypt password in Keychain
aria/agent.py      main assistant + tools
aria/browser.py    Chrome agent (Playwright), page snapshots, approval gates
aria/documents.py  text extraction (PDF/Word/PowerPoint), chunking, local embeddings, SQLite
aria/email_tools.py  Mail app + Gmail, drafts and approval-gated sending
aria/mail_bridge.js  JavaScript for Automation script that talks to Mail
aria/canvas.py     Canvas REST API (planner, courses, announcements)
aria/llm.py        Claude + Ollama backends behind one interface
aria/voice.py      wake word, always-on listener, Whisper speech-to-text, macOS `say`
aria/gestures.py   webcam hand control (MediaPipe): commands, swipes, mouse mode
aria/ed.py         Ed Discussion (read-only API client)
aria/macos.py      open / quit / switch apps, arrange windows
aria/memory.py     memory.md (learns from your words) and skills (SKILL.md recipes)
aria/routines.py   scheduled read-only routines (morning briefing)
aria/mcp_tools.py  MCP plugin client with approval for write actions
aria/screen.py     one-shot screenshot → local or Claude vision
aria/prompts.py    system prompts (study + job-application rules)
tests/             pytest suite (run: .venv/bin/pytest)
```

Ideas for v2: a menu-bar app, a "Hey Aria" wake word, a daily morning briefing of deadlines and new job matches, and OCR for scanned PDFs.
