[繁體中文](README.md) | English

# gantt-board: a project Gantt board for Claude Code

A Gantt board in a single HTML file, plus a skill that has Claude maintain it by the rules, a check before Claude stops (hook), and a script that validates file changes.
Uses only the Python standard library and does not connect to the network.

- Layout: last updated time, things you need to do, waiting for your decision, project progress (five statuses, day/week/month views), and the log of your requests.
- Validation: Claude edits a draft copy, and the live file is replaced only after the draft passes the checks, so that items are not silently deleted.
- Stop check: when something you asked for was not logged on the board, or the board was not updated, Claude is blocked until it fills the gap.

**Note**: The board UI and `SKILL.md` are in Traditional Chinese.

`SKILL.md` also has a tidy-up section (「整理」): periodically, or when you ask to tidy the Gantt board (in Chinese: 「整理甘特圖」), Claude compares every item with the actual state, and removes only finished items that have evidence and to-dos or decisions that are out of date. It goes through the same stage → apply validation.

## Requirements
- Claude Code and Python 3.9 or later (command `python`; on macOS/Linux it may be `python3`)
- Optional: Playwright and Chromium. The browser check runs only if they are installed; this package will not install them for you.

## Installation
Before installing, read `gantt_hook.py` and `gantt_gate.py` yourself: the hook runs automatically on your computer.

1. Put the whole folder in `~/.claude/skills/gantt-board/`.
2. Create the Gantt board:
   ```
   python ~/.claude/skills/gantt-board/gantt_gate.py init
   ```
   This creates `~/.claude/gantt-board/board.html` (with fictional sample data); add `--empty` if you don't want the samples. Open it in a browser to view it.
3. (Recommended) Add the hook. Edit `~/.claude/settings.json` yourself and **merge** the following into your existing `hooks` (do not overwrite the whole file, and back it up first). Replace `<家目錄>` (your home directory) with your actual path:
   ```json
   {
     "hooks": {
       "UserPromptSubmit": [
         {"hooks": [{"type": "command", "command": "python \"<家目錄>/.claude/skills/gantt-board/gantt_hook.py\" userprompt"}]}
       ],
       "Stop": [
         {"hooks": [{"type": "command", "command": "python \"<家目錄>/.claude/skills/gantt-board/gantt_hook.py\" stop"}]}
       ]
     }
   }
   ```
4. Start a new conversation and ask Claude to update the Gantt board (in Chinese: 「更新甘特圖」).

### Optional settings (environment variables, can go in `env` in settings.json)
| Variable | Effect |
|---|---|
| `GANTT_BOARD` | Location of the live file |
| `GANTT_SCOPE` | Enable the hook only for conversations under this folder; unset = all conversations |
| `GANTT_NO_BROWSER` | Set to `1` to skip the browser check |

## What the hook does
- Saves the first 200 characters of each of your messages (common key formats are masked as `***`, but there is no guarantee that all of them are caught) to `requests.jsonl` in the Gantt board folder. You can delete that file yourself when you don't need it.
- Checks three things before Claude stops. The same set of problems blocks at most twice, after which Claude is let through.
- For messages that don't need to go on the board: `python gantt_hook.py ack <id> <原因>` (`<原因>` is the reason).
- Limitations: "file changes" are detected only from Claude's Edit/Write-type tools, so files changed by commands are not detected; if the hook itself errors, it always lets Claude through. It is a reminder, not security isolation.

## Disabling and removing
- Temporarily disable the hook: create an empty file named `OFF` in `~/.claude/gantt-board/`; delete it to re-enable.
- Remove: first take those two hook entries out of `settings.json`, then delete `~/.claude/skills/gantt-board/`. Your Gantt board is in `~/.claude/gantt-board/`; delete it only once you are sure you no longer want it.
- If the board gets broken: the previous version is `board.bak.html` in the same folder.

## Testing
Run in this folder:
```
python -m unittest -v test_gantt
```
The browser check has no automated test (only "skipped when not installed" is tested).

## License
MIT, see `LICENSE`.
