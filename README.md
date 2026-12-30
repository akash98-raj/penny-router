# penny-router

A terminal chat for work on many files. A strong Claude model plans, cheap ones do the reading and writing, and every checked answer teaches the router which model is good enough.

**Result, on five generated test jobs, one run each:** with Opus in charge, a job cost 56% less than the same job done by Opus alone ($0.036 against $0.083), with all 42 items right. With Sonnet in charge it cost 55% less than Sonnet alone ($0.021 against $0.048). The saving comes from jobs with many files; **small jobs cost more**, up to twice as much for a single question.

**On a larger job, 90 long documents, one run:** penny with Sonnet in charge got all of about 250 values right for $0.51, against $0.63 for Sonnet alone. With Opus in charge it was also all right, for $0.70; Opus alone had spent $1.14 before its budget stopped it with 13 documents unread. See [the large job](results/bigjob).

**If you can write a script for the job, do that:** Haiku on each file, twice, with a stronger model if the answers differ, also got everything right for $0.009. penny is for requests that are not worth a script.

![Average cost of a job for each setup](docs/cost.svg)

## What it looks like

A real session with the example logs in this repo. The answer is shortened, the rest is as printed:

```
> penny run "For each log, say in one sentence what went wrong and how often. Save the
  overview as problems.md and tell me which service to look at first." --root examples --yes

  · logs:logs/search.log: haiku $0.0005 not checked
  · logs:logs/mailer.log: haiku $0.0007 not checked
  · logs:logs/auth.log: haiku $0.0008 not checked
  · logs:logs/export.log: haiku $0.0008 not checked
  · logs:logs/billing.log: haiku $0.0008 not checked
  · logs:logs/storage.log: haiku $0.0009 not checked

The counts matter here, so I'm checking them against the logs with a direct search.

**Look at `export` first.** It failed to write a report 30 times between 08:05 and 11:26 because
the disk was full. [...]
The overview is saved in `problems.md`, and I checked the counts against the ERROR and WARN
lines in the logs.

role        model                calls     input   output      cost
coordinator opus-5-6                 5     24038     1758   $0.0768
worker      haiku-5-5                6     21288     3538   $0.0044
```

Haiku read all six logs for less than half a cent; most of the money went to Opus for planning and double-checking. That is typical, and the reason why small jobs do not pay off.

## Quick start

Python 3.12 or newer and an Anthropic API key. On Windows PowerShell:

```
git clone https://github.com/akash98-raj/penny-router
cd penny-router
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
copy .env.example .env
```

On Linux or macOS, activate with `source .venv/bin/activate` and use `cp`. Then put your key into `.env`. To use penny from any folder, put that file into `.penny-router` in your home folder instead.

| Task | Command |
| --- | --- |
| Chat about the files in a folder | `penny chat --root examples` |
| One question | `penny run "Which logs contain errors?" --root examples` |
| Files it changed | `penny changes --root examples` |
| What the router has learned | `penny learned` |
| Tests and lint, no key needed | `pytest` and `ruff check .` |

**There is no spending limit unless you set one** with `--budget 0.50`. The cost is shown after every answer. In the chat, Ctrl+C stops an answer, `/undo` takes back the latest file change or, with a path, the latest one to that file, `/bad TASK` marks an answer as wrong, `/cost` shows the spending per model, and `/clear` forgets the conversation, which saves tokens when you change the subject. For large jobs that can wait, `--batch` halves the price of the workers.

## How it works

```mermaid
flowchart LR
  U[You] --> C[Coordinator<br>Opus or Sonnet]
  C -->|tasks with a tier| R[Router]
  R --> W[Workers<br>one per file]
  W --> K{Check}
  K -->|passed| C
  K -->|failed| R
  C --> F[File changes]
  F -->|you approve,<br>decline or undo| H
  K --> H[(History)]
  H -->|corrects clear mistakes| R
  H -->|track record| C
```

- **The coordinator decides** whether to delegate and which tier each task needs: light (Haiku), standard (Sonnet) or strong (Opus). One instruction can cover hundreds of files. The app inserts the workers' answers into the reply or saves them to files, so the coordinator does not pay to retype them. ([chat.py](src/penny_router/chat.py))
- **Checks.** Answers can be checked for JSON form, allowed labels, text that must appear, quotes that must exist in the file, or Python tests (only with `--run-code`). For short answers, two independent attempts can be required to agree. What fails is repaired or passed to a stronger model. ([checks.py](src/penny_router/checks.py), [engine.py](src/penny_router/engine.py))
- **Changing files.** You see each change as a diff and answer yes, no or all. Changes are recorded with the old content and can be undone, also in a later session. A file you edited since is never overwritten. ([changes.py](src/penny_router/changes.py))
- **Learning.** Only proof counts: tests that ran, two attempts that agreed, or your own decision. Approving a worker's text confirms it; declining, undoing or `/bad` rejects it. The coordinator sees the pass rates. The router overrules its choice of tier only after at least five such results and when it is 90% sure that this is cheaper, and it never starts lower than asked if the answer's content will not be checked. Old results fade, so learning never stops. ([learn.py](src/penny_router/learn.py))
- **Spending.** With `--budget`, the worst case of every call is reserved before it is sent, and a call that does not fit is not made. ([budget.py](src/penny_router/budget.py))
- **Older models** take over when the rate limit of the current one is reached, if their price is similar. ([lanes.py](src/penny_router/lanes.py))

