"""The control script for the slash commands. One verb per command.

The slash commands change settings, and nobody edits JSON by hand. Each
command runs this script with one verb. The script writes the flag or the
settings file that the hooks read, and prints one plain line with the new
state. This script does not pack. The hooks read the state again on each
event, and a change applies from the next agent.

  python dpctl.py status
  python dpctl.py on                        /densepack: packing on, defaults back
  python dpctl.py off                       /dense-off: each hook stops
  python dpctl.py remove                    /dense-remove: restore the packed
                                            instruction files and delete the
                                            DensePack files
  python dpctl.py bakpack [folder]          /bakpack: pack the instruction files of
                                            that folder
  python dpctl.py densetext                 /densetext: more output and short
                                            files stay text
  python dpctl.py densedoctor               /densedoctor: check the install and
                                            draw one test image
  python dpctl.py maxpack|maxoff            /maxpack and /max-off: Sonnet gets
                                            images or plain text
  python dpctl.py stylepack|styleoff        /stylepack and /style-off: the writing
                                            rules on or off
  python dpctl.py receipts quiet            the default, no receipt table (the
                                            table of what each image saved)
                                            in the reply
  python dpctl.py receipts default|verbose|light
                                            the receipt shapes, for the rare
                                            case when you want one in the reply
  python dpctl.py receipts full|line|off    the old words, still accepted
  python dpctl.py totals on|off|auto        the CONVERSATION TOTALS row
  python dpctl.py keep images|reports|both|off [folder]
                                            which copies stay after the session
  python dpctl.py vault [megabytes]         list the vault, or set its cap
  python dpctl.py keep <conversation>       copy one conversation out of it
  python dpctl.py reader auto|fable|opus|sonnet
                                            names the model when the plugin
                                            cannot read it from the transcript.
                                            One text size serves each model
  python dpctl.py stylecard on|off          the writing rule check on or off
  python dpctl.py agents                    the agents that started, and their
                                            models
  python dpctl.py help                      /helppack: the command table

Each verb above is one setting, and a setting needs no command of its own.
"""

import os
import re
import sys
from pathlib import Path

# The slash commands start this file without run_once.py. This file has its
# own version check. Pillow 12 has no wheel for Python below 3.10.
if sys.version_info < (3, 10):
    print("DensePack needs Python 3.10 or newer. This Python is %d.%d." % sys.version_info[:2])
    sys.exit(0)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (disabled,
                    lead_model_name, font_size, keep_promote,
                    off_flag_path, resolved_reader, tmp_dir, vault_cap_bytes,
                    vault_folders, vault_trim_all, vault_work_files,
                    OFF_FLAG, QUIET_FLAG, CODE_PX,  # noqa: E402
                    READER_SIZES, RECEIPTS_ALIASES, SETTINGS_ALLOWED,
                    SETTINGS_DEFAULTS, read_leads, settings,
                    write_settings)



def caller_session():
    """Return the session of this dpctl call, or "" when there is none.

    Claude Code exports CLAUDE_CODE_SESSION_ID into the environment of each
    Bash and PowerShell tool call. The slash commands reach dpctl.py through
    the Bash tool, or through the PowerShell tool when there is no Bash tool.
    The window that typed /dense-off then names itself. No value goes
    through a hook, and the code guesses nothing.

    The last id in read_leads() can name a different window. This function
    reads the variable and does not guess from that list. Claude Code also
    sets the variable inside the Bash call of a subagent, where it holds the
    session id of the parent. An agent that stops the plugin stops its own
    session.

    The value is empty when dpctl.py runs from a terminal, where there is no
    session. off_flag_path() then writes the bare file that each session
    checks, which is the correct result for a run from a terminal.
    """
    return os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()


def prune_off_flags(keep=""):
    """Delete the off switches of sessions that ended.

    Without this, a per-session file stays on disk forever, one per window
    that ever stopped the plugin. read_leads() holds the last ten sessions,
    the same as in the rest of the plugin. A file whose id is not on that
    list belongs to a window that did not start in the last ten sessions.

    keep is the session of the caller. The function never prunes it,
    whatever the leads list holds. A window can reach dpctl.py before its
    SessionStart hook records it. A sweep that deletes the file that this
    window wrote makes /dense-off do nothing.

    An empty leads list prunes nothing. It means that the plugin recorded no
    session yet, not that each session ended. A sweep on it deletes the
    switch of a live neighbor in a new project.
    """
    live = set(read_leads())
    if not live:
        return
    for path in tmp_dir().glob(OFF_FLAG + "-*"):
        session = path.name[len(OFF_FLAG) + 1:]
        if session in live or session == str(keep):
            continue
        try:
            path.unlink()
        except OSError:
            pass


