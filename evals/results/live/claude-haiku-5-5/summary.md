Model: claude-haiku-5-5. Paired cases (same world, case and repeat on both arms): 126.

| history | agents | upstream correct | fork correct | only upstream right | only fork right | McNemar p | upstream misses | fork misses |
|---|---|---|---|---|---|---|---|---|
| in_window | 10 | 33/33 | 33/33 | 0 | 0 | 1.000 | - | - |
| in_window | 1000 | 33/33 | 33/33 | 0 | 0 | 1.000 | - | - |
| summarized | 10 | 29/30 | 30/30 | 0 | 1 | 1.000 | ask 1 | - |
| summarized | 1000 | 25/30 | 30/30 | 0 | 5 | 0.062 | false_create 5 | - |
| all | all | 120/126 | 126/126 | 0 | 6 | 0.031 | ask 1, false_create 5 | - |

| arm | agents | model calls / decision | input tokens / decision | est. $ / 100 decisions |
|---|---|---|---|---|
| upstream | 10 | 1.02 | 7,490 | 0.097 |
| upstream | 1000 | 1.00 | 27,879 | 0.303 |
| fork | 10 | 1.00 | 7,973 | 0.100 |
| fork | 1000 | 1.00 | 11,794 | 0.139 |
