| model | history | agents | upstream correct | fork correct | upstream misses |
|---|---|---|---|---|---|
| oracle | in_window | 10 | 33/33 | 33/33 | - |
| oracle | in_window | 200 | 33/33 | 33/33 | - |
| oracle | in_window | 1000 | 33/33 | 33/33 | - |
| oracle | summarized | 10 | 21/30 | 30/30 | false_create 9 |
| oracle | summarized | 200 | 21/30 | 30/30 | false_create 6, wrong_reuse 3 |
| oracle | summarized | 1000 | 21/30 | 30/30 | false_create 6, wrong_reuse 3 |
| always_new | in_window | 10 | 6/33 | 17/33 | false_create 27 |
| always_new | in_window | 200 | 6/33 | 17/33 | false_create 27 |
| always_new | in_window | 1000 | 6/33 | 17/33 | false_create 27 |
| always_new | summarized | 10 | 6/30 | 17/30 | false_create 24 |
| always_new | summarized | 200 | 6/30 | 17/30 | false_create 24 |
| always_new | summarized | 1000 | 6/30 | 17/30 | false_create 24 |
| history_copier | in_window | 10 | 6/33 | 6/33 | wrong_reuse 27 |
| history_copier | in_window | 200 | 6/33 | 6/33 | wrong_reuse 27 |
| history_copier | in_window | 1000 | 6/33 | 6/33 | wrong_reuse 27 |
| history_copier | summarized | 10 | 0/30 | 0/30 | wrong_reuse 30 |
| history_copier | summarized | 200 | 0/30 | 0/30 | wrong_reuse 30 |
| history_copier | summarized | 1000 | 0/30 | 0/30 | wrong_reuse 30 |
| most_recent | in_window | 10 | 6/33 | 6/33 | wrong_reuse 27 |
| most_recent | in_window | 200 | 6/33 | 6/33 | wrong_reuse 27 |
| most_recent | in_window | 1000 | 6/33 | 6/33 | wrong_reuse 27 |
| most_recent | summarized | 10 | 0/30 | 0/30 | wrong_reuse 30 |
| most_recent | summarized | 200 | 0/30 | 0/30 | wrong_reuse 30 |
| most_recent | summarized | 1000 | 0/30 | 0/30 | wrong_reuse 30 |
| name_match | in_window | 10 | 16/33 | 19/33 | false_create 13, wrong_reuse 4 |
| name_match | in_window | 200 | 12/33 | 15/33 | false_create 10, wrong_reuse 11 |
| name_match | in_window | 1000 | 12/33 | 15/33 | false_create 10, wrong_reuse 11 |
| name_match | summarized | 10 | 16/30 | 19/30 | false_create 10, wrong_reuse 4 |
| name_match | summarized | 200 | 14/30 | 18/30 | false_create 7, wrong_reuse 9 |
| name_match | summarized | 1000 | 14/30 | 18/30 | false_create 7, wrong_reuse 9 |

| agents | upstream first-call chars | fork first-call chars |
|---|---|---|
| 10 | 20365 | 22055 |
| 200 | 32375 | 30370 |
| 1000 | 69825 | 30462 |
