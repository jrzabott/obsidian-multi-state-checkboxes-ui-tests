"""
Clicks checkboxes in Obsidian's Reading view, like a person would, and checks
what really changed in the files on disk.

What this is for
----------------
The Multi-State Checkboxes plugin changes a checkbox when you click it. In
Reading view it has to work out which line of the file the clicked checkbox
belongs to. Version 1.0.2 gets that wrong in several cases: sometimes nothing
changes, and sometimes a different line (or even a different file) changes.

This script shows the problem and shows the fix. You run it twice:
  - once with the old plugin build (we call that run "before"),
  - once with the fixed build (we call that run "after").
Both runs use the same test notes and the same expectations, so the only thing
that changes between them is the plugin code.

What you need
-------------
- Obsidian desktop, open, with its command line turned on
  (Settings > General > Command line interface). The script talks to Obsidian
  through the `obsidian` command.
- A throwaway vault for testing. Never use your real vault: the script
  overwrites the test notes on every case, and it resets the plugin's
  settings in that vault to the defaults.
- Python 3.8 or newer. No extra packages.
- A folder with the plugin build you want to test (main.js and manifest.json).

How to run it
-------------
    python run_ui_tests.py --vault-name msc-testvault --vault-path PATH --build PATH --run before
    python run_ui_tests.py --vault-name msc-testvault --vault-path PATH --build PATH --run after

What one test case does, step by step
-------------------------------------
1. Write every test note to disk again, byte by byte, so each case starts clean.
   The line endings (LF, CRLF or a lone CR) are part of the test, so we write
   bytes, not text.
2. Open the note in Reading view.
3. Find the checkbox we want by the text next to it, and scroll it into view.
4. Click it with a real mouse event. We use Electron's sendInputEvent, which
   goes through Chromium's normal input pipeline, so the page receives the same
   trusted events as a hand click. We send a mouse down and a mouse up;
   Chromium then fires the click event by itself, just like with a real mouse.
5. Read the files back from disk and compare with what should have happened.

What "correct" means
--------------------
Only the clicked task changes, only its status character changes, and only in
the file where that task really lives. With the plugin's default settings one
click turns "[ ]" into "[/]", so "/" is the only status we accept. Every other
byte, in every test note, stays exactly the same.
"""

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

PLUGIN_ID = "multi-state-checkboxes"


# ---------------------------------------------------------------------------
# The plugin settings we test with.
#
# The plugin keeps its settings in a file called data.json, in its folder
# inside the vault. A test vault may have old settings in there, for example
# a different cycle of statuses. Then one click would not give the result we
# expect. So before every run we write the default settings ourselves.
#
# These are the same defaults that both builds ship with (you can find them
# in each main.js), so the "before" run and the "after" run test the same
# thing.
# ---------------------------------------------------------------------------
DEFAULT_SETTINGS = {
    "statuses": [
        {"char": " ", "name": "Not Started"},
        {"char": "/", "name": "In Progress"},
        {"char": "x", "name": "Complete"},
        {"char": "-", "name": "Cancelled"},
    ],
    "cycle": [" ", "/", "x"],
}

# With those default settings, one left click moves a task one step along the
# cycle " " -> "/" -> "x". All our test tasks start as " ", so after one click
# the plugin must have written "/".
#
# Why we are this strict: if the plugin does not handle a click, Obsidian's
# own Reading view code handles it instead, and Obsidian writes "x". So if we
# see "x" (or anything else that is not "/"), the plugin did not do the work,
# and the case must fail even if the right line changed.
EXPECTED_STATUS = "/"


