"""Command-line entry point: `aria`, `aria setup`, `aria reindex`, `aria gestures`, …"""
from __future__ import annotations

import argparse
import getpass
import queue
import select
import sys
import time

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Confirm

from . import __version__, auth, secrets
from .config import ARIA_HOME, CONFIG_PATH, PROFILE_PATH, ensure_home, load_config

console = Console()

HELP = """\
**Just say “{wake}, …” or type.** Examples:
- *What's due on Canvas in the next two weeks?*
- *Summarise the week 5 lecture slides for INFO1110 and save them as a note.*
- *Find grad software jobs in Sydney on Seek and apply to the best 3 matches.*
- *Search my documents for my internship offer letter.*
- *Any emails from my tutors this week? Summarise them.*
- *Reply to Dr Chen asking for a two-day extension on Assignment 1.*
- *{wake}, what's new on Ed for COMP2123?*
- *{wake}, read my latest WhatsApp messages from the study group.*
- *{wake}, open Spotify* · *{wake}, put this window on the left half* · *{wake}, quit Word*
- *{wake}, look at my screen — what does this error mean?*
- *Remember how to do this as a skill called weekly-job-hunt.*

Memory: *"remember I prefer short answers"* · `/memory` · `/forget <words>` · `/skills` · `/routines` ·
`/run <routine>` · `/plugins`

Commands: `/listen` mute/unmute mic · `/hands` hand control · `/brain auto|claude|local` · `/inbox` ·
`/deadlines` · `/ed` · `/reindex` · `/browser` open Aria's Chrome (log in to sites, scan WhatsApp QR) ·
`/lock` · `/clear` · `/help` · `/quit`"""


class TerminalUI:
    def __init__(self, name: str = "Mars"):
        self.voice = None
        self.name = name

    def info(self, msg: str) -> None:
        console.print(f"[dim]{msg}[/dim]")

    def ask(self, question: str) -> str:
        console.print(Panel(question, title=f"{self.name} needs you", border_style="yellow"))
        if self.voice:
            self.voice.speak(question)
        return console.input("[yellow]Your answer (press Enter when done): [/yellow]")

    def confirm(self, message: str) -> bool:
        console.print(Panel(message, title="⚠️  Approval needed", border_style="red"))
        if self.voice:
            self.voice.speak("I need your approval on screen.")
        return Confirm.ask("[bold red]Allow this?[/bold red]", default=False)


def cmd_setup() -> None:
    ensure_home()
    console.print(Panel(f"Aria setup — settings live in {ARIA_HOME}", border_style="cyan"))
    if not auth.has_password() or Confirm.ask("Change your unlock password?", default=False):
        auth.set_password()
    console.print("\n[bold]Claude API key[/bold] (powers Chrome tasks; get one at console.anthropic.com).")
    key = getpass.getpass("Paste key, or press Enter to skip/keep current: ").strip()
    if key:
        secrets.set_secret("anthropic_api_key", key)
        console.print("Saved to Keychain.")
    console.print("\n[bold]Canvas access token[/bold] (Canvas → Account → Settings → + New Access Token).")
    tok = getpass.getpass("Paste token, or press Enter to skip/keep current: ").strip()
    if tok:
        secrets.set_secret("canvas_token", tok)
        console.print("Saved to Keychain.")
    console.print("\n[bold]Ed Discussion token[/bold] (edstem.org/au/settings/api-tokens → Create token).")
    ed = getpass.getpass("Paste token, or press Enter to skip/keep current: ").strip()
    if ed:
        secrets.set_secret("ed_token", ed)
        console.print("Saved to Keychain.")
    console.print("\n[bold]Email[/bold]: your USyd (Outlook) email works through the Mac Mail app — add the "
                  "account in Mail › Settings › Accounts if it isn't there yet.")
    if Confirm.ask("Connect Gmail now? (needs a Google OAuth client file — see README)", default=False):
        cmd_connect_gmail(console.input("Path to the client JSON file: ").strip())
    console.print(f"\nNext:\n  1. Edit [cyan]{PROFILE_PATH}[/cyan] with your details (used for job applications)."
                  f"\n  2. Check folders and options in [cyan]{CONFIG_PATH}[/cyan]."
                  "\n  3. Run [bold]aria[/bold], type /browser, and log in to Canvas, Seek, LinkedIn and WhatsApp Web once."
                  "\n  4. Optional: run [bold]aria gestures[/bold] to test hand control with a camera preview.")


