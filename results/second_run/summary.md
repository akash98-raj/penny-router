# Results

Made by `python -m bench.report` from the files in this folder. App version 1ce4f0d0d197,
API cost $2.44.

## Whole jobs

|  | cost per job | vs Opus alone | items right | jobs fully right | median time |
| --- | ---: | ---: | ---: | ---: | ---: |
| penny, Opus in charge | $0.036 | -54% | 83/83 | 9/9 | 12 s |
| penny, Sonnet in charge | $0.035 | -56% | 83/83 | 9/9 | 12 s |
| Opus alone | $0.079 | +0% | 84/84 | 10/10 | 9 s |
| Sonnet alone | $0.044 | -44% | 84/84 | 10/10 | 10 s |
| Haiku alone | $0.003 | -96% | 82/84 | 8/10 | 12 s |

Average cost (lowest-highest) and items right:

|  | logs | orders | tickets | functions | question |
| --- | ---: | ---: | ---: | ---: | ---: |
| penny, Opus in charge | $0.063 (0.054-0.071), 16/16 | $0.038 (0.036-0.041), 28/28 | $0.026 (0.025-0.027), 32/32 | $0.036 (0.036-0.037), 6/6 | $0.019 (0.019-0.019), 1/1 |
| penny, Sonnet in charge | $0.098 (0.033-0.164), 16/16 | $0.028 (0.026-0.029), 28/28 | $0.016 (0.015-0.017), 32/32 | $0.022 (0.022-0.023), 6/6 | $0.010 (0.010-0.010), 1/1 |
| Opus alone | $0.189 (0.180-0.199), 16/16 | $0.104 (0.101-0.107), 28/28 | $0.065 (0.063-0.067), 32/32 | $0.024 (0.023-0.024), 6/6 | $0.011 (0.010-0.011), 2/2 |
| Sonnet alone | $0.108 (0.102-0.114), 16/16 | $0.056 (0.054-0.058), 28/28 | $0.036 (0.035-0.037), 32/32 | $0.014 (0.013-0.015), 6/6 | $0.006 (0.005-0.006), 2/2 |
| Haiku alone | $0.008 (0.007-0.009), 14/16 | $0.004 (0.004-0.004), 28/28 | $0.003 (0.002-0.003), 32/32 | $0.001 (0.001-0.001), 6/6 | $0.001 (0.001-0.001), 2/2 |

## Tasks chosen to be hard for small models

|  | tasks | right | right, extra text | wrong | gave up | cost per task |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| haiku | 15 | 9 | 0 | 3 | 3 | $0.0021 |
| sonnet | 15 | 13 | 0 | 2 | 0 | $0.0134 |
| learned | 15 | 14 | 0 | 0 | 1 | $0.0179 |

| right answers | cell_rule | letter_count | long_sum | packing | shortest_path |
| --- | ---: | ---: | ---: | ---: | ---: |
| haiku | 0/3 | 0/3 | 3/3 | 3/3 | 3/3 |
| sonnet | 3/3 | 1/3 | 3/3 | 3/3 | 3/3 |
| learned | 2/3 | 3/3 | 3/3 | 3/3 | 3/3 |
