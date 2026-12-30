# Results

Made by `python -m bench.report` from the files in this folder. App version a4e857ecdad9,
API cost $7.06.

## Whole jobs

|  | cost per job | vs Opus alone | items right | jobs fully right | median time |
| --- | ---: | ---: | ---: | ---: | ---: |
| penny, Opus in charge | $0.030 | -60% | 122/123 | 14/15 | 14 s |
| penny, Sonnet in charge | $0.028 | -63% | 123/123 | 15/15 | 13 s |
| Opus alone | $0.076 | +0% | 123/123 | 15/15 | 10 s |
| Opus alone, low effort | $0.078 | +3% | 123/123 | 15/15 | 9 s |
| Sonnet alone | $0.044 | -42% | 123/123 | 15/15 | 10 s |
| Haiku alone | $0.004 | -94% | 114/123 | 13/15 | 16 s |

Average cost (lowest-highest) and items right:

|  | logs | orders | tickets | functions | question |
| --- | ---: | ---: | ---: | ---: | ---: |
| penny, Opus in charge | $0.068 (0.045-0.109), 24/24 | $0.022 (0.021-0.022), 41/42 | $0.024 (0.018-0.032), 48/48 | $0.020 (0.019-0.020), 6/6 | $0.018 (0.017-0.018), 3/3 |
| penny, Sonnet in charge | $0.088 (0.031-0.143), 24/24 | $0.016 (0.015-0.016), 42/42 | $0.014 (0.011-0.018), 48/48 | $0.015 (0.012-0.022), 6/6 | $0.009 (0.009-0.009), 3/3 |
| Opus alone | $0.183 (0.179-0.185), 24/24 | $0.108 (0.107-0.109), 42/42 | $0.065 (0.065-0.066), 48/48 | $0.018 (0.017-0.018), 6/6 | $0.006 (0.005-0.006), 3/3 |
| Opus alone, low effort | $0.180 (0.177-0.185), 24/24 | $0.109 (0.106-0.114), 42/42 | $0.068 (0.065-0.073), 48/48 | $0.020 (0.017-0.024), 6/6 | $0.014 (0.014-0.015), 3/3 |
| Sonnet alone | $0.103 (0.100-0.108), 24/24 | $0.059 (0.057-0.062), 42/42 | $0.038 (0.037-0.040), 48/48 | $0.011 (0.009-0.014), 6/6 | $0.007 (0.007-0.007), 3/3 |
| Haiku alone | $0.012 (0.011-0.012), 15/24 | $0.004 (0.004-0.005), 42/42 | $0.004 (0.003-0.004), 48/48 | $0.001 (0.001-0.001), 6/6 | $0.001 (0.001-0.001), 3/3 |

## Ordinary single tasks

|  | tasks | right | right, extra text | wrong | gave up | cost per task |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| haiku | 40 | 39 | 0 | 1 | 0 | $0.0004 |
| sonnet | 40 | 40 | 0 | 0 | 0 | $0.0045 |
| opus | 40 | 33 | 6 | 1 | 0 | $0.0082 |
| haiku first | 40 | 40 | 0 | 0 | 0 | $0.0006 |
| learned | 40 | 40 | 0 | 0 | 0 | $0.0006 |

| right answers | code_trace | code_write | invoice_extract | log_find | schedule_reason | state_track | table_query | ticket_classify |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| haiku | 4/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 |
| sonnet | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 |
| opus | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 4/5 | 5/5 |
| haiku first | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 |
| learned | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 |

## Tasks chosen to be hard for small models

|  | tasks | right | right, extra text | wrong | gave up | cost per task |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| haiku | 30 | 22 | 0 | 4 | 4 | $0.0020 |
| sonnet | 30 | 30 | 0 | 0 | 0 | $0.0116 |
| opus | 30 | 26 | 4 | 0 | 0 | $0.0235 |
| haiku first | 30 | 29 | 0 | 0 | 1 | $0.0184 |
| learned | 30 | 26 | 0 | 1 | 3 | $0.0304 |

| right answers | cell_rule | letter_count | long_sum | packing | shortest_path |
| --- | ---: | ---: | ---: | ---: | ---: |
| haiku | 2/6 | 2/6 | 6/6 | 6/6 | 6/6 |
| sonnet | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| opus | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| haiku first | 6/6 | 5/6 | 6/6 | 6/6 | 6/6 |
| learned | 6/6 | 3/6 | 5/6 | 6/6 | 6/6 |