# The /helppack output. Each "default" below matches SETTINGS_DEFAULTS in
# common.py. Each "permanent" line names a behavior with no key in
# SETTINGS_ALLOWED.
HELP_TABLE = """DensePack commands.

Permanent while DensePack is on. No command stops one of these alone.
Only /dense-off stops them all.

| Permanent behavior | What it does |
| --- | --- |
| The standing reminder | On a message with a pasted image, DensePack adds a card on how to read condensed images |
| Report packing | DensePack packs the report of each finished subagent into an image when the image costs less than the text |
| Brief packing | In auto and bypassPermissions mode, DensePack packs each brief over the threshold into an image before the subagent starts. In other modes, the subagent gets the brief as text |
| One text size | DensePack packs each report and brief at one text size for all models. Each image is between 700 and 952 px wide, at the width that costs the fewest tokens. Longer texts make taller images or more images. It is not a setting |
| Reject when worse | DensePack deletes images that cost more than the text and sends the text |
| Haiku gets text | Haiku 5.5 got about 95% of the bench checks right from images, far better than Haiku 4.5. Its misses were code facts, so Haiku still gets plain text |
| Sonnet gets images | Sonnet gets images. Type /max-off to send it plain text |
| The delivery rule | Subagents that get images also get the session note and the rules. The guidance on images comes with the first image. Haiku subagents get no note |
| The manifest | Each agent that finishes gets a row, packed or not |
| The vault | DensePack copies each packed image and its text to .claude/densepack-vault, one folder per conversation. The copies stay when DensePack prunes .claude/tmp. When the vault is over 200 MB, DensePack deletes the oldest working files. When the conversation folders alone are over 200 MB, it deletes the oldest folders |
| The spawn log | Each agent from the Agent tool also gets a row at its start, with the model that it runs on. The log changes nothing |
| Instruction files as images | When you run /bakpack, DensePack renames each instruction file of the folder to <name>.bakpack and puts a short pointer to images in its place. It is not automatic. Session start only keeps packed files up to date. /bak-off puts the text back. It also works on files that DensePack 2.0.1 or older packed on its own |

| Command | What it sets | Is this the default |
| --- | --- | --- |
| /densepack | It turns packing on and sets each setting below back to its default | Yes. This command is the reset |
| /dense-off | It stops all DensePack hooks in this session | No |
| /dense-remove | Puts the text of each packed instruction file back from its .bakpack and removes the settings that DensePack added. It also deletes the DensePack files that /plugin uninstall leaves. Run it before the uninstall, or in Cowork before you remove DensePack on claude.ai | Sets nothing |
| /bakpack [folder] | Experimental: the benches did not run it, so it has not been thoroughly tested. With no folder, it packs the instruction files of this project and its memory index MEMORY.md. With a folder, it packs CLAUDE.md, .claude/CLAUDE.md, CLAUDE.local.md, AGENTS.md and .claude/rules/*.md of that folder, and /bakpack ~/.claude packs your personal CLAUDE.md. Running it costs the agent no Read, because dpctl.py packs the files itself. The next session gets the images | Sets nothing |
| /bak-off [folder] | Restores the original text from the .bakpack copies and deletes the images: with no folder, of this project and its memory index, and with ~/.claude, of your personal CLAUDE.md and every memory index | Sets nothing |
| /maxpack | Sonnet gets images | Yes |
| /max-off | Sonnet gets plain text | No |
| /stylepack | The writing rules are on. It also prints them, so the agent reads them again mid-session | Yes |
| /style-off | The reminder line stops now, and new subagents get no writing rules. From the next session, the start note keeps the map and the rules for finding and reading files, without the writing rules | No |
| /densetext | Bash output under 15 lines and 2,000 characters, JSON output and files under 100 lines stay text. Repeated blocks of output fold to one copy, and more IDs and hashes go beside the image as exact text. More text costs more tokens, so the savings drop | No |
| /densedoctor | It checks Python, Pillow, FreeType and NumPy, draws one test image and prints the last lines of .claude/densepack-vault/why-text.log, which names why each Read or output stayed text | Sets nothing |
| /helppack | It prints this table | Sets nothing |

The other settings are /setpack arguments and need no command of their
own. DensePack saves the last receipt table in
.claude/tmp/densepack-receipt-last.md. Reading that file costs the conversation
nothing.

The reader setting is the one setting that belongs to a single
conversation. Run dpctl.py reader inside the conversation that it is for.
/setpack keep both sets images and reports. dpctl keep images or keep
reports sets one and takes a folder after it."""