def cmd_connect_gmail(path: str | None) -> None:
    from .email_tools import GMAIL_CLIENT_FILE, Gmail

    ensure_home()
    if not path:
        if GMAIL_CLIENT_FILE.exists():
            path = str(GMAIL_CLIENT_FILE)
        else:
            console.print("Usage: aria connect-gmail <client_secret_….json>  (README › Gmail explains how to get it)")
            return
    console.print("A browser window will open — sign in to Google and allow Aria.")
    try:
        email = Gmail.connect(path)
        console.print(f"[green]Gmail connected: {email}[/green] (token saved in your Keychain)")
    except Exception as e:
        console.print(f"[red]Couldn't connect Gmail: {e}[/red]")


class InputPump:
    """One place for everything you can say to Aria: typed lines, "Mars, …" speech, and gestures."""

    def __init__(self, events: queue.Queue):
        self.events = events
        self.prompted = False

    def next(self, prompt: str) -> tuple[str, str]:
        if not self.prompted:
            console.print(prompt, end="")
            self.prompted = True
        while True:
            try:
                ev = self.events.get_nowait()
                console.print()
                self.prompted = False
                return ev
            except queue.Empty:
                pass
            ready, _, _ = select.select([sys.stdin], [], [], 0.15)
            if ready:
                line = sys.stdin.readline()
                if line == "":
                    raise EOFError
                self.prompted = False
                return ("text", line.strip())

    def drain(self, kinds: tuple[str, ...] = ("gesture", "voice")) -> None:
        keep = []
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            if ev[0] not in kinds:
                keep.append(ev)
        for ev in keep:
            self.events.put(ev)


