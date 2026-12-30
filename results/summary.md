# Results

Made by `python -m bench.report` from the files in this folder. App version 172deb085289,
API cost $1.00.

## Whole jobs

|  | cost per job | vs Opus alone | items right | jobs fully right | median time |
| --- | ---: | ---: | ---: | ---: | ---: |
| penny, Opus in charge | $0.036 | -56% | 42/42 | 5/5 | 15 s |
| penny, Sonnet in charge | $0.021 | -74% | 42/42 | 5/5 | 13 s |
| Opus alone | $0.083 | +0% | 42/42 | 5/5 | 9 s |
| Sonnet alone | $0.048 | -42% | 42/42 | 5/5 | 10 s |
| Haiku alone | $0.003 | -96% | 41/42 | 4/5 | 13 s |
| fixed script, Haiku twice | $0.009 | -89% | 42/42 | 5/5 | 8 s |

Average cost, range if run more than once, and items right:

|  | logs | orders | tickets | functions | question |
| --- | ---: | ---: | ---: | ---: | ---: |
| penny, Opus in charge | $0.055, 8/8 | $0.034, 14/14 | $0.035, 16/16 | $0.037, 3/3 | $0.020, 1/1 |
| penny, Sonnet in charge | $0.034, 8/8 | $0.021, 14/14 | $0.021, 16/16 | $0.021, 3/3 | $0.010, 1/1 |
| Opus alone | $0.202, 8/8 | $0.107, 14/14 | $0.066, 16/16 | $0.028, 3/3 | $0.010, 1/1 |
| Sonnet alone | $0.124, 8/8 | $0.056, 14/14 | $0.037, 16/16 | $0.015, 3/3 | $0.006, 1/1 |
| Haiku alone | $0.008, 8/8 | $0.004, 13/14 | $0.003, 16/16 | $0.001, 3/3 | $0.000, 1/1 |
| fixed script, Haiku twice | $0.022, 8/8 | $0.016, 14/14 | $0.005, 16/16 | $0.001, 3/3 | $0.001, 1/1 |