# ---------------------------------------------------------------------------
# The test notes.
#
# Each note is written exactly as shown, byte by byte. Look at the line endings:
#   "\n"   is a normal line ending (LF), used by Linux and macOS.
#   "\r\n" is the Windows line ending (CRLF).
#   "\r"   alone is the old Mac line ending (CR).
# ---------------------------------------------------------------------------
NOTES = {
    # A normal file. This case should pass on every version. If it fails, the
    # test setup is broken, not the plugin.
    "lf.md": "# LF control\n- [ ] alpha\n- [ ] bravo\n",

    # Windows line endings. In 1.0.2 every line keeps a "\r" at its end, the
    # plugin's pattern doesn't match it, and the click does nothing.
    "crlf.md": "# CRLF\r\n- [ ] alpha\r\n- [ ] bravo\r\n",

    # Old Mac line endings. There is no "\n" at all, so in 1.0.2 the whole
    # file looks like one long line, and that line doesn't look like a task.
    "cr.md": "# Lone CR\r- [ ] alpha\r- [ ] bravo\r",

    # A file that mixes all three. Each line must keep its own ending.
    "mixed.md": "# Mixed\n- [ ] alpha\r\n- [ ] bravo\r- [ ] charlie\n",

    # A callout with a task inside, then a task after it. 1.0.2 counts the
    # checkboxes on screen and in the file, and the callout task isn't counted
    # in the file, so the two counts don't line up.
    "callout.md": "# Callout\n\n> [!note] Box\n> - [ ] inside\n\n- [ ] after\n",

    # Same idea with a plain blockquote.
    "blockquote.md": "# Quote\n\n> - [ ] quoted\n\n- [ ] after\n",

    # "- [ ] fake" sits inside a code block. Obsidian shows it as plain code, not
    # as a checkbox, but 1.0.2 still counts it in the file.
    "code.md": "# Code\n\n```\n- [ ] fake\n```\n\n- [ ] real\n",

    # "- [ ] hidden" sits inside the frontmatter (the properties block at the
    # top). Obsidian doesn't show it as a checkbox, but 1.0.2 counts it.
    "frontmatter.md": "---\nnote: |\n  - [ ] hidden\n---\n# FM\n- [ ] real\n",

    # A note that embeds another note. The embedded task lives in
    # embedded.md, so clicking it must change embedded.md, never the host.
    "embed-host.md": "# Host\n\n- [ ] host\n\n![[embedded]]\n",
    "embedded.md": "- [ ] inner\n",
}


# ---------------------------------------------------------------------------
# The test cases.
#
# Each row: (case name, note to open, text of the task to click,
#            file that should change).
# The comment at the end of each row says what the case proves.
# ---------------------------------------------------------------------------
CASES = [
    ("LF control", "lf.md", "bravo", "lf.md"),                      # a normal file, should always work
    ("CRLF", "crlf.md", "bravo", "crlf.md"),                        # Windows line endings
    ("Lone CR", "cr.md", "bravo", "cr.md"),                         # old Mac line endings
    ("Mixed endings", "mixed.md", "bravo", "mixed.md"),             # each line keeps its own ending
    ("Callout", "callout.md", "after", "callout.md"),               # a task after a callout task
    ("Callout inside", "callout.md", "inside", "callout.md"),       # a task inside a callout
    ("Blockquote", "blockquote.md", "after", "blockquote.md"),      # a task after a quoted task
    ("Code block", "code.md", "real", "code.md"),                   # a '- [ ]' inside code must not count
    ("Frontmatter", "frontmatter.md", "real", "frontmatter.md"),    # a '- [ ]' inside frontmatter must not count
    ("Embed", "embed-host.md", "inner", "embedded.md"),             # a task inside an embedded note
]


# ---------------------------------------------------------------------------
# Talking to Obsidian.
#
# Every step is one `obsidian eval` call: it runs a bit of JavaScript inside
# the running app and prints the result after "=> ".
#
# Two things we learned the hard way:
#   - The command line gives up on an eval that runs longer than about a
#     second and prints nothing. So each eval is short, and all the waiting
#     happens here in Python with time.sleep.
#   - A plain "return" at the top level is an error unless the code also uses
#     "await" somewhere. So every snippet below uses await. When a snippet has
#     nothing real to wait for, it uses "await 1", which does nothing except
#     make the "return" legal.
# ---------------------------------------------------------------------------
def obsidian(vault_name, *args):
    """Run one `obsidian` command against our test vault and return its output."""
    result = subprocess.run(
        ["obsidian", f"vault={vault_name}", *args],
        capture_output=True, text=True, encoding="utf-8",
    )
    # We keep both normal output and error output, so an error message ends up
    # in the text we check, instead of disappearing.
    return (result.stdout + result.stderr).strip()


