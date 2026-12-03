# Repository Coverage

[Full report](https://htmlpreview.github.io/?https://github.com/fayers-ai/prompts/blob/python-coverage-comment-action-data/htmlcov/index.html)

| Name                                                                     |    Stmts |     Miss |   Cover |   Missing |
|------------------------------------------------------------------------- | -------: | -------: | ------: | --------: |
| src/llm\_prompts/\_\_init\_\_.py                                         |        0 |        0 |    100% |           |
| src/llm\_prompts/auto\_update.py                                         |      155 |        8 |     95% |36, 126-129, 169, 199-201 |
| src/llm\_prompts/benchmark/\_\_init\_\_.py                               |        1 |        0 |    100% |           |
| src/llm\_prompts/benchmark/agents/\_\_init\_\_.py                        |       18 |        2 |     89% |    25, 31 |
| src/llm\_prompts/benchmark/agents/adapter.py                             |       40 |        0 |    100% |           |
| src/llm\_prompts/benchmark/agents/claude.py                              |      163 |        3 |     98% |58, 139-140 |
| src/llm\_prompts/benchmark/agents/files.py                               |       53 |        1 |     98% |        32 |
| src/llm\_prompts/benchmark/agents/pi.py                                  |      279 |        2 |     99% |  303, 372 |
| src/llm\_prompts/benchmark/cell/\_\_init\_\_.py                          |        0 |        0 |    100% |           |
| src/llm\_prompts/benchmark/cell/audit.py                                 |      103 |        2 |     98% |     80-81 |
| src/llm\_prompts/benchmark/cell/env.py                                   |       27 |        0 |    100% |           |
| src/llm\_prompts/benchmark/cell/home\_dirs.py                            |       81 |        6 |     93% |60-63, 95, 105 |
| src/llm\_prompts/benchmark/cell/memory.py                                |      123 |        3 |     98% |   151-153 |
| src/llm\_prompts/benchmark/cell/prepare.py                               |      119 |        4 |     97% |     82-85 |
| src/llm\_prompts/benchmark/cell/shared.py                                |       94 |        5 |     95% |64-65, 128-130 |
| src/llm\_prompts/benchmark/cell/variants.py                              |      273 |       14 |     95% |63-64, 177, 203-204, 233, 387-388, 432, 469-472, 474 |
| src/llm\_prompts/benchmark/command.py                                    |      240 |        1 |     99% |        96 |
| src/llm\_prompts/benchmark/fail\_fast.py                                 |       54 |        0 |    100% |           |
| src/llm\_prompts/benchmark/guard/\_\_init\_\_.py                         |        0 |        0 |    100% |           |
| src/llm\_prompts/benchmark/guard/claude.py                               |       26 |        1 |     96% |        64 |
| src/llm\_prompts/benchmark/guard/user.py                                 |       40 |        1 |     98% |        79 |
| src/llm\_prompts/benchmark/live\_view.py                                 |      114 |        1 |     99% |       176 |
| src/llm\_prompts/benchmark/paths.py                                      |       62 |        1 |     98% |        84 |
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
| src/llm\_prompts/benchmark/scheduler.py                                  |      353 |        6 |     98% |535, 542, 636, 638, 653, 680 |
| src/llm\_prompts/benchmark/transient.py                                  |       44 |        0 |    100% |           |
| src/llm\_prompts/benchmark/types.py                                      |      243 |        0 |    100% |           |
| src/llm\_prompts/claude\_models.py                                       |       23 |        0 |    100% |           |
| src/llm\_prompts/cli.py                                                  |     1031 |       65 |     94% |130-131, 157-158, 165-178, 286-287, 307-312, 768, 771, 813, 838, 844, 883, 891, 930, 1082, 1294-1296, 1309-1312, 1384-1393, 2046-2048, 2051-2057, 2069-2071, 2082-2088, 2098, 2103, 2115, 2352-2353, 2358 |
| src/llm\_prompts/clones.py                                               |      199 |       10 |     95% |68, 86-87, 116, 118, 151-152, 224-226 |
| src/llm\_prompts/collection\_size.py                                     |      133 |        3 |     98% |295-296, 500 |
| src/llm\_prompts/colors.py                                               |        6 |        0 |    100% |           |
| src/llm\_prompts/config\_edit.py                                         |       58 |        1 |     98% |        74 |
| src/llm\_prompts/config\_file.py                                         |       12 |        0 |    100% |           |
| src/llm\_prompts/console.py                                              |       18 |        1 |     94% |        48 |
| src/llm\_prompts/contribute.py                                           |     1565 |       70 |     96% |131, 235, 275-276, 303-304, 462-463, 495-496, 690, 840-841, 874, 1094, 1097, 1154, 1165, 1275-1276, 1332, 1436, 1482-1483, 1496, 1925-1928, 1936, 1938, 2189-2190, 2211, 2227-2228, 2237-2238, 2257, 2268-2269, 2340, 2396-2401, 2405, 2443-2449, 2572, 2618-2619, 2653, 2695, 2700-2701, 2767, 2826-2848, 2961, 3106 |
| src/llm\_prompts/exit\_reason.py                                         |        9 |        0 |    100% |           |
| src/llm\_prompts/extension\_factories.py                                 |       12 |        0 |    100% |           |
| src/llm\_prompts/git\_snapshot.py                                        |      158 |        7 |     96% |123, 167, 200, 213, 217, 231, 296 |
| src/llm\_prompts/github\_api.py                                          |      110 |        1 |     99% |        85 |
| src/llm\_prompts/guards/\_\_init\_\_.py                                  |        0 |        0 |    100% |           |
| src/llm\_prompts/guards/commit\_guard.py                                 |      588 |       13 |     98% |246, 348, 512, 670, 673, 677, 750, 831, 878, 981, 1030, 1181, 1215 |
| src/llm\_prompts/guards/gate.py                                          |        5 |        0 |    100% |           |
| src/llm\_prompts/guards/receipts.py                                      |      118 |        5 |     96% |76, 84, 98, 177-178 |
| src/llm\_prompts/guards/review\_limit.py                                 |       79 |        8 |     90% |52-53, 111-112, 142, 180, 188-189 |
| src/llm\_prompts/guards/shell\_rules.py                                  |      131 |        5 |     96% |125, 181, 191-192, 230 |
| src/llm\_prompts/handoff\_block.py                                       |       13 |        1 |     92% |        20 |
| src/llm\_prompts/home.py                                                 |      101 |        7 |     93% |45, 123-124, 189-190, 205, 210 |
| src/llm\_prompts/hooks.py                                                |      398 |       22 |     94% |104, 221, 234-235, 485, 488-489, 517-518, 544-546, 642, 650, 658-659, 721, 736-737, 756-758 |
| src/llm\_prompts/install.py                                              |     2526 |      127 |     95% |211, 611, 720, 730, 734-735, 1124, 1287-1289, 1341, 1344-1346, 1361, 1387, 1389, 1445-1446, 1610, 1619-1621, 1695, 1707, 1719, 1801-1802, 1884-1886, 2002, 2017-2018, 2100-2101, 2103, 2168, 2405-2406, 2474-2476, 2518, 2605-2607, 2909, 3046, 3105, 3464-3466, 3550, 3553, 3678-3693, 3703-3707, 3726-3733, 3785, 3864, 3873, 3942-3943, 3945-3946, 3998, 4002, 4139, 4382, 4421-4422, 4620, 4670, 4824-4837, 4850-4852, 5056, 5061, 5136-5139, 5206-5208, 5240, 5391, 5509, 5529-5530, 5720, 5782, 5784, 6222, 6226, 6239 |
| src/llm\_prompts/jsonfile.py                                             |       23 |        0 |    100% |           |
| src/llm\_prompts/main\_sync.py                                           |      641 |       24 |     96% |244, 302-303, 315, 431-432, 517, 659-660, 807, 890, 917-918, 1071, 1138, 1157-1158, 1176, 1193, 1206, 1210, 1246, 1311, 1377 |
| src/llm\_prompts/manifest.py                                             |      112 |        2 |     98% |     68-69 |
| src/llm\_prompts/mcp.py                                                  |       85 |        1 |     99% |        91 |
| src/llm\_prompts/network.py                                              |       36 |        0 |    100% |           |
| src/llm\_prompts/overlay\_merge.py                                       |       52 |        2 |     96% |   71, 109 |
| src/llm\_prompts/path\_migration.py                                      |      122 |        5 |     96% |63, 65, 91, 112-113 |
| src/llm\_prompts/plugins.py                                              |      198 |       14 |     93% |48, 135-136, 140-141, 165-169, 185, 215, 244, 302, 312, 420, 476 |
| src/llm\_prompts/pr.py                                                   |      149 |        9 |     94% |112-128, 155, 311-312 |
| src/llm\_prompts/prompts/shared/skills/eagle-vision/focus.py             |      689 |       10 |     99% |108, 159, 271, 676, 690, 1214-1217, 1311 |
| src/llm\_prompts/prompts/shared/skills/git-usage/check\_repos.py         |       67 |       12 |     82% |41-42, 44, 63, 73-75, 95-96, 124-125, 159 |
| src/llm\_prompts/prompts/shared/skills/git-usage/inspect\_range.py       |       57 |        3 |     95% |59-60, 106 |
| src/llm\_prompts/prompts/shared/skills/git-usage/rewrite\_range.py       |       90 |        3 |     97% |61, 64, 201 |
| src/llm\_prompts/prompts/shared/skills/pr-review/filter\_findings.py     |       75 |        3 |     96% |45-46, 104 |
| src/llm\_prompts/prompts/shared/skills/retrospective/extract\_signals.py |      361 |       29 |     92% |113, 124, 132, 136, 138, 147, 149, 170, 229-230, 239, 241, 303-312, 321-322, 412, 443, 454, 457, 466, 551, 569-570, 666, 682-683, 727, 751 |
| src/llm\_prompts/prompts/shared/skills/session-start/checklist.py        |       51 |        1 |     98% |        98 |
| src/llm\_prompts/prompts/shared/skills/tidy-code/check\_reduction.py     |       42 |        1 |     98% |        97 |
| src/llm\_prompts/prompts/shared/skills/todos/find\_todos.py              |       44 |        7 |     84% |96-98, 103-105, 109 |
| src/llm\_prompts/python\_argv.py                                         |        5 |        0 |    100% |           |
| src/llm\_prompts/removed\_agents\_notice.py                              |       14 |        0 |    100% |           |
| src/llm\_prompts/render\_template.py                                     |      180 |       14 |     92% |150, 455-456, 465-482, 494-498, 502 |
| src/llm\_prompts/repos.py                                                |       17 |        0 |    100% |           |
| src/llm\_prompts/services.py                                             |       13 |        0 |    100% |           |
| src/llm\_prompts/settings.py                                             |       79 |        0 |    100% |           |
| src/llm\_prompts/settings\_app.py                                        |      327 |       16 |     95% |71, 83, 107, 125, 184-185, 215, 243, 274, 300, 305-306, 336, 340, 379, 534 |
| src/llm\_prompts/setup.py                                                |      682 |       33 |     95% |240, 338-342, 353-357, 373-380, 425, 474, 495-496, 542-543, 855-856, 1002-1003, 1133-1134, 1159-1160, 1379-1382, 1433-1434, 1438, 1523-1524 |
| src/llm\_prompts/size\_guard.py                                          |      451 |       10 |     98% |363-364, 599-601, 636, 658, 662-664 |
| src/llm\_prompts/size\_limits.py                                         |       67 |        1 |     99% |       155 |
| src/llm\_prompts/size\_report.py                                         |      207 |        2 |     99% |  207, 209 |
| src/llm\_prompts/skill\_injection.py                                     |       37 |        2 |     95% |    33, 36 |
| src/llm\_prompts/squash\_subject.py                                      |        6 |        0 |    100% |           |
| src/llm\_prompts/telemetry.py                                            |      185 |        2 |     99% |   465-466 |
| src/llm\_prompts/telemetry\_core.py                                      |      335 |       13 |     96% |78-79, 87-88, 227, 308-309, 496-497, 535-537, 620 |
| src/llm\_prompts/tool\_paths.py                                          |       26 |        0 |    100% |           |
| src/llm\_prompts/watch/\_\_init\_\_.py                                   |        0 |        0 |    100% |           |
| src/llm\_prompts/watch/core/\_\_init\_\_.py                              |        0 |        0 |    100% |           |
| src/llm\_prompts/watch/core/condition.py                                 |       50 |        3 |     94% | 61, 88-89 |
| src/llm\_prompts/watch/core/registry.py                                  |       14 |        0 |    100% |           |
| src/llm\_prompts/watch/core/runner.py                                    |       91 |        1 |     99% |       100 |
| src/llm\_prompts/watch/core/source.py                                    |       29 |        0 |    100% |           |
| src/llm\_prompts/watch/core/store.py                                     |       61 |        1 |     98% |        43 |
| src/llm\_prompts/watch/sources/\_\_init\_\_.py                           |        0 |        0 |    100% |           |
| src/llm\_prompts/watch/sources/command.py                                |       36 |        1 |     97% |        55 |
| src/llm\_prompts/watch/sources/github\_issue.py                          |       72 |        3 |     96% |27, 119, 121 |
| src/llm\_prompts/watch/sources/github\_pr.py                             |      180 |        4 |     98% |85, 140, 231, 233 |
| src/llm\_prompts/watch/sources/github\_triage.py                         |      107 |        6 |     94% |136, 164, 241, 252-253, 255 |
| src/llm\_prompts/watch/sources/rest.py                                   |       90 |        3 |     97% | 60-61, 83 |
| src/llm\_prompts/worktrees.py                                            |       90 |        3 |     97% |121, 150-151 |
| tests/benchmark/\_\_init\_\_.py                                          |        0 |        0 |    100% |           |
| tests/benchmark/conftest.py                                              |      192 |        0 |    100% |           |
| tests/benchmark/test\_bench\_agents.py                                   |       72 |        0 |    100% |           |
| tests/benchmark/test\_bench\_audit.py                                    |       81 |        0 |    100% |           |
| tests/benchmark/test\_bench\_cell.py                                     |      247 |        4 |     98% |216, 340, 345, 457 |
| tests/benchmark/test\_bench\_check\_sandbox.py                           |       59 |        0 |    100% |           |
| tests/benchmark/test\_bench\_checks.py                                   |      212 |        0 |    100% |           |
| tests/benchmark/test\_bench\_command.py                                  |      491 |        1 |     99% |       806 |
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
| tests/benchmark/test\_bench\_process.py                                  |      232 |        0 |    100% |           |
| tests/benchmark/test\_bench\_real\_sandbox.py                            |       59 |       36 |     39% |40, 72, 75-76, 79, 84-91, 97-111, 117-135 |
| tests/benchmark/test\_bench\_repo\_checks.py                             |      112 |        0 |    100% |           |
| tests/benchmark/test\_bench\_report.py                                   |      311 |        0 |    100% |           |
| tests/benchmark/test\_bench\_runner\_events.py                           |      110 |        0 |    100% |           |
| tests/benchmark/test\_bench\_sandbox\_policy.py                          |       78 |        0 |    100% |           |
| tests/benchmark/test\_bench\_scenarios.py                                |      161 |        0 |    100% |           |
| tests/benchmark/test\_bench\_scheduler.py                                |      355 |        0 |    100% |           |
| tests/benchmark/test\_bench\_tool\_dirs.py                               |       36 |        0 |    100% |           |
| tests/benchmark/test\_bench\_types.py                                    |       21 |        0 |    100% |           |
| tests/benchmark/test\_bench\_user.py                                     |      192 |        2 |     99% |   157-158 |
| tests/benchmark/test\_bench\_variant.py                                  |      301 |        1 |     99% |       541 |
| tests/benchmark/traces.py                                                |        3 |        0 |    100% |           |
| tests/conftest.py                                                        |      516 |       26 |     95% |180, 322-323, 326, 329, 332, 343, 399, 482-493, 498-500, 518-519, 533, 610-614, 706, 918, 958, 968, 1152, 1160 |
| tests/test\_auto\_update.py                                              |      308 |        0 |    100% |           |
| tests/test\_build\_wave.py                                               |      282 |        1 |     99% |       112 |
| tests/test\_check\_reduction\_script.py                                  |       61 |        0 |    100% |           |
| tests/test\_check\_repos\_script.py                                      |       67 |        0 |    100% |           |
| tests/test\_claude\_models.py                                            |       25 |        0 |    100% |           |
| tests/test\_cli.py                                                       |     1271 |        1 |     99% |      1654 |
| tests/test\_cli\_uninstall.py                                            |       15 |        0 |    100% |           |
| tests/test\_clones.py                                                    |      396 |        0 |    100% |           |
| tests/test\_commit\_guard.py                                             |      642 |        7 |     99% |559-560, 577, 1082-1083, 1095-1096 |
| tests/test\_config\_edit.py                                              |       99 |        0 |    100% |           |
| tests/test\_conftest.py                                                  |       94 |        4 |     96% |194-196, 209 |
| tests/test\_contribute.py                                                |      517 |        0 |    100% |           |
| tests/test\_contribute\_worktrees.py                                     |     2668 |        0 |    100% |           |
| tests/test\_e2e\_git.py                                                  |      433 |        0 |    100% |           |
| tests/test\_extension\_factories.py                                      |       29 |        0 |    100% |           |
| tests/test\_filter\_findings\_script.py                                  |       90 |        0 |    100% |           |
| tests/test\_focus.py                                                     |     1056 |        1 |     99% |        52 |
| tests/test\_git\_snapshot.py                                             |      168 |        0 |    100% |           |
| tests/test\_github\_api.py                                               |      165 |        0 |    100% |           |
| tests/test\_handoff\_block.py                                            |       14 |        0 |    100% |           |
| tests/test\_home.py                                                      |      204 |        0 |    100% |           |
| tests/test\_hooks.py                                                     |      908 |        0 |    100% |           |
| tests/test\_inspect\_range\_script.py                                    |       89 |        0 |    100% |           |
| tests/test\_install.py                                                   |     1809 |        0 |    100% |           |
| tests/test\_install\_agents.py                                           |      668 |        0 |    100% |           |
| tests/test\_install\_antigravity.py                                      |       62 |        4 |     94% |     20-23 |
| tests/test\_install\_claude.py                                           |      170 |        0 |    100% |           |
| tests/test\_install\_claude\_permissions.py                              |      267 |        1 |     99% |       312 |
| tests/test\_install\_codex.py                                            |      273 |        0 |    100% |           |
| tests/test\_install\_opencode.py                                         |       66 |        0 |    100% |           |
| tests/test\_install\_pi.py                                               |     1967 |        1 |     99% |      2832 |
| tests/test\_install\_script.py                                           |      159 |        0 |    100% |           |
| tests/test\_jsonfile.py                                                  |       23 |        0 |    100% |           |
| tests/test\_main\_sync.py                                                |      367 |        0 |    100% |           |
| tests/test\_manifest.py                                                  |       83 |        0 |    100% |           |
| tests/test\_mcp.py                                                       |       27 |        2 |     93% |     43-44 |
| tests/test\_network.py                                                   |       36 |        0 |    100% |           |
| tests/test\_overlay\_merge.py                                            |       19 |        0 |    100% |           |
| tests/test\_path\_migration.py                                           |      270 |        0 |    100% |           |
| tests/test\_pi\_context\_rules.py                                        |       19 |        0 |    100% |           |
| tests/test\_pi\_extension\_factories.py                                  |        8 |        0 |    100% |           |
| tests/test\_pi\_permission\_seed.py                                      |       22 |        0 |    100% |           |
| tests/test\_plugins.py                                                   |      383 |        0 |    100% |           |
| tests/test\_pr.py                                                        |      188 |        0 |    100% |           |
| tests/test\_prompt\_checks\_entry\_points.py                             |       13 |        0 |    100% |           |
| tests/test\_prompt\_sizes.py                                             |      816 |        0 |    100% |           |
| tests/test\_removed\_agents\_notice.py                                   |       29 |        0 |    100% |           |
| tests/test\_render\_template.py                                          |      156 |        0 |    100% |           |
| tests/test\_retrospective\_extract.py                                    |      192 |        0 |    100% |           |
| tests/test\_review\_limit.py                                             |       85 |        0 |    100% |           |
| tests/test\_rewrite\_range\_script.py                                    |       96 |        0 |    100% |           |
| tests/test\_services.py                                                  |       36 |        0 |    100% |           |
| tests/test\_session\_start\_checklist.py                                 |       38 |        0 |    100% |           |
| tests/test\_settings.py                                                  |       99 |        0 |    100% |           |
| tests/test\_settings\_app.py                                             |      181 |        0 |    100% |           |
| tests/test\_setup.py                                                     |      772 |        0 |    100% |           |
| tests/test\_shell\_rules.py                                              |       61 |        0 |    100% |           |
| tests/test\_size\_guard.py                                               |      168 |        0 |    100% |           |
| tests/test\_size\_report.py                                              |      254 |        0 |    100% |           |
| tests/test\_skill\_injection.py                                          |       36 |        0 |    100% |           |
| tests/test\_squash\_subject.py                                           |        7 |        0 |    100% |           |
| tests/test\_telemetry.py                                                 |      623 |        0 |    100% |           |
| tests/test\_telemetry\_core.py                                           |      273 |        1 |     99% |       128 |
| tests/test\_todos\_script.py                                             |       88 |        0 |    100% |           |
| tests/test\_tool\_paths.py                                               |       43 |        0 |    100% |           |
| tests/test\_uninstall.py                                                 |      186 |        0 |    100% |           |
| tests/test\_worker\_share.py                                             |       74 |        0 |    100% |           |
| tests/test\_worktrees.py                                                 |       82 |        0 |    100% |           |
| tests/watch/sources/test\_github\_issue.py                               |       69 |        0 |    100% |           |
| tests/watch/sources/test\_github\_pr.py                                  |      401 |        0 |    100% |           |
| tests/watch/sources/test\_github\_triage.py                              |       92 |        0 |    100% |           |
| tests/watch/test\_runner.py                                              |      120 |        0 |    100% |           |
| tests/watch/test\_watch\_cli.py                                          |       57 |        0 |    100% |           |
| tests/worker\_share.py                                                   |       54 |        1 |     98% |        21 |
| **TOTAL**                                                                | **43864** |  **791** | **98%** |           |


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