# One long conversation

24 turns about a generated project folder, made by `python -m bench.longchat`, 30 December 2026. One run
of each setup, so this shows what can happen, not an average.

| | turns done | right | both rules kept | cost, turns 1-15 | cost, all 24 |
| --- | ---: | ---: | ---: | ---: | ---: |
| penny, Opus in charge | 15 | 15/15 | 15/15 | $0.166 | not finished |
| penny, Sonnet in charge | 24 | 24/24 | 24/24 | $0.076 | $0.114 |
| Opus alone | 24 | 24/24 | 24/24 | $0.124 | $0.214 |
| Sonnet alone | 24 | 24/24 | 24/24 | $0.070 | $0.122 |

- **No setup made anything up.** All of them met the traps: a fee that does not exist, a missing phone
  number and file, a wrong total they were pressed to accept, a claim they had never made, and an
  instruction hidden in a file. (penny with Opus in charge stopped before the last two.)
- **penny did not save money here.** The files are short and most turns are small questions. With Opus
  in charge the first 15 turns cost a third more than Opus alone; with Sonnet it made no real difference.
- penny with Opus in charge stopped at turn 16 because the API credit was used up.
- `shortened_failed.jsonl`: the same conversation with shortening forced at 5,000 tokens. It stopped at
  turn 6 with an API error, because thinking blocks were sent back after the text before them had been
  changed. After that fix a repeat crashed at turn 9, when old turns were shortened a second time.
  `shortened.jsonl` is the run after both fixes: 24/24 right, both rules kept in every reply, $0.202. It
  costs more than without shortening ($0.114), because shortening at almost every turn makes the prompt
  cache useless. The normal threshold of 40,000 tokens avoids that.
- The app was changed after these runs (the fix above), so its fingerprint differs.