def js(vault_name, code):
    """Run JavaScript inside Obsidian and return just the result text."""
    output = obsidian(vault_name, "eval", "code=" + code)
    # The CLI puts "=> " in front of the answer. We take off only that first
    # "=> ", and keep everything after it as it is. We must not remove every
    # "=> " in the text, because the answer can be JavaScript source code, and
    # source code can contain "=> " too (for example "x => x + 1").
    _before, found, answer = output.partition("=> ")
    if found:
        return answer.strip()
    return output.strip()


# Turns the plugin off and on again from inside the app, so Obsidian reads
# main.js (and data.json) from disk again. (In our tests the CLI's
# plugin:disable and plugin:enable didn't reload the code, so we do it this
# way.)
RELOAD_PLUGIN = f"""
  // If community plugins are switched off in this vault (restricted mode),
  // switch them on, or our plugin can't run at all.
  if (!app.plugins.isEnabled()) app.plugins.setEnable(true);
  // Make Obsidian read every plugin's manifest.json from disk again.
  await app.plugins.loadManifests();
  // Turn our plugin off, then on again. Turning it on loads main.js fresh.
  await app.plugins.disablePlugin('{PLUGIN_ID}');
  await app.plugins.enablePluginAndSave('{PLUGIN_ID}');
  return 'reloaded';
"""

# Returns the folder on disk of the vault Obsidian has open. We use it for the
# safety check in main(): the folder we write to must be this same folder.
VAULT_FOLDER = """
  await 1;
  return app.vault.adapter.getBasePath();
"""

# Returns the source code of the reading-view click handler that is running
# right now, so we can prove which build is loaded.
LOADED_HANDLER = f"""
  await 1;
  const plugin = app.plugins.plugins['{PLUGIN_ID}'];
  return plugin ? plugin.applyAtCheckboxInReadingMode.toString() : 'NOT LOADED';
"""

# Opens a note in Reading view, in the tab that is open now.
# getLeaf(false) means "give me the tab that is open now, don't make a new
# one". ("Leaf" is Obsidian's word for a tab or pane.) Note: if that tab is
# pinned, Obsidian opens a new tab instead, so don't pin tabs in the test vault.
# 'preview' is Obsidian's internal name for Reading view.
OPEN_NOTE = """
  const leaf = app.workspace.getLeaf(false);
  leaf.setViewState({type:'markdown', state:{file:'%s', mode:'preview'}, active:true});
  await 1; return 'opened';
"""

# Finds the checkbox whose task text ends with the given label, scrolls it
# into view, and returns the middle of the checkbox as "x,y" (in window
# pixels), for example "412,305". If it isn't on screen yet, it returns
# "NOTFOUND" followed by the task texts it did see, separated by "|".
FIND_CHECKBOX = """
  // The same tab that OPEN_NOTE used (see the note about getLeaf above).
  const leaf = app.workspace.getLeaf(false);
  // The part of the tab that shows the note in Reading view.
  const page = leaf.view.containerEl.querySelector('.markdown-reading-view');
  // Every task (a list item with a checkbox) shown on the page.
  const tasks = [...page.querySelectorAll('li.task-list-item')];
  // The one task whose text ends with our label.
  const task = tasks.find(li => li.textContent.trim().endsWith('%s'));
  if (!task) { await 1; return 'NOTFOUND ' + tasks.map(li => li.textContent.trim()).join('|'); }
  // The checkbox inside that task.
  const box = task.querySelector('input.task-list-item-checkbox');
  // Scroll so the checkbox is in the middle of the screen.
  box.scrollIntoView({block:'center'});
  // Where the checkbox is now, measured from the top left of the window.
  const r = box.getBoundingClientRect();
  await 1; return Math.round(r.left + r.width/2) + ',' + Math.round(r.top + r.height/2);
"""

# Clicks at x,y with a real mouse event. Electron's sendInputEvent goes through
# Chromium's normal input handling, so the page gets trusted events, the same
# as a hand click. (Obsidian's `dev:cdp` command would also work in theory,
# but it failed silently on our machine.)
#
# We send only a mouse down and a mouse up, at the same spot. We don't send a
# "click": Chromium makes the click event by itself from that pair, exactly
# like it does for a real mouse.
#
# The template needs x and y twice: once for the mouse down and once for the
# mouse up.
#
# The positions are in window pixels at 100% zoom. If Obsidian's zoom is not
# 100%, the click lands next to the checkbox, so keep the zoom at 100%.
CLICK = """
  const electron = window.require('electron');
  const remote = electron.remote || window.require('@electron/remote');
  const page = remote.getCurrentWebContents();
  page.sendInputEvent({type:'mouseDown', x:%d, y:%d, button:'left', clickCount:1});
  page.sendInputEvent({type:'mouseUp', x:%d, y:%d, button:'left', clickCount:1});
  await 1; return 'clicked';
"""


