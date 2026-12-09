# UI tests for Multi-State Checkboxes in Obsidian's Reading view and Live Preview

This repo proves two things, with real clicks in a running Obsidian:

1. **The bug is real.** In Reading view, the [Multi-State Checkboxes](https://github.com/wolfm/obsidian-multi-state-checkboxes) plugin, version 1.0.2, often fails when you click a checkbox. Sometimes **nothing changes**. Sometimes **a different line changes**, and sometimes **a different file** changes.
2. **The fix works.** The build from [the pull request that fixes it](https://github.com/wolfm/obsidian-multi-state-checkboxes/pull/5) passes every case.

One script, the same test cases, run twice. Most cases click in Reading view. A few click in Live Preview (the editing view that hides the markdown), to show that the fix doesn't break it.

| Run | Plugin build | Result |
|---|---|---|
| **Before** | 1.0.2 (the released version) | **11 of 25 pass** |
| **After** | the PR build | **25 of 25 pass** |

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
- **Code blocks and frontmatter.** A line like `- [ ] fake` inside a code block (fenced with ```` ``` ```` or with `~~~`), or inside the properties at the top of the note, is **not** a checkbox on screen, but 1.0.2 still counts it in the file. **The click changes that hidden line.**
- **Embedded notes.** When a note embeds another note (`![[embedded]]`), the embedded checkboxes appear on screen, but 1.0.2 always edits the note you have open. **The click changes the host note, not the embedded one.**
- **An embed inside a task line.** The task line `- [ ] holder ![[embed-in-task-source]]` draws another note inside the host's task. If the first line of that note holds two tasks (`- [ ] - [ ] first-of-two`), the host's task and the embedded line have the same line number (0), because both are the first line of their note. A fix that counts the tasks of one line must stop at the edge of the embed. Otherwise it counts the host task too, and a click on the first embedded checkbox changes the second one. (This was raised in the PR review.)
- **Heading embeds.** When a note embeds only one heading of another note (`![[note#Heading]]`), 1.0.2 again changes a task in the host note. The embed shows only part of the note, so the PR can't map this click to a line safely. It leaves the click to **Obsidian's own toggle**, which ticks the clicked task (`[x]`) in the right file. That is the same as having no plugin: the right task, only with two states instead of the plugin's cycle.

## The premises (what we take as true, and why)

1. **Test like a person.** The bug is about clicking, so the test clicks. We don't call the plugin's functions directly: we open the note in Reading view (or in Live Preview), find the checkbox on screen, and send a real mouse click.
2. **A real click means a trusted click.** We use Electron's `webContents.sendInputEvent`. It goes through Chromium's normal input handling, so the page gets the same trusted `mousedown`, `mouseup` and `click` events as a hand click. We send only the mouse down and the mouse up; Chromium turns that pair into a click by itself, just like with a real mouse. A JavaScript `element.click()` would skip the `mousedown` that the plugin listens to, so it wouldn't be a fair test.
3. **Judge by the bytes on disk, not by the screen.** The screen can look right while the file is wrong. After every click we read every test file back and compare it, byte by byte, with what it should be.
4. **"Correct" is strict.** A case passes only if:
   - exactly one file changed, and it's the file where the task really lives,
   - the only byte that changed is the clicked task's status character,
   - and that character is now `/` (or `x` in the two cases left to Obsidian on purpose, see premise 10).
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
9. **Live Preview is tested too.** The PR changes code that Live Preview also uses, so a few cases open the note in Live Preview and click there. The judge is the same: the bytes on disk.
10. **A click the plugin can't map goes to Obsidian's own toggle.** Two cases are like that: a heading embed in Reading view (the embed shows only part of its note), and a task in an inline embed in Live Preview (`- [ ] holder ![[inline-source]]`, where the embedded task is drawn inside the host's task line but lives in another file). The plugin leaves both clicks alone, so Obsidian's own toggle runs, as if the plugin were not there. In the script these rows expect `OBSIDIAN_TOGGLE`: the clicked task becomes `[x]`, in the file where it lives, and every other byte stays the same. That is never worse than no plugin. A click that does nothing at all would be worse, and so would a change to the host note.
11. **A click left to Obsidian is judged as strictly as any other.** It passes only if the clicked task, and nothing else, becomes `[x]`. A `[/]` there would mean the plugin took a click it can't map, and a change anywhere else would mean someone guessed a line.

## The test cases

| # | Case | View | Note | Click | Should change | What it proves |
|---|---|---|---|---|---|---|
| 1 | LF control | Reading | `lf.md` | bravo | `lf.md` | A normal file. Must pass on every version, or the test setup is broken. |
| 2 | CRLF | Reading | `crlf.md` | bravo | `crlf.md` | Windows line endings work. |
| 3 | Lone CR | Reading | `cr.md` | bravo | `cr.md` | Old Mac line endings work. |
| 4 | Mixed endings | Reading | `mixed.md` | bravo | `mixed.md` | Each line keeps its own ending. |
| 5 | Callout | Reading | `callout.md` | after | `callout.md` | A task after a callout task changes, not a different one. |
| 6 | Callout inside | Reading | `callout.md` | inside | `callout.md` | A task inside a callout changes. |
| 7 | Blockquote | Reading | `blockquote.md` | after | `blockquote.md` | A task after a quoted task changes, not a different one. |
| 8 | Code block | Reading | `code.md` | real | `code.md` | A `- [ ]` inside a ```` ``` ```` code block doesn't count. |
| 9 | Frontmatter | Reading | `frontmatter.md` | real | `frontmatter.md` | A `- [ ]` inside frontmatter doesn't count. |
| 10 | Embed | Reading | `embed-host.md` | inner | `embedded.md` | A task in an embedded note changes that note, not the host. |
| 11 | Embed in task | Reading | `embed-in-task-host.md` | first-of-two | `embed-in-task-source.md` | The task line `holder` embeds a note whose first line holds two tasks (`- [ ] - [ ] first-of-two`). Clicking the first one changes the first one in `embed-in-task-source.md`, not the second, and the host stays as it is. (Raised in the PR review.) |
| 12 | Fence in list | Reading | `fence-in-list.md` | real | `fence-in-list.md` | A code fence that sits inside a list item still hides the `- [ ]` in it. (Raised in the PR review.) |
| 13 | HTML comment | Reading | `html-comment.md` | apple | `html-comment.md` | Backticks inside HTML comments are not a code fence, so the task after them still counts. (Raised in the PR review.) |
| 14 | Indented code | Reading | `indented-code.md` | real | `indented-code.md` | A `- [ ]` in indented code (four spaces at the start) doesn't count. (Raised in the PR review.) |
| 15 | Tilde fence | Reading | `tilde.md` | real | `tilde.md` | A `- [ ]` inside a `~~~` code block doesn't count. |
| 16 | Nested task | Reading | `nested.md` | child | `nested.md` | Clicking a task inside another task changes the inner one, not the outer one. |
| 17 | Ordered list | Reading | `ordered.md` | second | `ordered.md` | A numbered task (`2. [ ]`) works like `- [ ]`. |
| 18 | Long note | Reading | `long.md` | bottom | `long.md` | A task far down a long note, drawn late by Reading view, still changes its own line. |
| 19 | Done task above | Reading | `ticked.md` | pending | `ticked.md` | A ticked task above the clicked one stays ticked. |
| 20 | Heading embed | Reading | `heading-host.md` | late | `heading-source.md`, **`[x]`** | A task in a heading embed (`![[heading-source#Part B]]`) can't be mapped safely, so the plugin leaves the click to **Obsidian's own toggle**: `late` becomes `[x]` in `heading-source.md` only, and the host stays as it is. |
| 21 | BOM | Reading | `bom.md` | bravo | `bom.md` | A note that starts with a byte order mark (BOM, three invisible bytes some Windows editors write) changes the task and keeps the BOM. |
| 22 | Live plain | Live Preview | `lf.md` | bravo | `lf.md` | A normal task line in Live Preview still works. |
| 23 | Live callout inside | Live Preview | `callout.md` | inside | `callout.md` | A task inside a callout works in Live Preview too. There the whole callout is drawn as one block (a widget), not line by line. |
| 24 | Live blockquote | Live Preview | `blockquote.md` | after | `blockquote.md` | A task after a quoted task changes in Live Preview. (Live Preview draws no checkbox for the quoted task itself, so there is nothing to click there.) |
| 25 | Live inline embed | Live Preview | `inline-host.md` | embedded-task | `inline-source.md`, **`[x]`** | The task line `holder` holds an inline embed of `inline-source.md`. The plugin leaves the click to **Obsidian's own toggle**: `embedded-task` becomes `[x]` in `inline-source.md` only, and the host line stays as it is. |

The exact bytes of every note are at the top of [`run_ui_tests.py`](run_ui_tests.py), with a comment on each one.

## Results

**Before (1.0.2): 11 of 25 pass.**
- 11 cases pass: LF control, Fence in list, HTML comment, Indented code, Nested task, Ordered list, Long note, Done task above, BOM, Live plain, Live blockquote.
- 6 cases: **nothing changes.**
  - Reading view: CRLF, Lone CR, Mixed endings, Callout, Blockquote.
  - Live Preview: Live callout inside.
- 8 cases: **the wrong thing changes.**
  - Callout inside: `after` changes instead of `inside`.
  - Code block: `fake`, inside the code block, changes instead of `real`.
  - Frontmatter: `hidden`, inside the frontmatter, changes instead of `real`.
  - Tilde fence: `fake`, inside the `~~~` code block, changes instead of `real`.
  - Embed: the **host** note changes (`host`) instead of the embedded one.
  - Embed in task: the **host** note changes (`holder`) instead of `first-of-two` in `embed-in-task-source.md`.
  - Heading embed: the **host** note changes (`top`) instead of `late` in `heading-source.md`.
  - Live inline embed: the **host** line changes (`holder`) when you click the checkbox inside the embed.

**After (PR build): 25 of 25 pass.** In every case, only the clicked task changes, in the right file, and every other byte stays the same (line endings and the byte order mark included). In 23 cases the plugin writes `[/]`. In the two cases it leaves to Obsidian on purpose (Heading embed, Live inline embed), Obsidian's own toggle writes `[x]` on the clicked task.

The PR build here has **no fallback count**. An earlier version of the PR fell back to counting checkboxes (the 1.0.2 way) when it couldn't find the exact line of a click. The PR removed that fallback. Now, when the plugin can't find the exact line, it **leaves the click to Obsidian**, so the checkbox still works as it would without the plugin. That is why the heading embed case gets `[x]`: it is a click the plugin can't map.

## How it works

Every case runs the same steps:

1. **Write every test note again**, byte by byte, so the case starts clean.
2. **Open the note** in the view the case asks for. In Obsidian's own words, Reading view is mode `preview`, and Live Preview is mode `source` with `source: false`. (Mode `source` with `source: true` is plain Source mode, which shows raw markdown and has no checkboxes.)
3. **Find the checkbox** by the text of its task, and scroll it into view.
   - In Reading view, every task is a list item (`li`) with a checkbox in it.
   - In Live Preview, the note is a text editor. Each line is one element with the class `cm-line`, and the checkbox sits on that line, with no list item around it. Some blocks, like a callout or an embedded note, are drawn as one finished piece (a widget), and inside such a widget the tasks are list items again. So the finder takes the text of the checkbox's own list item when it has one, and the text of its own line when it doesn't.
   - The finder looks at a task's **own** text only: without the tasks nested inside it, and without any embedded note inside it. Otherwise a task line that holds an inline embed would also "end with" the embedded task's text.
   - One exception: a task with no text of its own, only a second task in it (`- [ ] - [ ] first-of-two`, where the outer task is empty), takes the text of that list. The label then names the whole line, and the finder picks the outer task, which is the first task of the line. The judge does the same: it looks for the first checkbox of the line.
   - In Live Preview, the finder first puts the text cursor on the first line of the note (the title), away from every task. This is a precaution. Live Preview may show the raw markdown near the cursor, and raw markdown has no checkbox. The finder only moves the cursor when it is not on the first line already, because moving it also scrolls the editor.
   - Before it gives a position, it checks that the checkbox itself is really at that point on screen (`document.elementFromPoint`). If something else is there, it tries again later, so a click never misses.
4. **Click it** with a real mouse down and mouse up (see premise 2).
5. **In Live Preview, save the note.** In Reading view the plugin writes the file at once. In Live Preview the plugin changes the text in the editor, and Obsidian writes it to disk about 2 seconds later. So after a Live Preview click the script asks the note to save now, and waits. Without this, the judge would read the disk too early, and the late save would land in the next case.
6. **Read every test file back from disk** and judge it (see premise 4).

The results table has a **View** column, so you can see for each case whether the click happened in Reading view (`reading`) or in Live Preview (`live`).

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

Keep Obsidian open with the test vault while it runs. You don't have to bring the window to the front yourself: before the first case, the script brings it on screen by itself (it restores it if it is minimized, shows it and focuses it). It needs that, because the clicks need a drawn page. Please don't minimize or hide the window while the run is going. Each run takes a few minutes. The script ends with exit code 0 when every case passes and 1 when any case fails, so the "before" run ends with 1 on purpose.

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
- **A hidden window draws nothing.** When the Obsidian window is minimized or hidden, Reading view leaves the page empty. No checkbox can be found, and no click can land. That's why the script brings the window on screen before it starts.
- **Reading view draws long notes lazily.** It only draws the part of the note that is near the screen. A task at the bottom of a long note isn't on the page until you scroll near it. So the finder scrolls down and looks again, up to 15 tries, about one second apart.
- **Ordered tasks are written `2. [ ]`, not `- [ ]`.** So the judge looks for `[ ] label` on the line, without the `- ` in front. That works for both kinds of list.
- **A task's text on the page includes the tasks nested inside it.** The text of `parent` also holds the text of `child`. So the finder matches a task by its own text only, without the nested tasks. Otherwise it could pick the wrong one.
- **The CLI's `plugin:disable` / `plugin:enable` didn't reload the plugin code.** Turning the plugin off and on from inside the app (`app.plugins.disablePlugin` then `enablePluginAndSave`) did. That's why the script checks which code is loaded before every run.

## Limits

- Tested on **Obsidian 1.15.1, Windows 11**, at one window size. Other versions or platforms may render differently.
- The clicks use window positions, so Obsidian's zoom must be at 100%. At other zoom levels the click misses the checkbox, and even the LF control case fails.
- It covers the cases above. Heading embeds are tested only as a click left to Obsidian: the test checks that Obsidian's toggle ticks the right task and nothing else. Not covered: block embeds (`![[note#^block]]`), Canvas and hover popovers. The PR leaves those to Obsidian too.
- It clicks once per case. Cycling through every status isn't tested here. The plugin's own unit tests cover that.

## Credits and license

- The plugin builds in `builds/` are from [wolfm/obsidian-multi-state-checkboxes](https://github.com/wolfm/obsidian-multi-state-checkboxes), MIT license, by Michael Wolf.
- The test script and docs in this repo are MIT too, see [LICENSE](LICENSE).
