# Changelog

## 0.2.0

Added
- Long conversations: old tool results are dropped above 40,000 tokens, and very long old turns are summed
  up by Sonnet. `/clear` forgets the conversation.
- `--batch` sends the workers' calls through the Batches API at half price. It can take an hour or more.
  Tested offline only.
- `/undo FILE`. Ctrl+C stops an answer without ending the chat.
- `python -m bench.longchat`: a conversation of 24 turns with computed answers.

Fixed
- Switching `/model` or `/solo` during a chat could make the API refuse the next message.
- Workers got only the first 1,500 lines of a long file, without a clear warning. Files are now attached
  whole up to 200,000 characters per task, and an answer from an incomplete file is marked "only partly
  read" and teaches the router nothing.
- A write that failed halfway could destroy the file. Files that are not UTF-8 were damaged when rewritten.
- One file edited by the user blocked the undo of all older changes.
- Search patterns with a folder, such as `src/**/*.py`, found nothing.
- A locked database ended the chat; answers could send control characters to the terminal.
- The contents of declined changes are no longer stored, and `.penny-router` is private on Linux.

Removed
- Opus 4.5, which retires on 22 January 2027.
