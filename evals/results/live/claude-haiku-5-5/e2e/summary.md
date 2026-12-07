Model: claude-haiku-5-5. Paired cases (same world, case and repeat on both arms): 126.

Harmful = sent to the wrong agent or created a duplicate (wrong_reuse, false_create, split_identity); a confirmation or clarifying question is a miss but not harmful.

| history | agents | upstream correct | fork correct | only upstream right | only fork right | McNemar p | upstream harmful | fork harmful | upstream misses | fork misses |
|---|---|---|---|---|---|---|---|---|---|---|
| in_window | 10 | 33/33 | 33/33 | 0 | 0 | 1.000 | 0 | 0 | - | - |
| in_window | 1000 | 32/33 | 33/33 | 0 | 1 | 1.000 | 0 | 0 | ask 1 | - |
| summarized | 10 | 28/30 | 30/30 | 0 | 2 | 0.500 | 0 | 0 | ask 2 | - |
| summarized | 1000 | 30/30 | 30/30 | 0 | 0 | 1.000 | 0 | 0 | - | - |
| all | all | 123/126 | 126/126 | 0 | 3 | 0.250 | 0 | 0 | ask 3 | - |

| arm | agents | model calls / decision | input tokens / decision | est. $ / 100 decisions |
|---|---|---|---|---|
| upstream | 10 | 1.03 | 7,633 | 0.098 |
| upstream | 1000 | 1.02 | 28,342 | 0.307 |
| fork | 10 | 1.00 | 7,860 | 0.099 |
| fork | 1000 | 1.00 | 11,680 | 0.138 |

End to end: the dispatched agent ran with real tools; did the reminder actually change, or the exact draft get sent?

| model | history | agents | upstream done | fork done |
|---|---|---|---|---|
| claude-haiku-5-5 | in_window | 10 | 15/15 | 15/15 |
| claude-haiku-5-5 | in_window | 1000 | 15/15 | 15/15 |
| claude-haiku-5-5 | summarized | 10 | 12/12 | 12/12 |
| claude-haiku-5-5 | summarized | 1000 | 12/12 | 12/12 |