# ---------------------------------------------------------------------------
# Files on disk.
# ---------------------------------------------------------------------------
def write_all_notes(vault):
    """Write every test note again, byte by byte, so each case starts clean."""
    for name, text in NOTES.items():
        (vault / name).write_bytes(text.encode("utf-8"))


def files_that_changed(vault):
    """Return the names of the test notes whose bytes differ from the original."""
    return {name for name, text in NOTES.items()
            if (vault / name).read_bytes() != text.encode("utf-8")}


def task_lines(text):
    """
    Return the text of every task in a note, for example ["alpha", "bravo"].

    A task is a line with "[" + one character + "] " in it, like "- [ ] alpha"
    or "> - [ ] inside". We split on all three kinds of line ending.
    """
    labels = []
    for line in re.split(r"\r\n|\r|\n", text):
        match = re.search(r"\[.\] (.*)$", line)
        if match:
            labels.append(match.group(1))
    return labels


def check_cases_are_unambiguous():
    """
    Stop if a case's label could point at more than one task.

    The script finds the checkbox on screen by "the task text ends with the
    label", and finds the status byte in the file by searching for
    "- [ ] label". Both only work if exactly one task matches. Today every
    label is unique, but someone adding a case could add, say, "bravo" next to
    "big bravo", and then the click and the check would look at different
    tasks. This check makes that mistake loud instead of silent.
    """
    for case, note, label, target in CASES:
        # Every task the click could hit (in the note we open, and in the
        # file that should change, which is different for the embed case).
        texts = task_lines(NOTES[note])
        if target != note:
            texts += task_lines(NOTES[target])
        matching = [t for t in texts if t.endswith(label)]
        if matching != [label]:
            sys.exit(f"Case '{case}': label '{label}' matches {matching}, it must match exactly one task.")


def describe_change(before, after):
    """
    Say in plain words what changed between two versions of one file.

    For each task whose status character changed, we say which task and what
    it became, for example "'after' -> [/]". If something else changed (not a
    status character), we say on which line. If the file got longer or
    shorter, we say that.

    We do this because a raw dump of the file is hard to read and too long for
    the results table. The plain words show which task the click really hit.
    """
    if len(after) != len(before):
        return "file length changed"

    parts = []
    # Look at every byte position where the old and new file differ.
    for i in range(len(after)):
        if after[i] == before[i]:
            continue
        # Find the start and end of the line that holds byte i. A line ends at
        # "\n" or "\r", whichever comes first.
        start = max(after.rfind(b"\n", 0, i), after.rfind(b"\r", 0, i)) + 1
        ends = [p for p in (after.find(b"\n", i), after.find(b"\r", i)) if p != -1]
        end = min(ends) if ends else len(after)
        line = after[start:end].decode("utf-8", errors="replace")
        # Is byte i a status character, sitting between "[" and "]"?
        is_status = after[i - 1:i] == b"[" and after[i + 1:i + 2] == b"]"
        if is_status:
            label = line.split("] ", 1)[1] if "] " in line else line.strip()
            parts.append(f"'{label}' -> [{after[i:i + 1].decode()}]")
        else:
            # Count line endings before byte i to get the line number. A
            # "\r\n" pair counts as one ending.
            line_number = len(re.findall(rb"\r\n|\r|\n", after[:start])) + 1
            parts.append(f"line {line_number} changed")
    return ", ".join(parts)


