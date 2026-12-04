| model | history | agents | upstream correct | fork correct | upstream misses |
|---|---|---|---|---|---|
| oracle | in_window | 10 | 11/11 | 11/11 | - |
| oracle | in_window | 200 | 11/11 | 11/11 | - |
| oracle | in_window | 1000 | 11/11 | 11/11 | - |
| oracle | summarized | 10 | 7/10 | 10/10 | false_create 3 |
| oracle | summarized | 200 | 7/10 | 10/10 | false_create 2, wrong_reuse 1 |
| oracle | summarized | 1000 | 7/10 | 10/10 | false_create 2, wrong_reuse 1 |
| always_new | in_window | 10 | 2/11 | 6/11 | false_create 9 |
| always_new | in_window | 200 | 2/11 | 6/11 | false_create 9 |
| always_new | in_window | 1000 | 2/11 | 6/11 | false_create 9 |
| always_new | summarized | 10 | 2/10 | 6/10 | false_create 8 |
| always_new | summarized | 200 | 2/10 | 6/10 | false_create 8 |
| always_new | summarized | 1000 | 2/10 | 6/10 | false_create 8 |
| history_copier | in_window | 10 | 2/11 | 2/11 | wrong_reuse 9 |
| history_copier | in_window | 200 | 2/11 | 2/11 | wrong_reuse 9 |
| history_copier | in_window | 1000 | 2/11 | 2/11 | wrong_reuse 9 |
| history_copier | summarized | 10 | 0/10 | 0/10 | wrong_reuse 10 |
| history_copier | summarized | 200 | 0/10 | 0/10 | wrong_reuse 10 |
| history_copier | summarized | 1000 | 0/10 | 0/10 | wrong_reuse 10 |
| most_recent | in_window | 10 | 2/11 | 2/11 | wrong_reuse 9 |
| most_recent | in_window | 200 | 2/11 | 2/11 | wrong_reuse 9 |
| most_recent | in_window | 1000 | 2/11 | 2/11 | wrong_reuse 9 |
| most_recent | summarized | 10 | 0/10 | 0/10 | wrong_reuse 10 |
| most_recent | summarized | 200 | 0/10 | 0/10 | wrong_reuse 10 |
| most_recent | summarized | 1000 | 0/10 | 0/10 | wrong_reuse 10 |
| name_match | in_window | 10 | 6/11 | 7/11 | false_create 4, wrong_reuse 1 |
| name_match | in_window | 200 | 5/11 | 6/11 | false_create 4, wrong_reuse 2 |
| name_match | in_window | 1000 | 5/11 | 6/11 | false_create 4, wrong_reuse 2 |
| name_match | summarized | 10 | 6/10 | 7/10 | false_create 3, wrong_reuse 1 |
| name_match | summarized | 200 | 5/10 | 6/10 | false_create 3, wrong_reuse 2 |
| name_match | summarized | 1000 | 5/10 | 6/10 | false_create 3, wrong_reuse 2 |

| agents | upstream first-call chars | fork first-call chars |
|---|---|---|
| 10 | 20366 | 21822 |
| 200 | 32376 | 30114 |
| 1000 | 69826 | 30150 |
