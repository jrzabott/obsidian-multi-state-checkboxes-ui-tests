"""
Clicks checkboxes in Obsidian's Reading view and Live Preview, like a person
would, and checks what really changed in the files on disk.

What this is for
----------------
The Multi-State Checkboxes plugin changes a checkbox when you click it. In
Reading view it has to work out which line of the file the clicked checkbox
belongs to. Version 1.0.2 gets that wrong in several cases: sometimes nothing
changes, and sometimes a different line (or even a different file) changes.

The plugin also handles clicks in Live Preview (the editing view that hides
the markdown and shows checkboxes). A few cases click there too, so we see
that the fix for Reading view did not break Live Preview.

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
2. Open the note in Reading view, or in Live Preview for the Live Preview
   cases.
3. Find the checkbox we want by the text next to it, and scroll it into view.
   In Live Preview we first put the text cursor on the first line (the
   title), because Live Preview shows the raw markdown of the line the cursor
   is on, and then that line has no checkbox to click.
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

Two cases are different on purpose: a heading embed, and an inline embed in
Live Preview. The plugin can't map those clicks safely, so it leaves them to
Obsidian's own toggle, which writes "[x]". There we accept only "[x]", on the
clicked task, in the file where it lives, with every other byte the same.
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

# Some clicks the plugin can't map safely, so it leaves them to Obsidian on
# purpose. Obsidian's own toggle only knows done and not done, so one click
# turns "[ ]" into "[x]". That is never worse than no plugin at all: the right
# task in the right file, only with two states instead of the plugin's cycle.
# The cases that expect this say so in their row (see CASES).
OBSIDIAN_TOGGLE = "x"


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

    # A task line that embeds a note whose first line holds two tasks. Obsidian
    # draws "- [ ] - [ ] first-of-two" as a task that holds a list with a second
    # task, and gives both the same line number (0). The host task has line
    # number 0 too, because it is the first line of its own note: that is why
    # this host has no title line. A plugin that counts the tasks of a line
    # around the clicked checkbox must stop at the edge of the embed, or it
    # counts the host task as well and changes the second task. Clicking the
    # first one must change the first one, in embed-in-task-source.md.
    "embed-in-task-host.md": "- [ ] holder ![[embed-in-task-source]]\n",
    "embed-in-task-source.md": "- [ ] - [ ] first-of-two\n",

    # Three cases raised in the second review of the PR. Each one hides a
    # "- [ ]" line that Obsidian shows as code, not as a checkbox. A plugin that
    # counts checkboxes would change the hidden line instead of the one you click.
    # A code fence that sits inside a list item:
    "fence-in-list.md": "# Fence in list\n\n- ```\n  > - [ ] fake\n  ```\n- [ ] real\n",
    # Backticks inside HTML comments look like fences, but they are not:
    "html-comment.md": "# Comment\n\n<!--\n```\n-->\n- [ ] apple\n<!--\n```\n-->\n- [ ] banana\n",
    # Four spaces at the start make a line indented code:
    "indented-code.md": "# Indented\n\n    > - [ ] fake\n\n- [ ] real\n",

    # A code fence made of tildes instead of backticks.
    "tilde.md": "# Tilde\n\n~~~\n- [ ] fake\n~~~\n\n- [ ] real\n",

    # A task inside another task. Clicking the inner one must not change the outer one.
    "nested.md": "# Nested\n- [ ] parent\n    - [ ] child\n",

    # A numbered list of tasks.
    "ordered.md": "# Ordered\n1. [ ] first\n2. [ ] second\n",

    # A long note. Reading view only draws what is near the screen, so the task
    # at the bottom is drawn late. The click must still find its own line.
    "long.md": "# Long\n\n" + "".join(f"Paragraph {i} of filler text.\n\n" for i in range(1, 201)) + "- [ ] bottom\n",

    # A task that is already done sits above the one we click. It must stay as it is.
    "ticked.md": "# Ticked\n- [x] finished\n- [ ] pending\n",

    # A note that embeds only one heading of another note. The plugin can't map
    # the click safely (the embed shows only part of the note), so it leaves it
    # to Obsidian's own toggle: "late" must become "[x]" in heading-source.md
    # (1.0.2 changes the host note instead).
    "heading-host.md": "# Heading host\n\n- [ ] top\n\n![[heading-source#Part B]]\n",
    "heading-source.md": "# Source\n\n## Part A\n- [ ] early\n\n## Part B\n- [ ] late\n",

    # A note that starts with a byte order mark (BOM). Some Windows editors put
    # these three invisible bytes (EF BB BF) at the very start of a file. A
    # click must change the task and keep the BOM: the BOM is part of the file.
    "bom.md": "\ufeff# BOM\n- [ ] alpha\n- [ ] bravo\n",

    # For Live Preview only. The task line "holder" also holds an inline embed
    # of another note, and that note has a task of its own. The embedded task
    # lives in inline-source.md, and in Live Preview the plugin leaves every
    # checkbox inside an embed to Obsidian's own toggle. So clicking
    # "embedded-task" must make it "[x]" in inline-source.md, and leave the host
    # line that holds the embed alone.
    "inline-host.md": "# Inline host\n- [ ] holder ![[inline-source]]\n",
    "inline-source.md": "- [ ] embedded-task\n",
}

# The BOM in bom.md is written as the escape \ufeff, so it stays visible in
# the source. This check makes sure nobody removed it by accident. Without
# it, the BOM case would test a plain file and pass for the wrong reason.
assert NOTES["bom.md"].startswith("\ufeff"), "bom.md must start with a BOM"


# ---------------------------------------------------------------------------
# The test cases.
#
# Each row: (case name, note to open, text of the task to click,
#            file that should change, view, status we expect).
# The view is "reading" (Reading view) or "live" (Live Preview). When a row
# has no view, it is "reading". That is why the Reading view rows below have
# only four parts.
# The status we expect is EXPECTED_STATUS ("/", the plugin did the work) when
# a row has no sixth part. Only the clicks the plugin leaves to Obsidian on
# purpose say OBSIDIAN_TOGGLE ("x").
# The comment at the end of each row says what the case proves.
# ---------------------------------------------------------------------------
READING = "reading"
LIVE = "live"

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
    # The label is the text of the line. A line with two tasks is clicked at its first task.
    ("Embed in task", "embed-in-task-host.md", "first-of-two", "embed-in-task-source.md"),  # an embed inside a task line
    ("Fence in list", "fence-in-list.md", "real", "fence-in-list.md"),  # a fence inside a list item
    ("HTML comment", "html-comment.md", "apple", "html-comment.md"),    # backticks inside comments
    ("Indented code", "indented-code.md", "real", "indented-code.md"),  # four-space indented code
    ("Tilde fence", "tilde.md", "real", "tilde.md"),                # a ~~~ code fence must not count
    ("Nested task", "nested.md", "child", "nested.md"),             # the inner task, not the outer one
    ("Ordered list", "ordered.md", "second", "ordered.md"),         # "2. [ ]" works like "- [ ]"
    ("Long note", "long.md", "bottom", "long.md"),                  # a task drawn late, far down the note
    ("Done task above", "ticked.md", "pending", "ticked.md"),       # a ticked task above stays ticked
    # A heading embed shows only part of its note, so the plugin leaves the click to Obsidian.
    ("Heading embed", "heading-host.md", "late", "heading-source.md", READING, OBSIDIAN_TOGGLE),
    ("BOM", "bom.md", "bravo", "bom.md"),                           # the byte order mark at the start stays

    # Live Preview cases. Same judge, same bytes on disk, other view.
    ("Live plain", "lf.md", "bravo", "lf.md", LIVE),                    # a normal task line
    ("Live callout inside", "callout.md", "inside", "callout.md", LIVE),  # a task inside a callout widget
    # Live Preview draws no checkbox for a quoted task ("> - [ ]"): it shows the
    # raw text, so there is nothing to click. We click the task after the quote,
    # which proves the quoted line does not throw the click off.
    ("Live blockquote", "blockquote.md", "after", "blockquote.md", LIVE),
    # Inside an inline embed in Live Preview the plugin leaves the click to Obsidian.
    ("Live inline embed", "inline-host.md", "embedded-task", "inline-source.md", LIVE, OBSIDIAN_TOGGLE),
]


def case_parts(row):
    """
    Return the six parts of one case row: (case, note, label, target, view, status).

    A row may leave out the status, and then also the view. Then the status is
    EXPECTED_STATUS and the view is "reading".
    """
    defaults = (READING, EXPECTED_STATUS)
    return (*row, *defaults[len(row) - 4:])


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


# Brings the test vault's window back on screen. Reading view only draws a
# note while its window is visible: in a minimized or hidden window the page
# stays empty, and no checkbox can be found or clicked.
SHOW_WINDOW = """
  const electron = window.require('electron');
  const win = (electron.remote || window.require('@electron/remote')).getCurrentWindow();
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
  await 1; return document.visibilityState;