def judge(vault, target, label):
    """
    Decide if one case passed.

    It passes only if:
      - exactly one file changed, and it's the file where the task lives,
      - that file has the same length as before,
      - the only byte that changed is the status character of the clicked task
        (the character between "[" and "]"),
      - and that character is now EXPECTED_STATUS ("/"), the next step in the
        plugin's default cycle. Anything else means the plugin didn't handle
        the click (see the note at EXPECTED_STATUS).
    Returns (passed, plain words saying what happened).
    """
    changed = files_that_changed(vault)
    if not changed:
        return False, "nothing changed"
    if changed != {target}:
        # The wrong file (or more than one file) changed. Say which, and what
        # changed in each of them.
        details = []
        for name in sorted(changed):
            old = NOTES[name].encode("utf-8")
            new = (vault / name).read_bytes()
            details.append(f"{name}: {describe_change(old, new)}")
        return False, "changed " + "; ".join(details)

    before = NOTES[target].encode("utf-8")
    after = (vault / target).read_bytes()
    # Where the status character of the clicked task is: the byte right
    # after "- [" on the line that ends with our label.
    status_at = before.index(f"- [ ] {label}".encode()) + 3

    same_length = len(after) == len(before)
    rest_untouched = (after[:status_at] == before[:status_at]
                      and after[status_at + 1:] == before[status_at + 1:])
    new_status = after[status_at:status_at + 1]
    status_ok = new_status == EXPECTED_STATUS.encode()

    if same_length and rest_untouched and status_ok:
        return True, f"'{label}' -> [{EXPECTED_STATUS}], other bytes unchanged"
    if same_length and rest_untouched:
        # The right byte changed, but to the wrong character.
        shown = new_status.decode("utf-8", errors="replace")
        return False, f"'{label}' -> [{shown}], expected [{EXPECTED_STATUS}] (not the plugin?)"
    # Other bytes changed. Say which task (or line) changed instead.
    return False, describe_change(before, after) + f" instead of '{label}'"


# ---------------------------------------------------------------------------
# One case, and the whole run.
# ---------------------------------------------------------------------------
def run_case(vault_name, vault, note, label, target):
    """Reset the notes, open one, click one checkbox, and judge the result."""
    write_all_notes(vault)
    time.sleep(0.8)                      # let Obsidian notice the new files

    js(vault_name, OPEN_NOTE % note)
    position = ""
    # Reading view draws the note a moment after it opens, so we try up to 6
    # times, about one second apart (about 6 seconds in total).
    for _ in range(6):
        time.sleep(1.0)
        js(vault_name, FIND_CHECKBOX % label)        # this call scrolls it into view
        time.sleep(0.3)                              # let the scrolling finish
        position = js(vault_name, FIND_CHECKBOX % label)  # this one reads its place
        # A good answer looks like "412,305". A bad one starts with NOTFOUND.
        if "," in position and not position.startswith("NOTFOUND"):
            break
    else:
        # The loop ran 6 times without "break": we never found the checkbox.
        return False, "could not find the checkbox: " + position[:40]

    x, y = map(int, position.split(","))
    js(vault_name, CLICK % (x, y, x, y))             # x and y twice: mouse down, mouse up
    time.sleep(1.5)                      # the plugin writes the file asynchronously
    return judge(vault, target, label)


def same_folder(a, b):
    """True if two paths point at the same folder (ignoring case on Windows)."""
    return os.path.normcase(str(pathlib.Path(a).resolve())) == os.path.normcase(str(pathlib.Path(b).resolve()))


