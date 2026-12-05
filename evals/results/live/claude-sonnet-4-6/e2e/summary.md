Model: claude-sonnet-4-6. Paired cases (same world, case and repeat on both arms): 30.

Harmful = sent to the wrong agent or created a duplicate (wrong_reuse, false_create, split_identity); a confirmation or clarifying question is a miss but not harmful.

| history | agents | upstream correct | fork correct | only upstream right | only fork right | McNemar p | upstream harmful | fork harmful | upstream misses | fork misses |
|---|---|---|---|---|---|---|---|---|---|---|
| summarized | 1000 | 26/30 | 29/30 | 0 | 3 | 0.250 | 1 | 0 | ask 3, wrong_reuse 1 | ask 1 |
| all | all | 26/30 | 29/30 | 0 | 3 | 0.250 | 1 | 0 | ask 3, wrong_reuse 1 | ask 1 |

| arm | agents | model calls / decision | input tokens / decision | est. $ / 100 decisions |
|---|---|---|---|---|
| upstream | 1000 | 1.73 | 35,564 | 10.912 |
| fork | 1000 | 1.53 | 13,890 | 4.392 |

End to end: the dispatched agent ran with real tools; did the reminder actually change, or the exact draft get sent?

| model | history | agents | upstream done | fork done |
|---|---|---|---|---|
| claude-sonnet-4-6 | summarized | 1000 | 10/12 | 12/12 |