"""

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
# The handler got a new name in the PR (readingViewEdit); 1.0.2 calls it
# applyAtCheckboxInReadingMode. We take whichever one the loaded build has.
HANDLER_NAMES = ("readingViewEdit", "applyAtCheckboxInReadingMode")
LOADED_HANDLER = f"""
  await 1;
  const plugin = app.plugins.plugins['{PLUGIN_ID}'];
  if (!plugin) return 'NOT LOADED';
  for (const name of {list(HANDLER_NAMES)!r}) {{
    if (typeof plugin[name] === 'function') return plugin[name].toString();
  }}
  return 'NO HANDLER';
"""

# Opens a note in the tab that is open now, in the view the case asks for.
# getLeaf(false) means "give me the tab that is open now, don't make a new
# one". ("Leaf" is Obsidian's word for a tab or pane.) Note: if that tab is
# pinned, Obsidian opens a new tab instead, so don't pin tabs in the test vault.
# The %s is the view state, made by view_state() below.
OPEN_NOTE = """
  const leaf = app.workspace.getLeaf(false);
  leaf.setViewState({type:'markdown', state:%s, active:true});
  await 1; return 'opened';
"""


def view_state(note, view):
    """
    Return the view state for OPEN_NOTE, as JavaScript object text.

    Obsidian's internal names for the views are a bit odd:
      - Reading view is mode 'preview'.
      - Live Preview is mode 'source' with source set to false.
        (Mode 'source' with source set to true is the plain Source mode,
        which shows the raw markdown and has no checkboxes to click.)
    """
    if view == LIVE:
        state = {"file": note, "mode": "source", "source": False}
    else:
        state = {"file": note, "mode": "preview"}
    # JSON is valid JavaScript here, and it puts quotes around the file name
    # for us.
    return json.dumps(state)


# Finds the checkbox whose task text ends with the given label, scrolls it
# into view, and returns the middle of the checkbox as "x,y" (in window
# pixels), for example "412,305". If it isn't on screen yet, it returns
# "NOTFOUND" followed by the task texts it did see, separated by "|".
# It also returns "NOTFOUND" if the checkbox is not really at that point
# (something covers it, or the page is still moving). A click there would
# miss, and a missed click changes no file, so we try again instead.
#
# The template needs two values: the view ("reading" or "live"), then the
# label. Both go in as JSON text, so they arrive in JavaScript as strings
# with the right quotes.
#
# Reading view and Live Preview draw tasks in different ways:
#   - Reading view draws every task as a list item (li) with a checkbox in it.
#   - Live Preview is a text editor (CodeMirror). Each line of the note is one
#     element with the class "cm-line". A task line is such a line, with the
#     checkbox drawn in place of the "[ ]". There is no li around it.
#   - But some blocks in Live Preview are drawn as one finished piece, called
#     a widget. A callout is one: the whole callout is drawn like in Reading
#     view, with li elements inside. An embedded note is one too.
# So in Live Preview the task's text is the text of the checkbox's own li when
# it has one (a widget), and the text of its own line when it has not.
FIND_CHECKBOX = """
  const view = %s, label = %s;
  // The same tab that OPEN_NOTE used (see the note about getLeaf above).
  const leaf = app.workspace.getLeaf(false);
  // The part of the tab that shows the note. In Reading view that is the
  // reading part. In Live Preview it is the editor.
  const page = leaf.view.containerEl.querySelector(view === 'live' ? '.markdown-source-view' : '.markdown-reading-view');
  if (!page) { await 1; return 'NOTFOUND the view is not open yet'; }
  if (view === 'live') {
    // A precaution. Live Preview may show the raw markdown near the cursor,
    // and raw markdown has no checkbox. So we put the cursor on line 0, the
    // title of every test note, away from all the tasks.
    // We only move it when it is not on line 0 already. Moving the cursor
    // scrolls the editor back to it, and that would undo the scrolling below
    // on the next try.
    const editor = leaf.view.editor;
    if (editor.getCursor().line !== 0) editor.setCursor({line: 0, ch: 0});
  }
  // A task's own text. We work on a copy, so the page itself is not changed.
  // We leave out the tasks nested inside it, so "parent" is not found when we
  // look for "child". We also leave out any embedded note inside it, so a
  // task line that holds an inline embed is not found by the embedded task's
  // text.
  // One exception: a task with no text of its own, only a second task in it
  // ("- [ ] - [ ] a", where the outer task is empty). It takes the text of
  // that list, so the label names the whole line. The outer task comes first
  // on the page, so it is the one that is found, and that is the first task of
  // the line.
  const ownText = el => {
    const c = el.cloneNode(true);
    const nestedList = c.querySelector('ul, ol');
    const nestedText = nestedList ? nestedList.textContent.trim() : '';
    c.querySelectorAll('ul, ol, .internal-embed, .markdown-embed').forEach(n => n.remove());
    return c.textContent.trim() || nestedText;
  };
  // The element that holds a checkbox's task: its own li if it has one,
  // otherwise (Live Preview, a normal line) its own editor line.
  const holder = box => box.closest('li.task-list-item') || box.closest('.cm-line');
  // Every task checkbox shown on the page, with the text of its own task.
  const boxes = [...page.querySelectorAll('input.task-list-item-checkbox')];
  const tasks = boxes.map(b => ({box: b, text: holder(b) ? ownText(holder(b)) : ''}));
  // The one task whose own text ends with our label.
  const task = tasks.find(t => t.text.endsWith(label));
  if (!task) {
    // Reading view only draws the part of a long note that is near the screen.
    // Scroll three screens further down so the next try can find it.
    // (Live Preview's editor scrolls in its .cm-scroller element. Today all
    // Live Preview cases use short notes, so this is mostly for Reading view.)
    const scroller = page.querySelector(view === 'live' ? '.cm-scroller' : '.markdown-preview-view') || page;
    if (scroller) scroller.scrollTop += scroller.clientHeight * 3;
    await 1; return 'NOTFOUND ' + tasks.map(t => t.text).join('|');
  }
  // The checkbox of that task.
  const box = task.box;
  // Scroll so the checkbox is in the middle of the screen.
  box.scrollIntoView({block:'center'});
  // Where the checkbox is now, measured from the top left of the window.
  const r = box.getBoundingClientRect();
  const x = Math.round(r.left + r.width/2), y = Math.round(r.top + r.height/2);
  // Make sure the checkbox itself is at that point, and not something on top
  // of it or empty space (for example because the page is still moving).
  // If it is not, the next try reads the place again.
  if (document.elementFromPoint(x, y) !== box) { await 1; return 'NOTFOUND checkbox not at its own middle'; }
  await 1; return x + ',' + y;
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

