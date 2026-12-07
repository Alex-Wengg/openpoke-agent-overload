| model | history | agents | upstream correct | fork correct | upstream misses |
|---|---|---|---|---|---|
| oracle | in_window | 10 | 33/33 | 33/33 | - |
| oracle | in_window | 200 | 33/33 | 33/33 | - |
| oracle | in_window | 1000 | 33/33 | 33/33 | - |
| oracle | summarized | 10 | 21/30 | 30/30 | false_create 9 |
| oracle | summarized | 200 | 21/30 | 30/30 | false_create 6, wrong_reuse 3 |
| oracle | summarized | 1000 | 21/30 | 30/30 | false_create 6, wrong_reuse 3 |
| name_match | in_window | 10 | 16/33 | 19/33 | false_create 13, wrong_reuse 4 |
| name_match | in_window | 200 | 12/33 | 15/33 | false_create 10, wrong_reuse 11 |
| name_match | in_window | 1000 | 12/33 | 15/33 | false_create 10, wrong_reuse 11 |
| name_match | summarized | 10 | 16/30 | 19/30 | false_create 10, wrong_reuse 4 |
| name_match | summarized | 200 | 14/30 | 18/30 | false_create 7, wrong_reuse 9 |
| name_match | summarized | 1000 | 14/30 | 18/30 | false_create 7, wrong_reuse 9 |

| agents | upstream first-call chars | fork first-call chars |
|---|---|---|
| 10 | 20367 | 21728 |
| 200 | 32377 | 30042 |
| 1000 | 69827 | 30134 |
