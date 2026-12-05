# Repository Coverage

[Full report](https://htmlpreview.github.io/?https://github.com/fayers-ai/prompts/blob/python-coverage-comment-action-data/htmlcov/index.html)

| Name                                                                     |    Stmts |     Miss |   Cover |   Missing |
|------------------------------------------------------------------------- | -------: | -------: | ------: | --------: |
| src/llm\_prompts/\_\_init\_\_.py                                         |        0 |        0 |    100% |           |
| src/llm\_prompts/afk.py                                                  |       34 |        6 |     82% |28-29, 40-41, 43-44 |
| src/llm\_prompts/agent\_levels.py                                        |        6 |        0 |    100% |           |
| src/llm\_prompts/auto\_update.py                                         |      173 |        7 |     96% |36, 161-164, 234-236 |
| src/llm\_prompts/benchmark/\_\_init\_\_.py                               |        1 |        0 |    100% |           |
| src/llm\_prompts/benchmark/agents/\_\_init\_\_.py                        |       18 |        2 |     89% |    25, 31 |
| src/llm\_prompts/benchmark/agents/adapter.py                             |       43 |        0 |    100% |           |
| src/llm\_prompts/benchmark/agents/claude.py                              |      187 |        3 |     98% |76, 178-179 |
| src/llm\_prompts/benchmark/agents/files.py                               |       53 |        1 |     98% |        32 |
| src/llm\_prompts/benchmark/agents/pi.py                                  |      279 |        2 |     99% |  330, 389 |
| src/llm\_prompts/benchmark/cell/\_\_init\_\_.py                          |        0 |        0 |    100% |           |
| src/llm\_prompts/benchmark/cell/audit.py                                 |      102 |        2 |     98% |     80-81 |
| src/llm\_prompts/benchmark/cell/env.py                                   |       27 |        0 |    100% |           |
| src/llm\_prompts/benchmark/cell/home\_dirs.py                            |       81 |        6 |     93% |60-63, 95, 105 |
| src/llm\_prompts/benchmark/cell/memory.py                                |      123 |        3 |     98% |   151-153 |
| src/llm\_prompts/benchmark/cell/prepare.py                               |      119 |        4 |     97% |     82-85 |
| src/llm\_prompts/benchmark/cell/shared.py                                |       94 |        5 |     95% |64-65, 128-130 |
| src/llm\_prompts/benchmark/cell/variants.py                              |      273 |       14 |     95% |63-64, 177, 203-204, 233, 387-388, 432, 469-472, 474 |
| src/llm\_prompts/benchmark/command.py                                    |      236 |        1 |     99% |        89 |
| src/llm\_prompts/benchmark/fail\_fast.py                                 |       54 |        0 |    100% |           |
| src/llm\_prompts/benchmark/guard/\_\_init\_\_.py                         |        0 |        0 |    100% |           |
| src/llm\_prompts/benchmark/guard/claude.py                               |       26 |        1 |     96% |        64 |
| src/llm\_prompts/benchmark/guard/user.py                                 |       55 |        1 |     98% |       107 |
| src/llm\_prompts/benchmark/live\_view.py                                 |      114 |        1 |     99% |       176 |
| src/llm\_prompts/benchmark/paths.py                                      |       62 |        2 |     97% |    29, 84 |
| src/llm\_prompts/benchmark/report/\_\_init\_\_.py                        |        0 |        0 |    100% |           |
| src/llm\_prompts/benchmark/report/compare.py                             |      406 |        3 |     99% |147, 382, 803 |
| src/llm\_prompts/benchmark/report/fork\_cost.py                          |       71 |        1 |     99% |       123 |
| src/llm\_prompts/benchmark/report/render.py                              |      102 |        0 |    100% |           |
| src/llm\_prompts/benchmark/report/terminal.py                            |       49 |        1 |     98% |       145 |
| src/llm\_prompts/benchmark/reuse.py                                      |       69 |        0 |    100% |           |
| src/llm\_prompts/benchmark/runner/\_\_init\_\_.py                        |        0 |        0 |    100% |           |
| src/llm\_prompts/benchmark/runner/events.py                              |       77 |        1 |     99% |        52 |
| src/llm\_prompts/benchmark/runner/process.py                             |      119 |        3 |     97% |117-118, 134 |
| src/llm\_prompts/benchmark/runner/sandbox.py                             |       61 |        2 |     97% |     47-48 |
| src/llm\_prompts/benchmark/saved.py                                      |       35 |        0 |    100% |           |
| src/llm\_prompts/benchmark/scenarios/\_\_init\_\_.py                     |        0 |        0 |    100% |           |
| src/llm\_prompts/benchmark/scenarios/checks/\_\_init\_\_.py              |      163 |        1 |     99% |       132 |
| src/llm\_prompts/benchmark/scenarios/checks/context.py                   |       44 |        1 |     98% |        92 |
| src/llm\_prompts/benchmark/scenarios/checks/judge.py                     |       93 |        0 |    100% |           |
| src/llm\_prompts/benchmark/scenarios/loader.py                           |      150 |        0 |    100% |           |
| src/llm\_prompts/benchmark/scheduler.py                                  |      354 |        6 |     98% |540, 547, 641, 643, 658, 685 |
| src/llm\_prompts/benchmark/transient.py                                  |       44 |        0 |    100% |           |
| src/llm\_prompts/benchmark/types.py                                      |      243 |        0 |    100% |           |
| src/llm\_prompts/claude\_models.py                                       |       23 |        0 |    100% |           |
| src/llm\_prompts/cli.py                                                  |     1030 |       60 |     94% |126-127, 153-154, 161-174, 282-283, 307, 719, 722, 764, 789, 795, 834, 842, 881, 1033, 1257-1259, 1272-1275, 1363-1372, 2032-2034, 2037-2043, 2055-2057, 2068-2074, 2084, 2089, 2101, 2336-2337, 2342 |
| src/llm\_prompts/clones.py                                               |      247 |       11 |     96% |74, 92-93, 166, 168, 199-200, 210, 315-317 |
| src/llm\_prompts/collection\_size.py                                     |      125 |        3 |     98% |282-283, 487 |
| src/llm\_prompts/colors.py                                               |        6 |        0 |    100% |           |
| src/llm\_prompts/config\_edit.py                                         |       65 |        3 |     95% | 50-51, 82 |
| src/llm\_prompts/config\_file.py                                         |       12 |        0 |    100% |           |
| src/llm\_prompts/console.py                                              |       18 |        1 |     94% |        48 |
| src/llm\_prompts/contribute.py                                           |     1676 |       67 |     96% |135, 279-280, 307-308, 508-509, 736, 902-904, 927, 1151, 1154, 1211, 1222, 1332-1333, 1389, 1493, 1539-1540, 1553, 1985, 1993, 1995, 2005-2006, 2048-2049, 2248-2249, 2270, 2286-2287, 2296-2297, 2316, 2327-2328, 2399, 2622-2627, 2631, 2669-2675, 2798, 2844-2845, 2879, 2922, 3004, 3063-3085, 3198, 3343 |
| src/llm\_prompts/exit\_reason.py                                         |        9 |        0 |    100% |           |
| src/llm\_prompts/extension\_factories.py                                 |       12 |        0 |    100% |           |
| src/llm\_prompts/fork\_limits.py                                         |        9 |        0 |    100% |           |
| src/llm\_prompts/git\_snapshot.py                                        |      158 |        7 |     96% |123, 167, 200, 213, 217, 231, 296 |
| src/llm\_prompts/github\_api.py                                          |      134 |        5 |     96% |87, 269-270, 277-281 |
| src/llm\_prompts/guards/\_\_init\_\_.py                                  |        0 |        0 |    100% |           |
| src/llm\_prompts/guards/artifact\_text.py                                |       70 |        2 |     97% |     74-75 |
| src/llm\_prompts/guards/commit\_guard.py                                 |      588 |        9 |     98% |283, 387, 557, 830, 877, 983, 1032, 1043, 1203 |
| src/llm\_prompts/guards/full\_read.py                                    |      127 |        4 |     97% |152-153, 197, 216 |
| src/llm\_prompts/guards/gate.py                                          |        5 |        0 |    100% |           |
| src/llm\_prompts/guards/git\_directory.py                                |       47 |        2 |     96% |    78, 86 |
| src/llm\_prompts/guards/options.py                                       |       37 |        1 |     97% |        37 |
| src/llm\_prompts/guards/quality\_eslint.py                               |       24 |        2 |     92% |     38-39 |
| src/llm\_prompts/guards/quality\_files.py                                |       51 |        0 |    100% |           |
| src/llm\_prompts/guards/quality\_gate.py                                 |       21 |        1 |     95% |        40 |
| src/llm\_prompts/guards/quality\_limits.py                               |      105 |        4 |     96% |35-36, 43, 195 |
| src/llm\_prompts/guards/quality\_notes.py                                |       21 |        2 |     90% |    24, 45 |
| src/llm\_prompts/guards/quality\_ruff.py                                 |       60 |        3 |     95% | 46-47, 73 |
| src/llm\_prompts/guards/quality\_scope.py                                |       36 |        2 |     94% |     24-25 |
| src/llm\_prompts/guards/receipts.py                                      |      118 |        5 |     96% |76, 84, 98, 177-178 |
| src/llm\_prompts/guards/review\_limit.py                                 |       88 |        8 |     91% |53-54, 123-124, 158, 196, 204-205 |
| src/llm\_prompts/guards/shell/\_\_init\_\_.py                            |        0 |        0 |    100% |           |
| src/llm\_prompts/guards/shell/nodes.py                                   |       33 |        0 |    100% |           |
| src/llm\_prompts/guards/shell\_rules.py                                  |      148 |        7 |     95% |133, 189, 199-200, 221-222, 266 |
| src/llm\_prompts/handoff\_block.py                                       |       13 |        1 |     92% |        20 |
| src/llm\_prompts/home.py                                                 |       64 |        5 |     92% |120-121, 133-134, 149 |
| src/llm\_prompts/hooks.py                                                |      434 |       29 |     93% |80-81, 87-89, 138, 243, 256-257, 509, 512-513, 541-542, 567-569, 647, 686-687, 712, 720, 728-729, 804-805, 831-833 |
| src/llm\_prompts/install.py                                              |     2564 |      128 |     95% |213, 590, 699, 709, 713-714, 1106, 1269-1271, 1323, 1326-1328, 1343, 1369, 1371, 1427-1428, 1604, 1613-1615, 1689, 1701, 1713, 1878-1880, 1991, 2006-2007, 2135, 2378-2379, 2447-2449, 2491, 2578-2580, 2882, 3019, 3078, 3434-3436, 3520, 3523, 3673-3688, 3698-3702, 3721-3728, 3781, 3878, 3890-3897, 3902, 3912, 3964-3968, 4043-4044, 4046-4047, 4099, 4103, 4240, 4483, 4522-4523, 4728, 4778, 4932-4945, 4958-4960, 5164, 5169, 5314-5316, 5348, 5499, 5561, 5570, 5590-5591, 5793, 5864, 5866, 6304, 6308, 6324 |
| src/llm\_prompts/jsonfile.py                                             |       23 |        0 |    100% |           |
| src/llm\_prompts/main\_sync.py                                           |      661 |       24 |     96% |244, 302-303, 315, 447-448, 533, 675-676, 823, 906, 933-934, 1090, 1171, 1190-1191, 1209, 1226, 1239, 1243, 1279, 1344, 1410 |
| src/llm\_prompts/manifest.py                                             |      117 |        1 |     99% |        85 |
| src/llm\_prompts/mcp.py                                                  |       85 |        1 |     99% |        91 |
| src/llm\_prompts/network.py                                              |       41 |        0 |    100% |           |
| src/llm\_prompts/overlay\_merge.py                                       |       52 |        2 |     96% |   71, 109 |
| src/llm\_prompts/pi\_models.py                                           |       23 |        5 |     78% |15-16, 43-44, 46 |
| src/llm\_prompts/plugins.py                                              |      198 |       14 |     93% |48, 135-136, 140-141, 165-169, 185, 215, 244, 302, 312, 420, 476 |
| src/llm\_prompts/pr.py                                                   |      149 |        9 |     94% |112-128, 155, 311-312 |
| src/llm\_prompts/prompt\_lint.py                                         |       91 |        0 |    100% |           |
| src/llm\_prompts/prompts/shared/skills/eagle-vision/focus.py             |      689 |       10 |     99% |108, 159, 271, 676, 690, 1214-1217, 1311 |
| src/llm\_prompts/prompts/shared/skills/git-usage/check\_repos.py         |       67 |       12 |     82% |41-42, 44, 63, 73-75, 95-96, 124-125, 159 |
| src/llm\_prompts/prompts/shared/skills/git-usage/inspect\_range.py       |       57 |        3 |     95% |59-60, 106 |
| src/llm\_prompts/prompts/shared/skills/git-usage/rewrite\_range.py       |       90 |        3 |     97% |61, 64, 201 |
| src/llm\_prompts/prompts/shared/skills/pr-review/filter\_findings.py     |       75 |        3 |     96% |45-46, 104 |
| src/llm\_prompts/prompts/shared/skills/retrospective/extract\_signals.py |      361 |       29 |     92% |114, 125, 133, 137, 139, 148, 150, 171, 230-231, 240, 242, 304-313, 322-323, 413, 444, 455, 458, 467, 552, 570-571, 667, 683-684, 728, 752 |
| src/llm\_prompts/prompts/shared/skills/session-start/checklist.py        |       51 |        1 |     98% |        98 |
| src/llm\_prompts/prompts/shared/skills/tidy-code/check\_reduction.py     |       42 |        1 |     98% |        97 |
| src/llm\_prompts/prompts/shared/skills/todos/find\_todos.py              |       44 |        7 |     84% |96-98, 103-105, 109 |
| src/llm\_prompts/python\_argv.py                                         |        5 |        0 |    100% |           |
| src/llm\_prompts/remedies.py                                             |        8 |        0 |    100% |           |
| src/llm\_prompts/removed\_agents\_notice.py                              |       14 |        0 |    100% |           |
| src/llm\_prompts/render\_template.py                                     |      207 |       14 |     93% |153, 513-514, 523-540, 552-556, 560 |
| src/llm\_prompts/repos.py                                                |       17 |        0 |    100% |           |
| src/llm\_prompts/services.py                                             |       13 |        0 |    100% |           |
| src/llm\_prompts/settings.py                                             |      100 |        1 |     99% |       240 |
| src/llm\_prompts/settings\_app.py                                        |      588 |       39 |     93% |82, 94, 118, 136, 165, 193, 225, 230-231, 261, 265, 280-283, 293-294, 543-545, 613, 669, 732, 765, 772-773, 785, 793, 796, 810, 832-836, 840, 843, 866, 876-877 |
| src/llm\_prompts/setup.py                                                |      580 |       22 |     96% |201, 326, 329, 350-351, 397-398, 642-643, 787-788, 918-919, 944-945, 1164-1167, 1218-1219, 1223 |
| src/llm\_prompts/size\_guard.py                                          |      484 |       10 |     98% |468-469, 692-694, 729, 751, 755-757 |
| src/llm\_prompts/size\_limits.py                                         |       68 |        1 |     99% |       156 |
| src/llm\_prompts/size\_report.py                                         |      207 |        2 |     99% |  207, 209 |
| src/llm\_prompts/skill\_injection.py                                     |       37 |        2 |     95% |    32, 37 |
| src/llm\_prompts/skill\_owner.py                                         |       24 |        0 |    100% |           |
| src/llm\_prompts/squash\_subject.py                                      |        6 |        0 |    100% |           |
| src/llm\_prompts/telemetry.py                                            |      202 |        2 |     99% |   503-504 |
| src/llm\_prompts/telemetry\_core.py                                      |      335 |       13 |     96% |78-79, 87-88, 227, 308-309, 496-497, 535-537, 619 |
| src/llm\_prompts/tool\_paths.py                                          |       26 |        0 |    100% |           |
| src/llm\_prompts/tool\_settings.py                                       |      183 |        4 |     98% |99, 104, 155, 225 |
| src/llm\_prompts/watch/\_\_init\_\_.py                                   |        0 |        0 |    100% |           |
| src/llm\_prompts/watch/core/\_\_init\_\_.py                              |        0 |        0 |    100% |           |
| src/llm\_prompts/watch/core/condition.py                                 |       50 |        3 |     94% | 61, 88-89 |
| src/llm\_prompts/watch/core/registry.py                                  |       14 |        0 |    100% |           |
| src/llm\_prompts/watch/core/runner.py                                    |       91 |        1 |     99% |       100 |
| src/llm\_prompts/watch/core/source.py                                    |       29 |        0 |    100% |           |
| src/llm\_prompts/watch/core/store.py                                     |       61 |        1 |     98% |        43 |
| src/llm\_prompts/watch/sources/\_\_init\_\_.py                           |        0 |        0 |    100% |           |
| src/llm\_prompts/watch/sources/command.py                                |       36 |        1 |     97% |        55 |
| src/llm\_prompts/watch/sources/github\_issue.py                          |       77 |        3 |     96% |34, 138, 140 |
| src/llm\_prompts/watch/sources/github\_pr.py                             |      180 |        4 |     98% |85, 144, 233, 235 |
| src/llm\_prompts/watch/sources/github\_triage.py                         |      108 |        6 |     94% |137, 165, 242, 253-254, 256 |
| src/llm\_prompts/watch/sources/rest.py                                   |       90 |        3 |     97% | 60-61, 83 |
| src/llm\_prompts/worktrees.py                                            |       90 |        3 |     97% |121, 150-151 |
| tests/benchmark/\_\_init\_\_.py                                          |        0 |        0 |    100% |           |
| tests/benchmark/conftest.py                                              |      192 |        0 |    100% |           |
| tests/benchmark/test\_bench\_agents.py                                   |       72 |        0 |    100% |           |
| tests/benchmark/test\_bench\_audit.py                                    |       81 |        0 |    100% |           |
| tests/benchmark/test\_bench\_cell.py                                     |      249 |        4 |     98% |218, 342, 347, 459 |
| tests/benchmark/test\_bench\_check\_sandbox.py                           |       59 |        0 |    100% |           |
| tests/benchmark/test\_bench\_checks.py                                   |      212 |        0 |    100% |           |
| tests/benchmark/test\_bench\_command.py                                  |      491 |        2 |     99% |   54, 806 |
| tests/benchmark/test\_bench\_e2e.py                                      |       56 |       32 |     43% |38-40, 51-57, 61, 69-115 |
| tests/benchmark/test\_bench\_env.py                                      |       62 |        0 |    100% |           |
| tests/benchmark/test\_bench\_fail\_fast.py                               |       42 |        0 |    100% |           |
| tests/benchmark/test\_bench\_fork\_cost.py                               |       34 |        0 |    100% |           |
| tests/benchmark/test\_bench\_fork\_mode.py                               |       39 |        0 |    100% |           |
| tests/benchmark/test\_bench\_guard\_pi.py                                |       41 |        0 |    100% |           |
| tests/benchmark/test\_bench\_guard\_rules.py                             |       17 |        0 |    100% |           |
| tests/benchmark/test\_bench\_live\_view.py                               |       83 |        0 |    100% |           |
| tests/benchmark/test\_bench\_memory\_entry.py                            |       43 |        0 |    100% |           |
| tests/benchmark/test\_bench\_memory\_metrics.py                          |       31 |        0 |    100% |           |
| tests/benchmark/test\_bench\_memory\_server.py                           |       87 |        1 |     99% |        86 |
| tests/benchmark/test\_bench\_paths.py                                    |       18 |        0 |    100% |           |
| tests/benchmark/test\_bench\_process.py                                  |      235 |        0 |    100% |           |
| tests/benchmark/test\_bench\_real\_sandbox.py                            |       59 |       36 |     39% |40, 72, 75-76, 79, 84-91, 97-111, 117-135 |
| tests/benchmark/test\_bench\_repo\_checks.py                             |      112 |        0 |    100% |           |
| tests/benchmark/test\_bench\_report.py                                   |      311 |        0 |    100% |           |
| tests/benchmark/test\_bench\_runner\_events.py                           |      110 |        0 |    100% |           |
| tests/benchmark/test\_bench\_sandbox\_policy.py                          |       78 |        0 |    100% |           |
| tests/benchmark/test\_bench\_scenarios.py                                |      161 |        0 |    100% |           |
| tests/benchmark/test\_bench\_scheduler.py                                |      361 |        0 |    100% |           |
| tests/benchmark/test\_bench\_tool\_dirs.py                               |       36 |        0 |    100% |           |
| tests/benchmark/test\_bench\_types.py                                    |       21 |        0 |    100% |           |
| tests/benchmark/test\_bench\_user.py                                     |      265 |        2 |     99% |   158-159 |
| tests/benchmark/test\_bench\_variant.py                                  |      301 |        1 |     99% |       541 |
| tests/benchmark/traces.py                                                |        3 |        0 |    100% |           |
| tests/conftest.py                                                        |      519 |       26 |     95% |181, 323-324, 327, 330, 333, 344, 400, 483-494, 499-501, 519-520, 534, 611-615, 707, 927, 967, 977, 1160, 1168 |
| tests/contribute/test\_merge\_queue.py                                   |       33 |        0 |    100% |           |
| tests/test\_afk.py                                                       |       17 |        0 |    100% |           |
| tests/test\_agent\_levels.py                                             |       16 |        0 |    100% |           |
| tests/test\_artifact\_text.py                                            |       38 |        0 |    100% |           |
| tests/test\_auto\_update.py                                              |      347 |        0 |    100% |           |
| tests/test\_build\_wave.py                                               |      282 |        1 |     99% |       112 |
| tests/test\_check\_reduction\_script.py                                  |       61 |        0 |    100% |           |
| tests/test\_check\_repos\_script.py                                      |       67 |        0 |    100% |           |
| tests/test\_claude\_models.py                                            |       25 |        0 |    100% |           |
| tests/test\_claude\_mods.py                                              |       29 |        0 |    100% |           |
| tests/test\_cli.py                                                       |     1225 |        1 |     99% |      1489 |
| tests/test\_cli\_uninstall.py                                            |       15 |        0 |    100% |           |
| tests/test\_clones.py                                                    |      546 |        0 |    100% |           |
| tests/test\_commit\_guard.py                                             |      704 |        7 |     99% |560-561, 578, 1224-1225, 1237-1238 |
| tests/test\_commit\_guard\_case\_blind.py                                |       18 |        0 |    100% |           |
| tests/test\_commit\_guard\_prefixes.py                                   |       37 |        0 |    100% |           |
| tests/test\_config\_edit.py                                              |       99 |        0 |    100% |           |
| tests/test\_conftest.py                                                  |       94 |        4 |     96% |194-196, 209 |
| tests/test\_contribute.py                                                |      507 |        0 |    100% |           |
| tests/test\_contribute\_worktrees.py                                     |     2812 |        0 |    100% |           |
| tests/test\_e2e\_git.py                                                  |      450 |        0 |    100% |           |
| tests/test\_extension\_factories.py                                      |       29 |        0 |    100% |           |
| tests/test\_filter\_findings\_script.py                                  |       90 |        0 |    100% |           |
| tests/test\_focus.py                                                     |     1056 |        1 |     99% |        52 |
| tests/test\_fork\_limits.py                                              |        8 |        0 |    100% |           |
| tests/test\_full\_read.py                                                |      110 |        0 |    100% |           |
| tests/test\_git\_snapshot.py                                             |      168 |        0 |    100% |           |
| tests/test\_github\_api.py                                               |      165 |        0 |    100% |           |
| tests/test\_handoff\_block.py                                            |       14 |        0 |    100% |           |
| tests/test\_home.py                                                      |       68 |        0 |    100% |           |
| tests/test\_hook\_imports.py                                             |       10 |        0 |    100% |           |
| tests/test\_hooks.py                                                     |     1003 |        0 |    100% |           |
| tests/test\_inspect\_range\_script.py                                    |       89 |        0 |    100% |           |
| tests/test\_install.py                                                   |     1830 |        0 |    100% |           |
| tests/test\_install\_agents.py                                           |      681 |        0 |    100% |           |
| tests/test\_install\_antigravity.py                                      |       62 |        4 |     94% |     20-23 |
| tests/test\_install\_claude.py                                           |      195 |        0 |    100% |           |
| tests/test\_install\_claude\_permissions.py                              |      267 |        1 |     99% |       312 |
| tests/test\_install\_codex.py                                            |      273 |        0 |    100% |           |
| tests/test\_install\_opencode.py                                         |       66 |        0 |    100% |           |
| tests/test\_install\_pi.py                                               |     2014 |        1 |     99% |      2874 |
| tests/test\_install\_script.py                                           |      164 |        0 |    100% |           |
| tests/test\_jsonfile.py                                                  |       23 |        0 |    100% |           |
| tests/test\_justfile\_recipes.py                                         |       40 |        2 |     95% |    26, 57 |
| tests/test\_main\_sync.py                                                |      367 |        0 |    100% |           |
| tests/test\_manifest.py                                                  |       92 |        0 |    100% |           |
| tests/test\_mcp.py                                                       |       27 |        2 |     93% |     43-44 |
| tests/test\_network.py                                                   |       36 |        0 |    100% |           |
| tests/test\_overlay\_merge.py                                            |       19 |        0 |    100% |           |
| tests/test\_packaging.py                                                 |       16 |        0 |    100% |           |
| tests/test\_pi\_agent\_dir.py                                            |       23 |        0 |    100% |           |
| tests/test\_pi\_context\_rules.py                                        |       19 |        0 |    100% |           |
| tests/test\_pi\_extension\_factories.py                                  |        8 |        0 |    100% |           |
| tests/test\_pi\_model\_catalogue.py                                      |       17 |        0 |    100% |           |
| tests/test\_pi\_permission\_seed.py                                      |       22 |        0 |    100% |           |
| tests/test\_plugins.py                                                   |      383 |        0 |    100% |           |
| tests/test\_pr.py                                                        |      188 |        0 |    100% |           |
| tests/test\_prompt\_checks\_entry\_points.py                             |       13 |        0 |    100% |           |
| tests/test\_prompt\_sizes.py                                             |      854 |        0 |    100% |           |
| tests/test\_quality\_eslint.py                                           |       28 |        0 |    100% |           |
| tests/test\_quality\_gate.py                                             |       31 |        0 |    100% |           |
| tests/test\_quality\_limits.py                                           |      161 |        0 |    100% |           |
| tests/test\_quality\_notes.py                                            |       24 |        0 |    100% |           |
| tests/test\_quality\_ruff.py                                             |       24 |        0 |    100% |           |
| tests/test\_quality\_scope.py                                            |       66 |        0 |    100% |           |
| tests/test\_removed\_agents\_notice.py                                   |       29 |        0 |    100% |           |
| tests/test\_render\_template.py                                          |      186 |        0 |    100% |           |
| tests/test\_retrospective\_extract.py                                    |      192 |        0 |    100% |           |
| tests/test\_review\_limit.py                                             |      104 |        0 |    100% |           |
| tests/test\_rewrite\_range\_script.py                                    |       96 |        0 |    100% |           |
| tests/test\_services.py                                                  |       34 |        0 |    100% |           |
| tests/test\_session\_start\_checklist.py                                 |       38 |        0 |    100% |           |
| tests/test\_settings.py                                                  |      115 |        0 |    100% |           |
| tests/test\_settings\_app.py                                             |      319 |        0 |    100% |           |
| tests/test\_settings\_layout.py                                          |       26 |        0 |    100% |           |
| tests/test\_setup.py                                                     |      652 |        0 |    100% |           |
| tests/test\_shared\_tool\_paths.py                                       |       66 |        0 |    100% |           |
| tests/test\_shell\_rules.py                                              |       87 |        0 |    100% |           |
| tests/test\_size\_guard.py                                               |      168 |        0 |    100% |           |
| tests/test\_size\_report.py                                              |      254 |        0 |    100% |           |
| tests/test\_skill\_frontmatter.py                                        |       20 |        0 |    100% |           |
| tests/test\_skill\_injection.py                                          |       36 |        0 |    100% |           |
| tests/test\_squash\_subject.py                                           |        7 |        0 |    100% |           |
| tests/test\_telemetry.py                                                 |      648 |        0 |    100% |           |
| tests/test\_telemetry\_core.py                                           |      273 |        1 |     99% |       128 |
| tests/test\_telemetry\_dedupe.py                                         |        8 |        0 |    100% |           |
| tests/test\_todos\_script.py                                             |       88 |        0 |    100% |           |
| tests/test\_tool\_paths.py                                               |       43 |        0 |    100% |           |
| tests/test\_tool\_settings.py                                            |      116 |        0 |    100% |           |
| tests/test\_uninstall.py                                                 |      186 |        0 |    100% |           |
| tests/test\_worker\_share.py                                             |       84 |        0 |    100% |           |
| tests/test\_worktrees.py                                                 |       82 |        0 |    100% |           |
| tests/watch/sources/test\_github\_issue.py                               |       75 |        0 |    100% |           |
| tests/watch/sources/test\_github\_pr.py                                  |      419 |        0 |    100% |           |
| tests/watch/sources/test\_github\_triage.py                              |       92 |        0 |    100% |           |
| tests/watch/test\_runner.py                                              |      120 |        0 |    100% |           |
| tests/watch/test\_watch\_cli.py                                          |       57 |        0 |    100% |           |
| tests/worker\_share.py                                                   |       66 |        1 |     98% |       122 |
| **TOTAL**                                                                | **46796** |  **842** | **98%** |           |


## Setup coverage badge

Below are examples of the badges you can use in your main branch `README` file.

### Direct image

[![Coverage badge](https://raw.githubusercontent.com/fayers-ai/prompts/python-coverage-comment-action-data/badge.svg)](https://htmlpreview.github.io/?https://github.com/fayers-ai/prompts/blob/python-coverage-comment-action-data/htmlcov/index.html)

This is the one to use if your repository is private or if you don't want to customize anything.

### [Shields.io](https://shields.io) Json Endpoint

[![Coverage badge](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/fayers-ai/prompts/python-coverage-comment-action-data/endpoint.json)](https://htmlpreview.github.io/?https://github.com/fayers-ai/prompts/blob/python-coverage-comment-action-data/htmlcov/index.html)

Using this one will allow you to [customize](https://shields.io/endpoint) the look of your badge.
It won't work with private repositories. It won't be refreshed more than once per five minutes.

### [Shields.io](https://shields.io) Dynamic Badge

[![Coverage badge](https://img.shields.io/badge/dynamic/json?color=brightgreen&label=coverage&query=%24.message&url=https%3A%2F%2Fraw.githubusercontent.com%2Ffayers-ai%2Fprompts%2Fpython-coverage-comment-action-data%2Fendpoint.json)](https://htmlpreview.github.io/?https://github.com/fayers-ai/prompts/blob/python-coverage-comment-action-data/htmlcov/index.html)

This one will always be the same color. It won't work for private repos. I'm not even sure why we included it.

## What is that?

This branch is part of the
[python-coverage-comment-action](https://github.com/marketplace/actions/python-coverage-comment)
GitHub Action. All the files in this branch are automatically generated and may be
overwritten at any moment.