# Asks the open note to save its editor text to disk now.
#
# Why we need this: Reading view and Live Preview reach the disk in
# different ways.
#   - In Reading view the plugin writes the file at once (vault.process).
#   - In Live Preview the plugin changes the text in the editor. Obsidian
#     writes the editor text to disk later, about 2 seconds after the last
#     change.
# The judge reads the bytes on disk. Without a save, a Live Preview case is
# judged before the change is on disk. A good change would look like "nothing
# changed", and a wrong change would also look like "nothing changed". And the
# late save would land during the next case and spoil it.
#
# We don't wait for save() here, because an eval must finish fast. The
# waiting happens in Python.
SAVE_EDITOR = """
  app.workspace.getLeaf(false).view.save();
  await 1; return 'saving';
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
    or "> - [ ] inside". We split on all three kinds of line ending. A line
    can hold more than one task ("- [ ] - [ ] a"). We count it once, with the
    text after its last "[ ] ", so its label names the line.
    """
    labels = []
    for line in re.split(r"\r\n|\r|\n", text):
        match = re.search(r"^.*\[.\] (.*)$", line)
        if match:
            labels.append(match.group(1))
    return labels


def check_cases_are_unambiguous():
    """
    Stop if a case's label could point at more than one task.

    The script finds the checkbox on screen by "the task text ends with the
    label", and finds the status byte in the file by searching for
    "[ ] label". Both only work if exactly one task matches. Today every
    label is unique, but someone adding a case could add, say, "bravo" next to
    "big bravo", and then the click and the check would look at different
    tasks. This check makes that mistake loud instead of silent.
    """
    for row in CASES:
        case, note, label, target, view, status = case_parts(row)
        if view not in (READING, LIVE):
            sys.exit(f"Case '{case}': view '{view}' must be '{READING}' or '{LIVE}'.")
        if status not in (EXPECTED_STATUS, OBSIDIAN_TOGGLE):
            sys.exit(f"Case '{case}': status '{status}' must be EXPECTED_STATUS or OBSIDIAN_TOGGLE.")
        # Every task the click could hit (in the note we open, and in the
        # file that should change, which is different for the embed cases).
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
    # The byte order mark (BOM) is three bytes at the very start of a file.
    # If it was there before and is gone now, say so in plain words.
    bom = b"\xef\xbb\xbf"   # the BOM bytes, written as escapes so they stay visible
    if before.startswith(bom) and not after.startswith(bom):
        return "the byte order mark (BOM) at the start was lost"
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


