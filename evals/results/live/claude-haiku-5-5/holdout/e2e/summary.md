Model: claude-haiku-5-5. Paired cases (same world, case and repeat on both arms): 40.

Harmful = sent to the wrong agent or created a duplicate (wrong_reuse, false_create, split_identity); a confirmation or clarifying question is a miss but not harmful.

| history | agents | upstream correct | fork correct | only upstream right | only fork right | McNemar p | upstream harmful | fork harmful | upstream misses | fork misses |
|---|---|---|---|---|---|---|---|---|---|---|
| in_window | 10 | 10/10 | 10/10 | 0 | 0 | 1.000 | 0 | 0 | - | - |
| in_window | 1000 | 9/10 | 10/10 | 0 | 1 | 1.000 | 1 | 0 | false_create 1 | - |
| summarized | 10 | 10/10 | 10/10 | 0 | 0 | 1.000 | 0 | 0 | - | - |
| summarized | 1000 | 9/10 | 10/10 | 0 | 1 | 1.000 | 1 | 0 | false_create 1 | - |
| all | all | 38/40 | 40/40 | 0 | 2 | 0.500 | 2 | 0 | false_create 2 | - |

| arm | agents | model calls / decision | input tokens / decision | est. $ / 100 decisions |
|---|---|---|---|---|
| upstream | 10 | 1.00 | 7,362 | 0.095 |
| upstream | 1000 | 1.00 | 27,882 | 0.304 |
| fork | 10 | 1.00 | 7,860 | 0.099 |
| fork | 1000 | 1.00 | 11,692 | 0.138 |

End to end: the dispatched agent ran with real tools; did the reminder actually change, or the exact draft get sent?

| model | history | agents | upstream done | fork done |
|---|---|---|---|---|
| claude-haiku-5-5 | in_window | 10 | 4/4 | 4/4 |
| claude-haiku-5-5 | in_window | 1000 | 4/4 | 4/4 |
| claude-haiku-5-5 | summarized | 10 | 4/4 | 4/4 |
| claude-haiku-5-5 | summarized | 1000 | 4/4 | 4/4 |
