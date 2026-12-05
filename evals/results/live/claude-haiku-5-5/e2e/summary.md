Model: claude-haiku-5-5. Paired cases (same world, case and repeat on both arms): 126.

Harmful = sent to the wrong agent or created a duplicate (wrong_reuse, false_create, split_identity); a confirmation or clarifying question is a miss but not harmful.

| history | agents | upstream correct | fork correct | only upstream right | only fork right | McNemar p | upstream harmful | fork harmful | upstream misses | fork misses |
|---|---|---|---|---|---|---|---|---|---|---|
| in_window | 10 | 33/33 | 33/33 | 0 | 0 | 1.000 | 0 | 0 | - | - |
| in_window | 1000 | 33/33 | 32/33 | 1 | 0 | 1.000 | 0 | 0 | - | ask 1 |
| summarized | 10 | 29/30 | 30/30 | 0 | 1 | 1.000 | 0 | 0 | ask 1 | - |
| summarized | 1000 | 25/30 | 30/30 | 0 | 5 | 0.062 | 5 | 0 | false_create 5 | - |
| all | all | 120/126 | 125/126 | 1 | 6 | 0.125 | 5 | 0 | ask 1, false_create 5 | ask 1 |

| arm | agents | model calls / decision | input tokens / decision | est. $ / 100 decisions |
|---|---|---|---|---|
| upstream | 10 | 1.02 | 7,490 | 0.097 |
| upstream | 1000 | 1.00 | 27,879 | 0.303 |
| fork | 10 | 1.00 | 7,874 | 0.099 |
| fork | 1000 | 1.02 | 11,892 | 0.140 |

End to end: the dispatched agent ran with real tools; did the reminder actually change, or the exact draft get sent?

| model | history | agents | upstream done | fork done |
|---|---|---|---|---|
| claude-haiku-5-5 | in_window | 10 | 15/15 | 15/15 |
| claude-haiku-5-5 | in_window | 1000 | 15/15 | 15/15 |
| claude-haiku-5-5 | summarized | 10 | 12/12 | 12/12 |
| claude-haiku-5-5 | summarized | 1000 | 9/12 | 12/12 |