def run(args) -> None:
    cfg = load_config()
    name = cfg["assistant_name"]
    wake = cfg["voice"]["wake_word"].capitalize()
    if not auth.unlock(cfg, name):
        console.print("[red]Locked.[/red]")
        sys.exit(1)

    from .agent import Assistant

    ui = TerminalUI(name)
    assistant = Assistant(cfg, ui)
    events: queue.Queue = queue.Queue()
    pump = InputPump(events)
    voice = listener = hands = None

    if args.listen and cfg["voice"].get("always_listening", True):
        voice, listener = _start_listening(cfg, ui, events)
    elif args.voice or cfg["voice"].get("start_in_voice_mode"):
        voice = _push_to_talk_voice(cfg, ui)
    if args.hands or cfg.get("gestures", {}).get("enabled_on_start"):
        hands = _start_hands(cfg, ui, events)
    from .routines import Scheduler

    scheduler = Scheduler(cfg.get("routines") or [], events)
    scheduler.start()

    status = f"listening for “{wake}”" if listener else "type to chat"
    console.print(Panel(f"[bold]{name}[/bold] v{__version__} unlocked · {assistant.set_mode(assistant.mode)}\n"
                        f"🎙 {status}" + (" · ✋ hand control on" if hands else "") + " · /help for ideas",
                        border_style="green"))
    if args.index:
        with console.status("Checking your documents for changes…") as st:
            stats = assistant.docs.update(lambda n: st.update(f"Indexing {n}…"))
        ui.info(f"Documents: {stats['total_files']} files searchable ({stats['indexed_now']} new/changed).")

    lock_after = cfg["security"]["lock_after_minutes"] * 60
    last_active = time.time()
    try:
        while True:
            hint = f"[bold cyan]You ›[/bold cyan] " if not listener else \
                f"[bold cyan]You ›[/bold cyan] [dim](type, or say “{wake}, …”)[/dim] "
            try:
                kind, text = pump.next("\n" + hint)
            except EOFError:
                break

            if kind == "routine":
                r = scheduler.find(text)
                if r:
                    _run_routine(assistant, r, voice, ui, name)
                continue

            if kind == "gesture":
                if text == "mute_toggle" and listener:
                    ui.info("🎙 Microphone muted." if listener.toggle_mute() else f"🎙 Listening for “{wake}”.")
                elif text == "stop_speaking" and voice:
                    voice.stop_speaking()
                elif text.startswith("did_"):
                    ui.info({"did_close_window": "👎 Closed the window.",
                             "did_launcher": "🤟 Apps screen open: point and pinch to open one (✌️ to leave mouse mode).",
                             "did_mission_control": "☝️ Mission Control."}.get(text, ""))
                elif text.startswith("mode_"):
                    ui.info("✋ Mouse mode: point to move, pinch to click. ✌️ to go back."
                            if text == "mode_mouse" else "✋ Gesture commands on.")
                elif text == "yes":
                    kind, text = "text", "yes"
                    console.print("[cyan]👍 yes[/cyan]")
                if kind == "gesture":
                    continue

            if kind == "voice":
                console.print(f"[cyan]🎙 You said:[/cyan] {text}")
            if not text:
                if voice and not listener:  # push-to-talk: empty Enter = talk
                    voice.stop_speaking()
                    text = voice.listen()
                    if not text:
                        ui.info("(didn't catch that)")
                        continue
                    console.print(f"[cyan]You said:[/cyan] {text}")
                    kind = "voice"
                else:
                    continue

            if lock_after and time.time() - last_active > lock_after:
                console.print("[yellow]Locked after being idle.[/yellow]")
                pump.drain()
                if not auth.unlock(cfg, name):
                    break
            last_active = time.time()

            if kind == "text" and text.startswith("/"):
                cmd, _, rest = text[1:].partition(" ")
                query = None
                if cmd in ("quit", "exit", "q"):
                    break
                elif cmd == "help":
                    console.print(Markdown(HELP.replace("{wake}", wake)))
                elif cmd == "clear":
                    assistant.clear()
                    ui.info("Conversation cleared.")
                elif cmd == "brain":
                    ui.info(assistant.set_mode(rest.strip() or "auto"))
                elif cmd == "reindex":
                    with console.status("Indexing documents…"):
                        ui.info(str(assistant.docs.update()))
                elif cmd == "inbox":
                    query = "Summarise my unread emails from all accounts: who, what, and anything I need to do."
                elif cmd == "deadlines":
                    query = "What's due on Canvas in the next 14 days? Show a short table sorted by date."
                elif cmd == "ed":
                    query = "What's new on Ed in my courses this week? Staff announcements and answers first."
                elif cmd == "browser":
                    assistant.chrome.start()
                    ui.info("Chrome is open. Log in to Canvas, Seek, LinkedIn, WhatsApp Web etc. once.")
                elif cmd == "listen":
                    if listener:
                        ui.info("🎙 Microphone muted." if listener.toggle_mute() else f"🎙 Listening for “{wake}”.")
                    else:
                        voice, listener = _start_listening(cfg, ui, events)
                elif cmd == "hands":
                    if hands:
                        hands.stop()
                        hands = None
                        ui.info("✋ Hand control off.")
                    else:
                        hands = _start_hands(cfg, ui, events)
                elif cmd == "memory":
                    facts = assistant.memory.facts()
                    console.print(Markdown("**What I remember about you** (edit `~/.aria/memory.md`):\n" +
                                           ("\n".join(f"- {f}" for f in facts) or "_nothing yet_")))
                elif cmd == "forget":
                    n = assistant.memory.forget(rest)
                    ui.info(f"Forgot {n} memor{'y' if n == 1 else 'ies'}." if rest else "Usage: /forget <words>")
                elif cmd == "skills":
                    items = assistant.skills.list()
                    console.print(Markdown("**Skills** (`~/.aria/skills/`):\n" +
                                           ("\n".join(f"- **{n}**: {d}" for n, d in items) or "_none yet_")))
                elif cmd == "routines":
                    console.print(Markdown("**Routines** (edit in config.yaml):\n" + (
                        "\n".join(f"- **{r['name']}** at {r['hour']:02d}:{r['minute']:02d} on {', '.join(r['days'])}"
                                  for r in scheduler.routines) or "_none_")))
                elif cmd == "run":
                    r = scheduler.find(rest or "")
                    if r:
                        _run_routine(assistant, r, voice, ui, name)
                    else:
                        ui.info("Usage: /run <routine name> (see /routines)")
                elif cmd == "plugins":
                    tools = assistant.mcp.tool_specs()
                    ui.info("\n".join(t["name"] for t in tools) or "No plugins connected (add mcp_servers in config).")
                elif cmd == "lock":
                    pump.drain()
                    if not auth.unlock(cfg, name):
                        break
                else:
                    ui.info("Unknown command. /help lists them.")
                if query is None:
                    continue
                text = query

            spoken = kind == "voice"
            assistant.voice_mode = spoken
            ui.voice = voice if spoken else None
            with console.status(f"{name} is working on it…"):
                reply = assistant.ask(text)
            console.print(Panel(Markdown(reply), title=name, border_style="magenta"))
            if spoken and voice:
                voice.speak(reply)
                if listener:
                    listener.arm_follow_up()
            assistant.maybe_review()
            pump.drain(("gesture",))  # gestures made while busy don't carry over
    except KeyboardInterrupt:
        pass
    finally:
        console.print("[dim]Bye![/dim]")
        scheduler.stop()
        if listener:
            listener.stop()
        if hands:
            hands.stop()
        if voice:
            voice.stop_speaking()
        assistant.shutdown()