def help_text():
    """Return HELP_TABLE without the rows for commands that this copy does
    not ship.

    A help row that names a command that you cannot type is out of date. A
    command row stays only when its <name>.md file is in the commands folder
    next to this script. The argument section stays only when its own
    command file is there."""
    commands = Path(__file__).resolve().parents[1] / "commands"
    text = HELP_TABLE
    head, marker, tail = text.partition("\nThe other settings are /setpack arguments")
    if marker and not (commands / "setpack.md").is_file():
        text = head.rstrip() + "\n"
    # A behavior row belongs to one script. A copy of the plugin without
    # that script drops the row.
    scripts = Path(__file__).resolve().parent
    row_script = {"The delivery rule": "subagent_start.py",
                  "The spawn log": "subagent_start.py"}
    kept = []
    for line in text.splitlines():
        m = re.match(r"\| /([a-z-]+) \|", line)
        if m and not (commands / (m.group(1) + ".md")).is_file():
            continue
        row = re.match(r"\| ([A-Z][^|]*?) \|", line)
        if (row and row.group(1) in row_script
                and not (scripts / row_script[row.group(1)]).is_file()):
            continue
        kept.append(line)
    return "\n".join(kept)


TOTALS_SAID = {
    "on": "conversation totals row under each table, next to the batch totals row that always prints",
    "off": "conversation totals row at wrap-up only, batch totals row still prints with each table",
    "auto": "conversation totals row follows the mode, batch totals row still prints with each table",
}


def status_line():
    current = settings(caller_session())
    # The switch of this window, not of another window. The /dense-off of a
    # second session does not make this one report OFF while its hooks run.
    packing = "OFF" if disabled(caller_session()) else "on"
    quiet = ", quiet flag set" if (tmp_dir() / QUIET_FLAG).exists() else ""
    keep = current["keep"]
    if keep != "off":
        keep += " -> " + (current["keep_folder"] or "densepack-archive")
    session = caller_session()
    setting = current.get("reader", "auto")
    reader = resolved_reader(session)
    if setting in READER_SIZES:
        how = "set by hand"
    else:
        # The session that runs now, never a model name that a finished
        # session left on disk.
        found = lead_model_name(session)
        how = ("read from the lead model %s" % found if found
               else "main agent model not read yet, using the one size for all models")

    # One image size serves each model, and the status line names no tier.
    tier = ""
    return ("DensePack: packing %s, reader %s (%d px, %s)%s, "
            "receipts %s, totals %s (%s)%s, keep %s, stylecard %s, "
            "Sonnet images %s, densetext %s, writing rules %s"
            % (packing, reader, CODE_PX, how, tier,
               current["receipts"], current["totals"],
               TOTALS_SAID[current["totals"]], quiet, keep,
               current.get("stylecard", "off"), current.get("maxpack", "on"),
               current.get("densetext", "off"), current.get("style", "on")))


# The model that each reader profile names. A model id that contains the
# profile name maps to that profile.
READER_NAMES = {"fable": "Fable 5.1", "opus": "Opus 5.5", "sonnet": "Sonnet 5.5"}


def session_event():
    """The event that pack_instructions.targets() reads: the transcript of the
    calling session, which names the memory folder of this project."""
    sid = caller_session()
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    found = sorted(base.glob("projects/*/%s.jsonl" % sid)) if sid else []
    return {"transcript_path": str(found[0]) if found else None}


