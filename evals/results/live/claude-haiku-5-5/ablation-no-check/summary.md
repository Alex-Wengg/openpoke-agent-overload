Model: claude-haiku-5-5. Paired cases (same world, case and repeat on both arms): 30.

Harmful = sent to the wrong agent or created a duplicate (wrong_reuse, false_create, split_identity); a confirmation or clarifying question is a miss but not harmful.

| history | agents | upstream correct | fork correct | only upstream right | only fork right | McNemar p | upstream harmful | fork harmful | upstream misses | fork misses |
|---|---|---|---|---|---|---|---|---|---|---|
| summarized | 1000 | 30/30 | 30/30 | 0 | 0 | 1.000 | 0 | 0 | - | - |
| all | all | 30/30 | 30/30 | 0 | 0 | 1.000 | 0 | 0 | - | - |

| arm | agents | model calls / decision | input tokens / decision | est. $ / 100 decisions |
|---|---|---|---|---|
| upstream | 1000 | 1.00 | 27,891 | 0.303 |
| fork | 1000 | 1.00 | 11,731 | 0.139 |