def judge(vault, target, label, status):
    """
    Decide if one case passed.

    It passes only if:
      - exactly one file changed, and it's the file where the task lives,
      - that file has the same length as before,
      - the only byte that changed is the status character of the clicked task
        (the character between "[" and "]"),
      - and that character is now the status the case expects: EXPECTED_STATUS
        ("/", the next step in the plugin's default cycle), or OBSIDIAN_TOGGLE
        ("x") for a click the plugin leaves to Obsidian on purpose.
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
    # Where the status character of the clicked task is: the byte right after
    # "[" on the line that ends with our label. We look for "[ ] label", not
    # "- [ ] label", because a numbered task is written "2. [ ] second".
    # The label must be followed by a line ending or the end of the file, so
    # "real" never matches a task called "reality". If the line holds more than
    # one task ("- [ ] - [ ] a"), the click is on the first one, so we skip
    # over the other checkboxes between that one and the label.
    pattern = rb"\[ \] (?:- \[.\] )*" + re.escape(label.encode()) + rb"(\r\n|\r|\n|$)"
    status_at = re.search(pattern, before).start() + 1

    same_length = len(after) == len(before)
    rest_untouched = (after[:status_at] == before[:status_at]
                      and after[status_at + 1:] == before[status_at + 1:])
    new_status = after[status_at:status_at + 1]
    status_ok = new_status == status.encode()

    if same_length and rest_untouched and status_ok:
        return True, f"'{label}' -> [{status}], other bytes unchanged"
    if same_length and rest_untouched:
        # The right byte changed, but to the wrong character. Say who we think
        # wrote it: "x" where we wanted "/" is Obsidian's toggle, and the other
        # way round the plugin took a click it should leave to Obsidian.
        shown = new_status.decode("utf-8", errors="replace")
        who = "not the plugin?" if status == EXPECTED_STATUS else "the plugin took it?"
        return False, f"'{label}' -> [{shown}], expected [{status}] ({who})"
    # Other bytes changed. Say which task (or line) changed instead.
    return False, describe_change(before, after) + f" instead of '{label}'"


# ---------------------------------------------------------------------------
# One case, and the whole run.
# ---------------------------------------------------------------------------
def run_case(vault_name, vault, note, label, target, view, status):
    """Reset the notes, open one in the given view, click one checkbox, and judge the result."""
    write_all_notes(vault)
    time.sleep(0.8)                      # let Obsidian notice the new files

    js(vault_name, OPEN_NOTE % view_state(note, view))
    # FIND_CHECKBOX needs the view and the label, as JSON text (see its comment).
    find = FIND_CHECKBOX % (json.dumps(view), json.dumps(label))
    position = ""
    # The view draws the note a moment after it opens, and a long note only
    # as we scroll down, so we try up to 15 times, about one second apart.
    for _ in range(15):
        time.sleep(1.0)
        js(vault_name, find)                         # this call scrolls it into view
        time.sleep(0.3)                              # let the scrolling finish
        position = js(vault_name, find)              # this one reads its place
        # A good answer looks like "412,305". A bad one starts with NOTFOUND.
        if "," in position and not position.startswith("NOTFOUND"):
            break
    else:
        # The loop ran 15 times without "break": we never found the checkbox.
        return False, "could not find the checkbox: " + position[:40]

    x, y = map(int, position.split(","))
    js(vault_name, CLICK % (x, y, x, y))             # x and y twice: mouse down, mouse up
    time.sleep(1.5)                      # the plugin writes the file asynchronously
    if view == LIVE:
        # In Live Preview the change is only in the editor so far. Save it to
        # disk now, then wait for the save to finish (see SAVE_EDITOR). We do
        # this in every Live Preview case, also when Obsidian's own toggle
        # writes the file: a late save could still land on top of it.
        js(vault_name, SAVE_EDITOR)
        time.sleep(1.5)
    return judge(vault, target, label, status)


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
        description="Click checkboxes in Obsidian's Reading view and Live Preview and check what changed on disk.",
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
    # Make sure the window is on screen, or Reading view draws nothing.
    shown = js(args.vault_name, SHOW_WINDOW)
    if shown != "visible":
        sys.exit("Could not bring the test vault's window on screen, so Reading view "
                 f"would draw nothing. Obsidian answered: {shown[:200]!r}")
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
    looks_real = loaded.startswith(tuple(n + "(" for n in HANDLER_NAMES)) and len(loaded) >= 100
    if not looks_real or loaded not in build_code:
        sys.exit("Could not prove that the plugin code running in Obsidian is the build we copied. Stopping.")

    # 3. Run every case and print expected vs actual.
    print(f"\n=== {args.run.upper()}: build {args.build.name} ===")
    # The View column says where the click happened: "reading" (Reading view)
    # or "live" (Live Preview).
    print(f"{'Case':<20} {'View':<8} {'Expected':<42} {'Actual':<50} Result")
    passed = 0
    for row in CASES:
        case, note, label, target, view, status = case_parts(row)
        ok, actual = run_case(args.vault_name, args.vault_path, note, label, target, view, status)
        if ok:
            passed += 1
        expected = f"'{label}' -> [{status}] in {target} only"
        if status == OBSIDIAN_TOGGLE:
            expected = "Obsidian's own toggle: " + expected
        # The Actual column is 50 characters wide, but we never cut the text:
        # a longer answer just pushes the Result to the right.
        print(f"{case:<20} {view:<8} {expected:<42} {actual:<50} {'PASS' if ok else 'FAIL'}")

    # 4. Leave the notes clean for the next run.
    write_all_notes(args.vault_path)
    print(f"--- {passed}/{len(CASES)} passed")
    sys.exit(0 if passed == len(CASES) else 1)


if __name__ == "__main__":
    main()
