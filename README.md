# UI tests for Multi-State Checkboxes in Obsidian's Reading view

This repo proves two things, with real clicks in a running Obsidian:

1. **The bug is real.** In Reading view, the [Multi-State Checkboxes](https://github.com/wolfm/obsidian-multi-state-checkboxes) plugin, version 1.0.2, often fails when you click a checkbox. Sometimes **nothing changes**. Sometimes **a different line changes**, and sometimes **a different file** changes.
2. **The fix works.** The build from [the pull request that fixes it](https://github.com/wolfm/obsidian-multi-state-checkboxes/pull/5) passes every case.

One script, the same 10 test cases, run twice:

| Run | Plugin build | Result |
|---|---|---|
| **Before** | 1.0.2 (the released version) | **1 of 10 pass** |
| **After** | the PR build | **10 of 10 pass** |

Full output: [`results/before.txt`](results/before.txt) and [`results/after.txt`](results/after.txt).

---

## The problem, in plain words

You open a note in **Reading view** (the view that shows the note formatted, not the raw text) and click a checkbox. The plugin has to find **which line of the file** that checkbox came from, then change the character between `[` and `]` on that line.

Version 1.0.2 finds the line like this: "the clicked checkbox is the 3rd one on screen, so I'll change the 3rd checkbox line in the file." That only works when the screen and the file have exactly the same checkboxes in the same order. Very often they don't:

- **Line endings.** Files saved on Windows end every line with `\r\n` (CRLF). Very old Mac files use `\r` alone (CR). 1.0.2 only splits lines on `\n`.
  - In a CRLF file, each line keeps a stray `\r` at its end, and the pattern refuses it: in JavaScript `.` does not match `\r`, and `$` without the `m` flag only matches at the very end.
  - In a lone CR file there is no `\n` at all, so the whole file is one long line, and that line doesn't look like a task.

  Either way, **the click does nothing**. The plugin also blocks Obsidian's own toggle, so nothing happens at all.
- **Callouts and blockquotes.** A task like `> - [ ] inside` shows up on screen, but 1.0.2's pattern doesn't allow the `>` at the start, so it isn't counted in the file. The counts go out of step, and **the click changes the wrong task**, or nothing.
- **Code blocks and frontmatter.** A line like `- [ ] fake` inside a code block, or inside the properties at the top of the note, is **not** a checkbox on screen, but 1.0.2 still counts it in the file. **The click changes that hidden line.**
- **Embedded notes.** When a note embeds another note (`![[embedded]]`), the embedded checkboxes appear on screen, but 1.0.2 always edits the note you have open. **The click changes the host note, not the embedded one.**

## The premises (what we take as true, and why)

1. **Test like a person.** The bug is about clicking, so the test clicks. We don't call the plugin's functions directly: we open the note in Reading view, find the checkbox on screen, and send a real mouse click.
2. **A real click means a trusted click.** We use Electron's `webContents.sendInputEvent`. It goes through Chromium's normal input handling, so the page gets the same trusted `mousedown`, `mouseup` and `click` events as a hand click. We send only the mouse down and the mouse up; Chromium turns that pair into a click by itself, just like with a real mouse. A JavaScript `element.click()` would skip the `mousedown` that the plugin listens to, so it wouldn't be a fair test.
3. **Judge by the bytes on disk, not by the screen.** The screen can look right while the file is wrong. After every click we read every test file back and compare it, byte by byte, with what it should be.
4. **"Correct" is strict.** A case passes only if:
   - exactly one file changed, and it's the file where the task really lives,
   - the only byte that changed is the clicked task's status character,
   - and that character is now `/`.
   Line endings, other tasks and other files must all stay exactly the same.

   Why exactly `/`: with the plugin's default settings, one click moves a task from `[ ]` to `[/]`. If the plugin doesn't handle a click, Obsidian's own code handles it and writes `[x]`. So `[x]` on the right line still means the plugin failed. To make sure the defaults are in place, the script writes the plugin's default settings (`data.json`) into the test vault before every run.
5. **Every case starts clean.** Before each case, all test notes are written again from fixed bytes. No case can affect the next one.
6. **Same test, two builds.** The notes, the clicks and the expectations are identical in both runs. Only the plugin build changes, so any difference in the results comes from the plugin code.
7. **Prove which code is running.** Before testing, the script reads the click handler that is actually loaded in Obsidian and checks it's the one from the build we copied. (We learned this the hard way: once, Obsidian kept running the old code after the new file was copied.)
8. **Never touch a real vault.** The script overwrites the test notes on every case, and the plugin files and settings in the vault. So before it writes anything, it checks three things, and refuses to run if one fails:
   - the vault name contains `test`,
   - the `--vault-path` folder has the same name as `--vault-name` (Obsidian names a vault after its folder),
   - Obsidian itself says the vault it has open with that name lives in that same folder.

   So a typo in the path can't make it write into your real notes.

## The test cases

| # | Case | Note | Click | Should change | What it proves |
|---|---|---|---|---|---|
| 1 | LF control | `lf.md` | bravo | `lf.md` | A normal file. Must pass on every version, or the test setup is broken. |
| 2 | CRLF | `crlf.md` | bravo | `crlf.md` | Windows line endings work. |
| 3 | Lone CR | `cr.md` | bravo | `cr.md` | Old Mac line endings work. |
| 4 | Mixed endings | `mixed.md` | bravo | `mixed.md` | Each line keeps its own ending. |
| 5 | Callout | `callout.md` | after | `callout.md` | A task after a callout task changes, not a different one. |
| 6 | Callout inside | `callout.md` | inside | `callout.md` | A task inside a callout changes. |
| 7 | Blockquote | `blockquote.md` | after | `blockquote.md` | A task after a quoted task changes, not a different one. |
| 8 | Code block | `code.md` | real | `code.md` | A `- [ ]` inside a code block doesn't count. |
| 9 | Frontmatter | `frontmatter.md` | real | `frontmatter.md` | A `- [ ]` inside frontmatter doesn't count. |
| 10 | Embed | `embed-host.md` | inner | `embedded.md` | A task in an embedded note changes that note, not the host. |

The exact bytes of every note are at the top of [`run_ui_tests.py`](run_ui_tests.py), with a comment on each one.

## Results

**Before (1.0.2): 1 of 10 pass.**
- 5 cases: **nothing changes** (CRLF, lone CR, mixed, callout, blockquote).
- 4 cases: **the wrong thing changes.**
  - Callout inside: `after` changes instead of `inside`.
  - Code block: `fake`, inside the code block, changes.
  - Frontmatter: `hidden`, inside the frontmatter, changes.
  - Embed: the **host** note changes instead of the embedded one.

**After (PR build): 10 of 10 pass.** In every case only the clicked task changes, in the right file, and every other byte stays the same.

## How to run it yourself

Setup, once:
1. Install Obsidian desktop with the command line feature. This was tested on 1.15.1.
2. In Obsidian, turn on Settings > General > Command line interface. Open a new terminal and check that the `obsidian` command is found (for example `obsidian version`).
3. Install Python 3.8 or newer. No extra packages.
4. Make an **empty folder** whose name contains `test`, for example `msc-testvault`, and open it in Obsidian as a vault. Its name in Obsidian is the folder name; pass that same name to `--vault-name`. You don't need to switch on community plugins: the script does that in the test vault by itself.
5. In that vault, set the zoom to 100% (Ctrl+0, or Cmd+0 on macOS), and don't pin any tab.

Then, from the folder of this repo:

```
python run_ui_tests.py --vault-name msc-testvault --vault-path PATH/TO/msc-testvault --build builds/1.0.2 --run before
python run_ui_tests.py --vault-name msc-testvault --vault-path PATH/TO/msc-testvault --build builds/pr-fix --run after
```

Keep the test vault's Obsidian window open, in front and not minimized while it runs. The clicks need a rendered page. Each run takes about a minute. The script ends with exit code 0 when every case passes and 1 when any case fails, so the "before" run ends with 1 on purpose.

## What's in this repo

| Path | What it is |
|---|---|
| `run_ui_tests.py` | The test: notes, cases, the clicking and the judging. Every step is commented. |
| `builds/1.0.2/` | The released plugin, version 1.0.2: `main.js` and `manifest.json`, unchanged. |
| `builds/pr-fix/` | The plugin built from the PR branch (`npm run build`). Its `manifest.json` still says 1.0.2, because the PR doesn't change the version number. The script tells the builds apart by the code that is loaded, not by the version number. |
| `builds/LICENSE-plugin` | The plugin's own MIT license, which comes with the builds. |
| `results/` | The output of both runs, as printed. |

## Things we learned while building this

- **Obsidian's `eval` gives up after about a second** and prints nothing. So every step is a short `eval`, and the waiting happens in Python.
- **A top-level `return` in `eval` only works when the code also uses `await`.** So every snippet uses `await` somewhere; when it has nothing real to wait for, it uses `await 1`.
- **The CLI's `dev:cdp` command failed silently** on our machine. Electron's `sendInputEvent` worked, and gives the same trusted events.
- **The CLI's `plugin:disable` / `plugin:enable` didn't reload the plugin code.** Turning the plugin off and on from inside the app (`app.plugins.disablePlugin` then `enablePluginAndSave`) did. That's why the script checks which code is loaded before every run.

## Limits

- Tested on **Obsidian 1.15.1, Windows 11**, at one window size. Other versions or platforms may render differently.
- The clicks use window positions, so Obsidian's zoom must be at 100%. At other zoom levels the click misses the checkbox, and even the LF control case fails.
- It covers the 10 cases above. Not covered: heading or block embeds (`![[note#Heading]]`), Canvas and hover popovers. The PR lists those as known limits too.
- It clicks once per case. Cycling through every status isn't tested here. The plugin's own unit tests cover that.

## Credits and license

- The plugin builds in `builds/` are from [wolfm/obsidian-multi-state-checkboxes](https://github.com/wolfm/obsidian-multi-state-checkboxes), MIT license, by Michael Wolf.
- The test script and docs in this repo are MIT too, see [LICENSE](LICENSE).
