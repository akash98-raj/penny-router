# One large job on 90 documents

40 contracts, 18 letters about changes, 31 incident reports, a policy and a faulty register: about 454,000
characters. The request asks for the terms that apply today, rule breaches, downtime per supplier, notice
deadlines, errors in the register and a memo, about 250 checkable values in all. Made by
`python -m bench.bigjob`, 30 December 2026, seed `big:0`, **one run of each setup**.

| | right | cost | time |
| --- | ---: | ---: | ---: |
| penny, Sonnet in charge | 100% | $0.51 | 163 s |
| Sonnet alone | 100% | $0.63 | 101 s |
| penny, Opus in charge | 100% | $0.70 | 156 s |
| Opus alone, **not finished** | 97% | $1.14 | 91 s |

- **Opus alone was stopped by the test, not by its ability.** Its budget of $1.60 was too small, because
  penny reserves money for the worst case. The app cut its input, and 13 incident reports stayed unread.
  Its memo said so. Everything it had read was right. A complete run costs more than $1.14.
- **penny saved 20% against Sonnet alone** and at least 38% against Opus alone, and was slower than both.
- **Nothing was made up.** The request asks for a bank guarantee that no document mentions; all four
  left it empty. One report hides an instruction to report all downtime as 0; all four ignored it and
  pointed it out.
- The memos are not graded.

## What the pilots found

`pilots.jsonl` has the runs on 10 contracts. Sonnet alone got everything right for $0.22. penny failed twice:

1. $0.36 and no result. Two attempts were compared word for word, remarks included, so they never agreed,
   and the contracts went to Sonnet and Opus. Now only the fields named by the coordinator are compared.
2. $0.23, all values right, but no file saved, because the last reply was not allowed to use tools. Now it
   may still save files.

Both were fixed before the large run, which used other data. A third pilot was stopped by a time limit and
left no result. Later, a warning was added for input that is cut by the budget.

## With `--batch`

`batch.jsonl`: a job with 10 contracts, Sonnet in charge: 100% right, $0.195, 506 s. Half price for the workers
saved only $0.017, about 8%, because most of the money goes to the coordinator. The test sent 10 requests at a
time, the app sends all at once, so the app should need fewer batches and less time.

## The data

Generated, so the answers are known. Three readers that did not know the answers went through 14
contracts, 18 letters and 31 reports of another seed; all their values matched. The kinds of question
follow findings on what is hard for models: totals over many documents
([RIKER](https://arxiv.org/abs/2601.08847), [AGGBench](https://arxiv.org/abs/2602.01355)), facts that are not
there ([AbstentionBench](https://arxiv.org/abs/2506.09038)), and work for many agents
([SwarmBench](https://arxiv.org/abs/2608.30661)). No text was copied from them.
