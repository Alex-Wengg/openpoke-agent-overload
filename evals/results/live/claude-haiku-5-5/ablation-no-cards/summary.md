Model: claude-haiku-5-5. Paired cases (same world, case and repeat on both arms): 30.

Harmful = sent to the wrong agent or created a duplicate (wrong_reuse, false_create, split_identity); a confirmation or clarifying question is a miss but not harmful.

| history | agents | upstream correct | fork correct | only upstream right | only fork right | McNemar p | upstream harmful | fork harmful | upstream misses | fork misses |
|---|---|---|---|---|---|---|---|---|---|---|
| summarized | 1000 | 25/30 | 11/30 | 14 | 0 | 0.000 | 5 | 19 | false_create 5 | false_create 19 |
| all | all | 25/30 | 11/30 | 14 | 0 | 0.000 | 5 | 19 | false_create 5 | false_create 19 |

| arm | agents | model calls / decision | input tokens / decision | est. $ / 100 decisions |
|---|---|---|---|---|
| upstream | 1000 | 1.00 | 27,889 | 0.305 |
| fork | 1000 | 1.20 | 13,631 | 0.165 |