## Results

Measured on 30 December 2026 with real API calls. Five kinds of job with generated data and known answers, **one run of each**. The app was fixed before the run, and the data had not been used before. Bugs found in a later review have been fixed since, without measuring again; the fixes change what workers are sent (long files arrive whole, and one-call tasks no longer pay for caching), so new runs will differ a little.

| | cost per job | vs Opus alone | items right | median time |
| --- | ---: | ---: | ---: | ---: |
| penny, Opus in charge | $0.036 | -56% | 42/42 | 15 s |
| penny, Sonnet in charge | $0.021 | -74% | 42/42 | 13 s |
| Opus alone | $0.083 | | 42/42 | 9 s |
| Sonnet alone | $0.048 | -42% | 42/42 | 10 s |
| Haiku alone | $0.003 | -96% | 41/42 | 13 s |
| Fixed script: Haiku on each file, twice | $0.009 | -89% | 42/42 | 8 s |

Cost by kind of job:

| | 8 long logs | 14 orders | 16 tickets | 3 functions | 1 question |
| --- | ---: | ---: | ---: | ---: | ---: |
| penny, Opus in charge | $0.055 | $0.034 | $0.035 | $0.037 | $0.020 |
| penny, Sonnet in charge | $0.034 | $0.021 | $0.021 | $0.021 | $0.010 |
| Opus alone | $0.202 | $0.107 | $0.066 | $0.028 | $0.010 |
| Sonnet alone | $0.124 | $0.056 | $0.037 | $0.015 | $0.006 |

- **What the money buys.** With Opus in charge, 83% of the cost is Opus itself: understanding the request, writing the instructions and the answer. The script skips that, because a person has already done it.
- **Quality.** All setups were nearly perfect, so these jobs cannot show a difference in quality. Haiku alone was less reliable in the earlier runs: in the first one, two of its three log jobs had errors.
- **Repeatability.** The version before this one, on other data and with two runs of most jobs, cost 54% less than Opus alone. With Sonnet in charge, single log jobs cost between $0.033 and $0.164 there.
- **Test settings.** The jobs ran with `--run-code`, which is off by default, and read only. Two answers of the script were first graded wrong because they were in bold; this was corrected after the run.

**A long mixed conversation** (24 turns, one run): every answer was right in every setup, including questions with false premises, but **penny did not save money**. The files were short: with Opus in charge it cost a third more than Opus alone over the 15 turns that it finished before the API credit ran out, and with Sonnet about the same as Sonnet alone. See [longchat](results/longchat).

**Does learning save money?** So far this is only shown in a simulation with invented models: over 2,000 tasks it cost 9% less than following the coordinator's choices on easy work, and 2% less on hard work. On easy work, always starting with the cheapest model was as good or slightly better. The live runs were too short to show an effect.

Details are in [results/summary.md](results/summary.md) and [results/simulation.txt](results/simulation.txt). Two earlier runs, one of them with an unfair comparison, are kept with explanations in [first_run](results/first_run) and [second_run](results/second_run).

| Reproduce | Command | API cost |
| --- | --- | --- |
| Whole jobs | `python -m bench.jobs --split release --arms penny,penny-sonnet,opus,sonnet,haiku,script --out jobs.jsonl` | about $1 |
| Tables and chart from the files in `results` | `python -m bench.report` | none |
| Simulation | `python -m bench.simulate` | none |

## When to use something else

- **A fixed, repeated job:** write a short script. It needs no coordinator.
- **A few short files or one question:** ask Sonnet or Opus directly, or use `--solo`.
- **Programming:** an agent such as Claude Code can run commands and tests, and it can use cheaper subagents too.
- **Routing in your own app:** libraries such as RouteLLM or LiteLLM are made for that.

penny fits when the request changes every time, covers many files, and needs a strong model for the plan or the conclusion.

## Limitations

- One run per kind of job, on generated data. Your savings will differ, and can be negative.
- "Check passed" is not a guarantee. A form check says nothing about the content, and two attempts can make the same mistake.
- Costs come from the price list in [catalog.py](src/penny_router/catalog.py), read on 30 December 2026. Set a spending limit on the API key as well.
- Text hidden in a file can mislead a model. It cannot run commands, but it could propose a bad change, so read the diffs. **Do not use `--yes` or `--run-code` on files you do not trust.** `--run-code` runs Python written by a model on your computer, without a sandbox.
- Only text files up to 2 MB inside the folder you name, and only UTF-8 files can be changed. Of a very long file (over 200,000 characters, all files of a task together) a worker gets the beginning and is told to read the rest itself; the coordinator is told too. Files that usually hold secrets, such as `.env`, private keys or names containing "secret", are skipped. What the models read is sent to the Anthropic API.
- `.penny-router` in your home folder keeps the old and new content of changed files, so that they can be restored. Delete `changes.db` to remove them.
- Chats are not saved. Above 40,000 tokens, older turns are shortened: tool results are dropped, and very long conversations are summed up, which can lose details. Shortening has been tested live in one conversation; `--batch` in one small job, where it saved about 8% of the total and took 8 minutes.
- Tested on Windows 11 and Ubuntu, not on macOS.

## Data and licence

All test data and the example logs are generated. MIT licence, see [LICENSE](LICENSE). Not affiliated with Anthropic.