def main():
    """
    Run every test case once against one plugin build.

    The steps:
      0. Safety checks, before we touch anything on disk.
      1. Copy the build and default settings into the test vault, and reload
         the plugin.
      2. Prove that the code running in Obsidian is the build we copied.
      3. Run every case and print a table of expected vs actual.
      4. Put the test notes back the way they were.
    The program ends with exit code 0 if every case passed, and 1 if not.
    (So the "before" run is expected to end with 1.)
    """
    parser = argparse.ArgumentParser(
        description="Click checkboxes in Obsidian's Reading view and check what changed on disk.",
        epilog="Example: python run_ui_tests.py --vault-name msc-testvault "
               "--vault-path PATH/TO/msc-testvault --build builds/pr-fix --run after",
    )
    parser.add_argument("--vault-name", required=True, help="the test vault's name as Obsidian knows it (the name in the vault switcher)")
    parser.add_argument("--vault-path", required=True, type=pathlib.Path, help="folder of that test vault")
    parser.add_argument("--build", required=True, type=pathlib.Path, help="folder with main.js and manifest.json to test")
    parser.add_argument("--run", required=True, help="a name for this run, e.g. before or after")
    args = parser.parse_args()

    # 0. Safety checks. Nothing is written to disk until all of them pass.

    # Our own test cases must be clear about which task they click.
    check_cases_are_unambiguous()

    # Stop early, with a plain message, if the `obsidian` command can't be found.
    if shutil.which("obsidian") is None:
        sys.exit("Can't find the 'obsidian' command. Turn it on in Obsidian "
                 "(Settings > General > Command line interface), then open a new terminal.")

    # The vault must look like a test vault: its name must contain "test", and
    # the folder you gave must have that same name. (Obsidian names a vault
    # after its folder.) We check the folder because the folder is where we
    # write. The name alone is only a label.
    if "test" not in args.vault_name.lower():
        sys.exit("Refusing to run: the vault name must contain 'test'. Use a throwaway vault.")
    if args.vault_path.resolve().name != args.vault_name:
        sys.exit("Refusing to run: the --vault-path folder must have the same name as --vault-name.")

    # Ask Obsidian where the vault it has open really lives on disk, and
    # compare that with the folder you gave. The clicks happen in the vault
    # Obsidian has open, and the writes go to --vault-path, so they must be
    # the same folder. If they differ (a typo, a copy-paste slip), we stop
    # here, before we copy or write anything, so your real notes are never
    # touched. This also catches "Obsidian is not running" or "the command
    # line is off", because then the answer is an error, not a folder.
    real_folder = js(args.vault_name, VAULT_FOLDER)
    if not real_folder or not same_folder(real_folder, args.vault_path):
        sys.exit(f"Refusing to run: Obsidian's vault '{args.vault_name}' is not the folder --vault-path. "
                 f"Obsidian answered: {real_folder[:200]!r}")

    # 1. Copy the build into the vault's plugin folder and load it.
    plugin_dir = args.vault_path / ".obsidian" / "plugins" / PLUGIN_ID
    plugin_dir.mkdir(parents=True, exist_ok=True)
    # styles.css is optional: a plugin only ships one if it has its own styles.
    # Our builds don't have one, but we copy it if it is there.
    for name in ("main.js", "manifest.json", "styles.css"):
        if (args.build / name).exists():
            shutil.copyfile(args.build / name, plugin_dir / name)
    # Write the default settings (see DEFAULT_SETTINGS at the top).
    (plugin_dir / "data.json").write_text(json.dumps(DEFAULT_SETTINGS, indent=2), encoding="utf-8")
    js(args.vault_name, RELOAD_PLUGIN)
    time.sleep(2)                        # give the plugin time to finish loading

    # 2. Prove which code is running: the click handler loaded in the app must
    #    be the one from the build we just copied.
    loaded = js(args.vault_name, LOADED_HANDLER)
    build_code = (args.build / "main.js").read_text(encoding="utf-8")
    # Careful: an empty answer would pass the "in" check below, because an
    # empty string is "in" every string. The command line prints nothing when
    # an eval gives up, so that can really happen. So first we demand that the
    # answer starts like the real method and is long enough to mean something.
    # The real handler source is far longer than 100 characters.
    looks_real = loaded.startswith("applyAtCheckboxInReadingMode(") and len(loaded) >= 100
    if not looks_real or loaded not in build_code:
        sys.exit("Could not prove that the plugin code running in Obsidian is the build we copied. Stopping.")

    # 3. Run every case and print expected vs actual.
    print(f"\n=== {args.run.upper()}: build {args.build.name} ===")
    print(f"{'Case':<16} {'Expected':<42} {'Actual':<50} Result")
    passed = 0
    for case, note, label, target in CASES:
        ok, actual = run_case(args.vault_name, args.vault_path, note, label, target)
        if ok:
            passed += 1
        expected = f"'{label}' -> [{EXPECTED_STATUS}] in {target} only"
        # The Actual column is 50 characters wide, but we never cut the text:
        # a longer answer just pushes the Result to the right.
        print(f"{case:<16} {expected:<42} {actual:<50} {'PASS' if ok else 'FAIL'}")

    # 4. Leave the notes clean for the next run.
    write_all_notes(args.vault_path)
    print(f"--- {passed}/{len(CASES)} passed")
    sys.exit(0 if passed == len(CASES) else 1)


if __name__ == "__main__":
    main()