def doctor():
    """Checks what DensePack needs, draws one test image and prints the last
    lines of why-text.log. Prints one line per check. Returns 1 when a check
    fails, so a broken install shows its cause in one command."""
    import shutil
    from common import ensure_pillow, vault_dir
    failed = []

    def check(good, what):
        print("%s %s" % ("OK  " if good else "FAIL", what))
        if not good:
            failed.append(what)

    check(sys.version_info >= (3, 10), "Python %d.%d at %s" % (sys.version_info[:2] + (sys.executable,)))
    if os.name == "nt":
        check(bool(shutil.which("bash")), "Git Bash, which DensePack runs commands in on Windows")
    check(ensure_pillow(), "Pillow, freetype-py and NumPy load")
    try:
        import freetype_glyph  # noqa: F401
        check(True, "FreeType draws letters")
    except Exception as err:  # noqa: BLE001
        check(False, "FreeType draws letters: %r" % err)
    fonts = Path(__file__).resolve().parents[1] / "fonts" / "Inter-SemiBold.ttf"
    check(fonts.is_file(), "font file %s" % fonts)
    image = vault_dir() / "doctor-test-image.png"
    try:
        from bash_image import draw_small
        small = draw_small("DensePack doctor test\n" + "\n".join("line %d: x = %d" % (n, n) for n in range(1, 31)),
                           "sonnet", "doctor-test.txt")
        if small is not None:
            image.parent.mkdir(parents=True, exist_ok=True)
            image.write_bytes(small[0])
        check(small is not None, "test image drawn: %s" % image)
    except Exception as err:  # noqa: BLE001
        check(False, "test image drawn: %r" % err)
    print(status_line())
    log = vault_dir() / "why-text.log"
    if log.is_file():
        print("Last lines of %s:" % log)
        print("\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-10:]))
    else:
        print("No %s yet. Nothing stayed text because of an error or a price check." % log)
    print("DensePack works." if not failed else "Broken: %s" % "; ".join(failed))
    return 1 if failed else 0


def remove_everything():
    """Delete each DensePack file that /plugin uninstall does not delete.

    No hook runs on uninstall. Claude Code deletes only the data folder of
    the plugin, ~/.claude/plugins/data/<plugin>. This function removes the
    rest. That is the machine folders under the home folder, the Python
    install markers, the bench folders, old render jobs in the temp folder,
    the vault and densepack files of each project, and the trust entry of
    the marketplace folder. On a reinstall at the same path, Claude Code then
    asks for trust again. The function prints each path that it removes."""
    import glob
    import json
    import shutil
    import tempfile
    from common import bash_first_off, claude_dir, settings_label, through_link
    home = Path.home()
    removed = []
    # The config folder of this session, and ~/.claude when CLAUDE_CONFIG_DIR
    # moves it. DensePack 2.0.5 wrote its settings to ~/.claude/settings.json
    # even then. A ~/.claude setup that still has DensePack installed is a
    # second Claude Code setup, and the removal leaves it alone.
    setups = [(claude_dir(), settings_label())]
    if os.environ.get("CLAUDE_CONFIG_DIR") and os.path.abspath(str(claude_dir())) != os.path.abspath(str(home / ".claude")):
        listed = home / ".claude" / "plugins" / "installed_plugins.json"
        try:
            installed = listed.is_file() and any(
                str(k).startswith("densepack@") for k in json.loads(listed.read_text(encoding="utf-8")).get("plugins") or {})
        except (OSError, ValueError, AttributeError):
            installed = True
        if not installed:
            setups.append((home / ".claude", "~/.claude/settings.json"))
    # Claude Code keeps .claude.json in CLAUDE_CONFIG_DIR when it is set, and in the home folder otherwise.
    configs = [claude_dir() / ".claude.json" if os.environ.get("CLAUDE_CONFIG_DIR") else home / ".claude.json"]
    if len(setups) > 1:
        configs.append(home / ".claude.json")

    def drop(path):
        path = Path(path)
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            elif path.exists() or path.is_symlink():
                path.unlink()
            else:
                return
            removed.append(str(path))
        except OSError as exc:
            print("Could not remove %s: %s" % (path, exc))

    # The code restores the originals before it deletes the state folder and
    # the vaults, because the state file lists each converted CLAUDE.md and
    # MEMORY.md.
    try:
        import pack_instructions
        for name in pack_instructions.restore_all():
            removed.append("the pointer in %s, original restored from its .bakpack" % name)
    except Exception as exc:  # noqa: BLE001
        print("Could not restore the packed instruction files: %s" % exc)

    for path in (home / ".claude" / "densepack-state", home / ".claude" / "densepack-cards",
                 home / ".claude" / "densepack-tracker.json", home / ".densepack"):
        drop(path)
    # ensure_python.ps1 writes only python-install-tried, python-install-running
    # and git-install-tried in this folder. The right-click tool keeps its saved
    # packs in the same folder (Windows names are not case sensitive), so the
    # removal deletes only those three files.
    if os.environ.get("LOCALAPPDATA"):
        for marker in ("python-install-tried", "python-install-running", "git-install-tried"):
            drop(Path(os.environ["LOCALAPPDATA"]) / "densepack" / marker)
    for path in glob.glob(os.path.join(tempfile.gettempdir(), "densepack-trial-*.pkl")):
        drop(path)

    # Each folder that has a conversation in Claude Code. Each transcript line
    # names its working folder in "cwd".
    projects = set()
    transcripts = [t for folder, _ in setups for t in glob.glob(str(folder / "projects" / "*" / "*.jsonl"))]
    for transcript in transcripts:
        try:
            with open(transcript, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"cwd"' in line:
                        cwd = json.loads(line).get("cwd")
                        if cwd:
                            projects.add(cwd)
                            break
        except (OSError, ValueError):
            continue
    for project in sorted(projects):
        folder = Path(project) / ".claude"
        # A cloned project can commit .claude or .claude/tmp as a link, and a delete through it reaches the link target.
        paths = [folder / "densepack-vault"] + [Path(p) for pattern in ("densepack-*", ".densepack-*")
                                                for p in glob.glob(str(folder / "tmp" / pattern))]
        for path in paths:
            if not through_link(project, path.parent):
                drop(path)

    for config in configs:
        try:
            data = json.loads(config.read_text(encoding="utf-8"))
            trusted = [key for key in (data.get("projects") or {})
                       if key.replace("\\", "/").rstrip("/").endswith(
                           "plugins/marketplaces/densepack-marketplace")]
            if trusted:
                for key in trusted:
                    del data["projects"][key]
                part = config.with_name(config.name + ".densepack-part")
                part.write_text(json.dumps(data, indent=2), encoding="utf-8")
                os.replace(str(part), str(config))
                removed += ["the trust entry for " + key for key in trusted]
        except (OSError, ValueError):
            pass

    for folder, label in setups:
        for key in bash_first_off(enable=False, folder=folder):
            removed.append(key + " from " + label)

    print("DensePack removed %d items:" % len(removed))
    for item in removed:
        print("  " + item)
    print("To finish, run /plugin uninstall densepack, then "
          "/plugin marketplace remove densepack-marketplace. The uninstall "
          "deletes the plugin's data folder. In Cowork, remove DensePack "
          "on claude.ai in Customize, then Plugins.")
    return 0


def main(argv):
    # The words of this verb arrive as ONE quoted argument. A stray ; or &
    # that you typed after the command never reaches the shell. The code
    # splits the words here and keeps only these characters. The colon and
    # the backslash are in the set because "keep" takes a folder, and a
    # Windows folder path holds the two.
    if argv and argv[0] == "setpack":
        words = " ".join(argv[1:]).split()
        argv = [w for w in words
                if all(c.isalnum() or c in "-_./:\\" for c in w)]
    verb = argv[0] if argv else "status"

    if verb == "status":
        # No argument. The status line below prints.
        pass

    elif verb == "remove":
        return remove_everything()

    elif verb == "bakpack":
        # /mdpack, the old name of this command, is gone since 2.0. Its old
        # .densepack.bak backups still restore with /bak-off, through bak_path().
        # The folder arrives as one quoted argument and can hold spaces.
        folder = os.path.expanduser(" ".join(argv[1:]).strip().strip('"').strip("'"))
        import pack_instructions
        if not folder:
            # No folder: this project and its memory index, never the user
            # CLAUDE.md, which applies to every project.
            results = pack_instructions.convert_all(session_event(), "opus", only_pointers=False,
                                                    skip=("user-CLAUDE.md",))
        else:
            results = pack_instructions.convert_folder(folder)
        for name, result in results:
            if result != "absent":
                print("%s: %s" % (name, result))
        print("The next session loads the pointers and reads the images. "
              "The original text stays next to each file as <name>.bakpack. "
              "/bak-off puts the text back.")
        return 0

    elif verb == "bakoff":
        folder = os.path.expanduser(" ".join(argv[1:]).strip().strip('"').strip("'"))
        import pack_instructions
        from common import project_dir
        done = pack_instructions.restore_folder(folder or str(project_dir()))
        transcript = session_event()["transcript_path"]
        if not folder and transcript:
            memory = Path(transcript).parent / "memory" / "MEMORY.md"
            state = pack_instructions.load_state()
            if pack_instructions.restore(memory, state):
                done.append(str(memory))
            pack_instructions.save_state(state)
        for name in done:
            print("restored " + name)
        if not done:
            print("No packed instruction file in " + (folder or str(project_dir())))
        return 0

    elif verb == "on":
        # The two shapes. The file of this window, and a bare file from an
        # older version or a terminal run. A bare file stops each session,
        # and /densepack must not report the plugin on while that file
        # exists. The code does not touch the file of another window.
        off_flag_path(caller_session()).unlink(missing_ok=True)
        (tmp_dir() / OFF_FLAG).unlink(missing_ok=True)
        (tmp_dir() / QUIET_FLAG).unlink(missing_ok=True)
        prune_off_flags()
        write_settings(dict(SETTINGS_DEFAULTS))

    elif verb in ("maxpack", "maxoff"):
        write_settings({"maxpack": "on" if verb == "maxpack" else "off"})

    elif verb in ("stylepack", "styleoff"):
        write_settings({"style": "on" if verb == "stylepack" else "off"})
        if verb == "stylepack":
            # The command output lands in the conversation, so the agent reads the rules again now.
            from bootstrap import rules_text
            print(rules_text() or "DensePack has no rules file, rules/STYLE-RULES.md is missing.")
            print()

    elif verb == "off":
        session = caller_session()
        off_flag_path(session).write_text(
            "set by /dense-off%s\n"
            % (" in session " + session if session else ", no session"),
            encoding="utf-8")
        prune_off_flags(keep=session)

    elif verb == "receipts":
        mode = argv[1] if len(argv) > 1 else ""
        mode = RECEIPTS_ALIASES.get(mode, mode)
        if mode not in SETTINGS_ALLOWED["receipts"]:
            print("receipts takes one of: default, verbose, light, quiet. "
                  "The old words still work, with full as verbose, line as "
                  "default and off as quiet")
            return 1
        (tmp_dir() / QUIET_FLAG).unlink(missing_ok=True)
        write_settings({"receipts": mode})

    elif verb == "totals":
        mode = argv[1] if len(argv) > 1 else ""
        if mode not in SETTINGS_ALLOWED["totals"]:
            print("totals takes one of: on, off, auto")
            return 1
        write_settings({"totals": mode})

    elif verb == "reader":
        mode = argv[1] if len(argv) > 1 else ""
        if mode not in SETTINGS_ALLOWED["reader"]:
            print("reader takes one of: auto, fable, opus, sonnet")
            return 1
        session = caller_session()
        write_settings({"reader": mode})
        if mode == "auto":
            print("DensePack reads the model of the main agent from the newest "
                  "model line of this session's transcript, so /model changes "
                  "count. DensePack packs the text of every image at one size, "
                  "%d px, for all models. The current reader is %s."
                  % (CODE_PX, resolved_reader(session)))
        else:
            print("DensePack reader set to %s, %s. DensePack packs the text of "
                  "every image at one size, %d px, for all models. The setting "
                  "changes only the model name in the report, not the images. "
                  "With auto, DensePack reads the model of the main agent again."
                  % (mode, READER_NAMES[mode], CODE_PX))

    elif verb == "stylecard":
        mode = argv[1] if len(argv) > 1 else ""
        if mode not in SETTINGS_ALLOWED["stylecard"]:
            print("stylecard needs on or off")
            return 1
        write_settings({"stylecard": mode})

    elif verb == "agents":
        # pointer.py needs Pillow and exits when Pillow is missing. The import
        # stays here, so that every other command works without Pillow.
        from pointer import delegation_table
        session = read_leads()[-1] if read_leads() else ""
        print("\n".join(delegation_table(session)))
        return 0

    elif verb == "help":
        print(help_text())
        return 0

    elif verb == "vault":
        if len(argv) < 2:
            rows = vault_folders()
            work = sum(size for _t, _p, size in vault_work_files())
            if not rows and not work:
                print("The vault is empty. It fills as agents finish.")
                return 0
            print("The vault, oldest first. Each packed image and its source "
                  "text, one folder per conversation. The cap is %d MB. When a pack "
                  "takes the vault over the cap, DensePack deletes the oldest "
                  "working files. When the folders alone are over the cap, it "
                  "deletes the oldest folders. The total is what the cap counts."
                  % (vault_cap_bytes() // 1024 // 1024))
            print("%-40s %10s" % ("conversation", "size"))
            for _t, folder, size in rows:
                print("%-40s %9.1f MB" % (folder.name, size / 1024 / 1024))
            print("%-40s %9.1f MB" % ("working files", work / 1024 / 1024))
            print("%-40s %9.1f MB" % ("TOTAL",
                                      (sum(r[2] for r in rows) + work) / 1024 / 1024))
            return 0
        try:
            megabytes = int(argv[1])
        except ValueError:
            print("vault takes a number of megabytes. With no argument, it lists the vault.")
            return 1
        write_settings({"vault_mb": megabytes})
        # The trim of a hook deletes a limited number of working files. This
        # is your own command, so it deletes all of them. It waits for the
        # trim of a hook that runs now.
        removed, work_gone = vault_trim_all(limit=None, wait=30)
        if removed is None:
            print("Vault cap set to %d MB. No trim ran now, because another "
                  "DensePack process trims the vault or the lock file "
                  ".claude/tmp/densepack-vault-trim.lock is not available."
                  % megabytes)
            return 0
        said = ""
        if work_gone:
            said += (" Deleted %d working file(s) from images/, drops/ and "
                     "the top of the vault." % work_gone)
        # Names with a slash are single files of the newest folder, from the
        # second pass of the trim. The folder itself stays.
        folders = [name for name in removed if "/" not in name]
        files = [name for name in removed if "/" in name]
        if folders:
            said += (" Deleted %d conversation folder(s): %s."
                     % (len(folders), ", ".join(folders)))
        if files:
            said += (" Deleted %d file(s) of the newest conversation: %s."
                     % (len(files), ", ".join(files)))
        print("Vault cap set to %d MB.%s" % (megabytes, said or " Nothing deleted."))

    elif verb == "keep":
        mode = argv[1] if len(argv) > 1 else ""
        # A conversation id in place of a mode word means "save that one".
        if mode and mode not in SETTINGS_ALLOWED["keep"]:
            dest = keep_promote(mode)
            if dest is None:
                print("No conversation named %s in the vault. Run "
                      "dpctl.py vault to list what is there." % mode)
                return 1
            print("Copied conversation %s out of the vault into %s. Nothing "
                  "deletes that folder." % (mode, dest))
            return 0
        if mode not in SETTINGS_ALLOWED["keep"]:
            print("keep takes one of: images, reports, both, off, a folder "
                  "or a conversation id from dpctl.py vault")
            return 1
        changes = {"keep": mode}
        if len(argv) > 2:
            # A folder with spaces arrives as several arguments when the
            # caller forgot quotes. The code joins them again. That is always
            # correct, because nothing else follows the folder.
            changes["keep_folder"] = " ".join(argv[2:])
        write_settings(changes)

    elif verb == "densetext":
        write_settings({"densetext": "on"})

    elif verb == "densedoctor":
        return doctor()

    else:
        print("unknown verb %r. Verbs: status, on, off, remove, bakpack, bakoff, maxpack, "
              "maxoff, stylepack, styleoff, densetext, densedoctor, receipts, totals, keep, reader, stylecard, "
              "agents, vault, help" % verb)
        return 1

    print(status_line())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
