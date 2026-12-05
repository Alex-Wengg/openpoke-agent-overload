Model: claude-haiku-5-5. Paired cases (same world, case and repeat on both arms): 40.

Harmful = sent to the wrong agent or created a duplicate (wrong_reuse, false_create, split_identity); a confirmation or clarifying question is a miss but not harmful.

| history | agents | upstream correct | fork correct | only upstream right | only fork right | McNemar p | upstream harmful | fork harmful | upstream misses | fork misses |
|---|---|---|---|---|---|---|---|---|---|---|
| in_window | 10 | 10/10 | 10/10 | 0 | 0 | 1.000 | 0 | 0 | - | - |
| in_window | 1000 | 10/10 | 10/10 | 0 | 0 | 1.000 | 0 | 0 | - | - |
| summarized | 10 | 10/10 | 10/10 | 0 | 0 | 1.000 | 0 | 0 | - | - |
| summarized | 1000 | 10/10 | 10/10 | 0 | 0 | 1.000 | 0 | 0 | - | - |
| all | all | 40/40 | 40/40 | 0 | 0 | 1.000 | 0 | 0 | - | - |

| arm | agents | model calls / decision | input tokens / decision | est. $ / 100 decisions |
|---|---|---|---|---|
| upstream | 10 | 1.00 | 7,359 | 0.097 |
| upstream | 1000 | 1.00 | 27,879 | 0.302 |
| fork | 10 | 1.00 | 7,873 | 0.098 |
| fork | 1000 | 1.00 | 11,706 | 0.138 |

End to end: the dispatched agent ran with real tools; did the reminder actually change, or the exact draft get sent?

| model | history | agents | upstream done | fork done |
|---|---|---|---|---|
| claude-haiku-5-5 | in_window | 10 | 4/4 | 4/4 |
| claude-haiku-5-5 | in_window | 1000 | 4/4 | 4/4 |
| claude-haiku-5-5 | summarized | 10 | 4/4 | 4/4 |
| claude-haiku-5-5 | summarized | 1000 | 4/4 | 4/4 |
