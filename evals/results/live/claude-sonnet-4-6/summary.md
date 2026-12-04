Model: claude-sonnet-4-6. Paired cases (same world, case and repeat on both arms): 30.

| history | agents | upstream correct | fork correct | only upstream right | only fork right | McNemar p | upstream misses | fork misses |
|---|---|---|---|---|---|---|---|---|
| summarized | 1000 | 26/30 | 29/30 | 0 | 3 | 0.250 | ask 3, wrong_reuse 1 | ask 1 |
| all | all | 26/30 | 29/30 | 0 | 3 | 0.250 | ask 3, wrong_reuse 1 | ask 1 |

| arm | agents | model calls / decision | input tokens / decision | est. $ / 100 decisions |
|---|---|---|---|---|
| upstream | 1000 | 1.73 | 35,564 | 10.912 |
| fork | 1000 | 1.43 | 13,084 | 4.138 |