def _run_routine(assistant, routine, voice, ui, name):
    assistant.voice_mode = bool(voice and routine["speak"])
    ui.voice = None
    with console.status(f"☀️  {routine['name']}…"):
        reply = assistant.ask(routine["prompt"], restricted=True, from_user=False)
    console.print(Panel(Markdown(reply), title=f"☀️ {routine['name']}", border_style="yellow"))
    if voice and routine["speak"]:
        voice.speak(reply)


def _start_listening(cfg, ui, events):
    try:
        from .voice import BackgroundListener, Voice

        v = Voice(cfg)
        v._whisper()  # load the speech model before we start
        lst = BackgroundListener(v, events, cfg, log=ui.info)
        lst.start()
        ui.info(f"🎙 Listening for “{cfg['voice']['wake_word'].capitalize()}”. Speech is processed on your Mac; "
                "anything not starting with the wake word is discarded.")
        return v, lst
    except Exception as e:
        ui.info(f"Voice unavailable ({e}). Check the microphone permission for Terminal.")
        return None, None


def _push_to_talk_voice(cfg, ui):
    try:
        from .voice import Voice

        ui.info("Voice on — press Enter on an empty line to talk, Enter again to stop.")
        return Voice(cfg)
    except Exception as e:
        ui.info(f"Voice unavailable: {e}")
        return None


def _start_hands(cfg, ui, events):
    try:
        from .gestures import GestureController

        g = GestureController(cfg, events, log=ui.info)
        g.start()
        ui.info("✋ Hand control on: ✋ mute/unmute · ✊ stop talking · 👍 yes · 👎 close window · "
                "🤟 open an app · ☝️ all windows · swipe = switch/scroll · ✌️ mouse mode (pinch = click, "
                "pinch-hold-move = drag).")
        return g
    except Exception as e:
        ui.info(f"Hand control unavailable: {e}")
        return None


def main() -> None:
    p = argparse.ArgumentParser(prog="aria", description="Your personal AI assistant for macOS.")
    p.add_argument("command", nargs="?", default="run", choices=["run", "setup", "reindex", "reset-password", "connect-gmail", "gestures"])
    p.add_argument("target", nargs="?", help="for connect-gmail: path to your Google OAuth client JSON")
    p.add_argument("--voice", action="store_true", help="push-to-talk voice (when always-listening is off)")
    p.add_argument("--no-listen", dest="listen", action="store_false", help="don't listen for the wake word")
    p.add_argument("--hands", action="store_true", help="start with hand control on")
    p.add_argument("--no-index", dest="index", action="store_false", help="skip document scan at start")
    args = p.parse_args()
    if args.command == "setup":
        cmd_setup()
    elif args.command == "connect-gmail":
        cmd_connect_gmail(args.target)
    elif args.command == "gestures":
        from .gestures import GestureController

        console.print("Camera preview — try ✋ ✊ 👍 ✌️ and swipes. Press q in the window to quit.")
        evq: queue.Queue = queue.Queue()
        g = GestureController(load_config(), evq, log=console.print, preview=True)
        g.apply = lambda acts: [console.print(f"[cyan]{a}[/cyan]") for a in acts if a[0] != "move"]  # preview: show, don't act
        g._loop()
    elif args.command == "reset-password":
        cfg = load_config()
        if auth.unlock(cfg):
            auth.set_password()
    elif args.command == "reindex":
        cfg = load_config()
        from .documents import DocumentIndex
        from .llm import OllamaBackend

        b = cfg["brain"]
        try:
            local = OllamaBackend(b["ollama_host"], b["local_model"], b["embed_model"])
            local.client.list()
            embed = local.embed
        except Exception:
            console.print("[yellow]Ollama not running — indexing for keyword search only.[/yellow]")
            embed = None
        idx = DocumentIndex(cfg, embed)
        with console.status("Indexing…") as st:
            stats = idx.update(lambda n: st.update(f"Indexing {n}"))
        console.print(stats)
    else:
        run(args)


if __name__ == "__main__":
    main()
