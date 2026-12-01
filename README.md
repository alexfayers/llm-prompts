# Repository Coverage

[Full report](https://htmlpreview.github.io/?https://github.com/alexfayers/llm-prompts/blob/python-coverage-comment-action-data/htmlcov/index.html)

| Name                                                                          |    Stmts |     Miss |   Cover |   Missing |
|------------------------------------------------------------------------------ | -------: | -------: | ------: | --------: |
| src/llm\_prompts/\_\_init\_\_.py                                              |        0 |        0 |    100% |           |
| src/llm\_prompts/auto\_update.py                                              |      157 |       13 |     92% |35, 121-124, 148-151, 170-171, 201-203 |
| src/llm\_prompts/benchmark/\_\_init\_\_.py                                    |        1 |        0 |    100% |           |
| src/llm\_prompts/benchmark/agents/\_\_init\_\_.py                             |       18 |        2 |     89% |    25, 31 |
| src/llm\_prompts/benchmark/agents/adapter.py                                  |       36 |        0 |    100% |           |
| src/llm\_prompts/benchmark/agents/claude.py                                   |      159 |        3 |     98% |57, 134-135 |
| src/llm\_prompts/benchmark/agents/files.py                                    |       53 |        1 |     98% |        32 |
| src/llm\_prompts/benchmark/agents/pi.py                                       |      239 |        2 |     99% |  239, 308 |
| src/llm\_prompts/benchmark/cell/\_\_init\_\_.py                               |        0 |        0 |    100% |           |
| src/llm\_prompts/benchmark/cell/audit.py                                      |      103 |        2 |     98% |     80-81 |
| src/llm\_prompts/benchmark/cell/env.py                                        |       27 |        0 |    100% |           |
| src/llm\_prompts/benchmark/cell/home\_dirs.py                                 |       81 |        6 |     93% |60-63, 95, 105 |
| src/llm\_prompts/benchmark/cell/memory.py                                     |      123 |        3 |     98% |   151-153 |
| src/llm\_prompts/benchmark/cell/prepare.py                                    |      117 |        4 |     97% |     82-85 |
| src/llm\_prompts/benchmark/cell/shared.py                                     |       94 |        5 |     95% |64-65, 128-130 |
| src/llm\_prompts/benchmark/cell/variants.py                                   |      273 |       14 |     95% |63-64, 177, 203-204, 233, 387-388, 432, 469-472, 474 |
| src/llm\_prompts/benchmark/command.py                                         |      237 |        1 |     99% |        95 |
| src/llm\_prompts/benchmark/fail\_fast.py                                      |       54 |        0 |    100% |           |
| src/llm\_prompts/benchmark/guard/\_\_init\_\_.py                              |        0 |        0 |    100% |           |
| src/llm\_prompts/benchmark/guard/claude.py                                    |       26 |        1 |     96% |        64 |
| src/llm\_prompts/benchmark/live\_view.py                                      |      114 |        1 |     99% |       176 |
| src/llm\_prompts/benchmark/paths.py                                           |       62 |        1 |     98% |        84 |
| src/llm\_prompts/benchmark/report/\_\_init\_\_.py                             |        0 |        0 |    100% |           |
| src/llm\_prompts/benchmark/report/compare.py                                  |      399 |        3 |     99% |147, 380, 785 |
| src/llm\_prompts/benchmark/report/fork\_cost.py                               |       71 |        1 |     99% |       123 |
| src/llm\_prompts/benchmark/report/render.py                                   |      102 |        0 |    100% |           |
| src/llm\_prompts/benchmark/report/terminal.py                                 |       49 |        1 |     98% |       145 |
| src/llm\_prompts/benchmark/reuse.py                                           |       69 |        0 |    100% |           |
| src/llm\_prompts/benchmark/runner/\_\_init\_\_.py                             |        0 |        0 |    100% |           |
| src/llm\_prompts/benchmark/runner/events.py                                   |       64 |        1 |     98% |        52 |
| src/llm\_prompts/benchmark/runner/process.py                                  |      119 |        3 |     97% |117-118, 134 |
| src/llm\_prompts/benchmark/runner/sandbox.py                                  |       61 |        2 |     97% |     47-48 |
| src/llm\_prompts/benchmark/saved.py                                           |       35 |        0 |    100% |           |
| src/llm\_prompts/benchmark/scenarios/\_\_init\_\_.py                          |        0 |        0 |    100% |           |
| src/llm\_prompts/benchmark/scenarios/checks/\_\_init\_\_.py                   |      163 |        1 |     99% |       132 |
| src/llm\_prompts/benchmark/scenarios/checks/context.py                        |       44 |        1 |     98% |        92 |
| src/llm\_prompts/benchmark/scenarios/checks/judge.py                          |       91 |        0 |    100% |           |
| src/llm\_prompts/benchmark/scenarios/loader.py                                |      150 |        0 |    100% |           |
| src/llm\_prompts/benchmark/scheduler.py                                       |      353 |        6 |     98% |532, 539, 633, 635, 650, 677 |
| src/llm\_prompts/benchmark/transient.py                                       |       41 |        0 |    100% |           |
| src/llm\_prompts/benchmark/types.py                                           |      233 |        0 |    100% |           |
| src/llm\_prompts/claude\_models.py                                            |       23 |        0 |    100% |           |
| src/llm\_prompts/cli.py                                                       |      969 |       64 |     93% |108-109, 135-136, 143-156, 262-263, 283-288, 430, 733, 736, 761, 788, 826, 865, 1005, 1212-1214, 1227-1230, 1301-1310, 1920-1922, 1925-1931, 1943-1945, 1956-1962, 1972, 1977, 1989, 2208-2209, 2214 |
| src/llm\_prompts/clones.py                                                    |      145 |       12 |     92% |75, 93-94, 127-129, 182-184, 248, 266-267 |
| src/llm\_prompts/collection\_size.py                                          |      133 |        3 |     98% |295-296, 500 |
| src/llm\_prompts/colors.py                                                    |        6 |        0 |    100% |           |
| src/llm\_prompts/config\_edit.py                                              |       58 |        1 |     98% |        74 |
| src/llm\_prompts/config\_file.py                                              |       12 |        0 |    100% |           |
| src/llm\_prompts/console.py                                                   |       18 |        1 |     94% |        48 |
| src/llm\_prompts/contribute.py                                                |     1392 |       61 |     96% |122, 226, 266-267, 395-396, 428-429, 623, 770-771, 804, 1025, 1028, 1085, 1096, 1206-1207, 1252, 1356, 1402-1403, 1416, 1834-1837, 2025, 2027, 2041-2042, 2051-2052, 2071, 2082-2083, 2154, 2210-2215, 2219, 2339, 2385-2386, 2442, 2447-2448, 2468, 2527-2549, 2660, 2805 |
| src/llm\_prompts/exit\_reason.py                                              |        9 |        0 |    100% |           |
| src/llm\_prompts/extension\_factories.py                                      |       12 |        0 |    100% |           |
| src/llm\_prompts/git\_snapshot.py                                             |      158 |        7 |     96% |123, 167, 200, 213, 217, 231, 296 |
| src/llm\_prompts/github\_api.py                                               |      110 |        1 |     99% |        85 |
| src/llm\_prompts/guards/\_\_init\_\_.py                                       |        0 |        0 |    100% |           |
| src/llm\_prompts/guards/commit\_guard.py                                      |      474 |       14 |     97% |194, 386, 524, 527, 531, 607-608, 610, 648, 796, 836, 932, 969, 988 |
| src/llm\_prompts/guards/gate.py                                               |        5 |        0 |    100% |           |
| src/llm\_prompts/guards/receipts.py                                           |       81 |        4 |     95% |71, 79, 102-103 |
| src/llm\_prompts/guards/review\_limit.py                                      |       68 |        8 |     88% |42-43, 73-74, 95, 129, 137-138 |
| src/llm\_prompts/guards/shell\_rules.py                                       |      126 |        5 |     96% |112, 168, 178-179, 217 |
| src/llm\_prompts/handoff\_block.py                                            |       13 |        1 |     92% |        20 |
| src/llm\_prompts/home.py                                                      |       99 |        7 |     93% |45, 123-124, 184-185, 200, 205 |
| src/llm\_prompts/hooks.py                                                     |      382 |       22 |     94% |97, 214, 227-228, 454, 457-458, 486-487, 513-515, 607, 615, 623-624, 686, 701-702, 721-723 |
| src/llm\_prompts/install.py                                                   |     2524 |      127 |     95% |211, 611, 720, 730, 734-735, 1124, 1287-1289, 1341, 1344-1346, 1361, 1387, 1389, 1445-1446, 1610, 1619-1621, 1695, 1707, 1719, 1801-1802, 1884-1886, 2002, 2017-2018, 2100-2101, 2103, 2168, 2405-2406, 2474-2476, 2518, 2605-2607, 2914, 3051, 3110, 3466-3468, 3552, 3555, 3680-3695, 3705-3709, 3728-3735, 3787, 3866, 3875, 3944-3945, 3947-3948, 4000, 4004, 4140, 4383, 4422-4423, 4621, 4671, 4825-4838, 4851-4853, 5057, 5062, 5137-5140, 5207-5209, 5241, 5392, 5510, 5530-5531, 5721, 5783, 5785, 6223, 6227, 6240 |
| src/llm\_prompts/jsonfile.py                                                  |       23 |        0 |    100% |           |
| src/llm\_prompts/main\_sync.py                                                |      546 |       21 |     96% |190-191, 272-273, 358, 500-501, 648, 723, 750-751, 949, 968-969, 987, 1004, 1017, 1021, 1057, 1122, 1188 |
| src/llm\_prompts/manifest.py                                                  |      112 |        2 |     98% |     68-69 |
| src/llm\_prompts/mcp.py                                                       |       85 |        1 |     99% |        91 |
| src/llm\_prompts/network.py                                                   |       36 |        0 |    100% |           |
| src/llm\_prompts/overlay\_merge.py                                            |       52 |        2 |     96% |   71, 109 |
| src/llm\_prompts/path\_migration.py                                           |      122 |        5 |     96% |63, 65, 91, 112-113 |
| src/llm\_prompts/plugins.py                                                   |      194 |       14 |     93% |47, 134-135, 139-140, 164-168, 184, 214, 243, 293, 303, 411, 467 |
| src/llm\_prompts/pr.py                                                        |      138 |        9 |     93% |107-123, 150, 291-292 |
| src/llm\_prompts/prompts/claude-code/skills/retrospective/extract\_signals.py |      181 |       97 |     46% |44-49, 54-69, 80-124, 186, 197, 200, 209, 254-264, 269-286, 297-332, 336 |
| src/llm\_prompts/prompts/shared/skills/eagle-vision/focus.py                  |      689 |       10 |     99% |108, 159, 271, 676, 690, 1214-1217, 1311 |
| src/llm\_prompts/prompts/shared/skills/git-usage/check\_repos.py              |       67 |       12 |     82% |41-42, 44, 63, 73-75, 95-96, 124-125, 159 |
| src/llm\_prompts/prompts/shared/skills/git-usage/inspect\_range.py            |       57 |        3 |     95% |59-60, 106 |
| src/llm\_prompts/prompts/shared/skills/git-usage/rewrite\_range.py            |       90 |        3 |     97% |61, 64, 201 |
| src/llm\_prompts/prompts/shared/skills/pr-review/filter\_findings.py          |       64 |        3 |     95% | 45-46, 91 |
| src/llm\_prompts/prompts/shared/skills/session-start/checklist.py             |       51 |        1 |     98% |        98 |
| src/llm\_prompts/prompts/shared/skills/tidy-code/check\_reduction.py          |       42 |        1 |     98% |        97 |
| src/llm\_prompts/prompts/shared/skills/todos/find\_todos.py                   |       44 |        7 |     84% |96-98, 103-105, 109 |
| src/llm\_prompts/python\_argv.py                                              |        5 |        0 |    100% |           |
| src/llm\_prompts/removed\_agents\_notice.py                                   |       14 |        0 |    100% |           |
| src/llm\_prompts/render\_template.py                                          |      180 |       14 |     92% |150, 455-456, 465-482, 494-498, 502 |
| src/llm\_prompts/repos.py                                                     |       13 |        0 |    100% |           |
| src/llm\_prompts/services.py                                                  |       13 |        0 |    100% |           |
| src/llm\_prompts/settings.py                                                  |       76 |        1 |     99% |       105 |
| src/llm\_prompts/settings\_app.py                                             |      327 |       16 |     95% |71, 83, 107, 125, 184-185, 215, 243, 274, 300, 305-306, 336, 340, 379, 534 |
| src/llm\_prompts/setup.py                                                     |      541 |       29 |     95% |222, 320-324, 335-339, 355-362, 407, 456, 477-478, 524-525, 826-827, 973-974, 1112-1115, 1145-1146, 1149, 1225-1226 |
| src/llm\_prompts/size\_guard.py                                               |      451 |       10 |     98% |363-364, 599-601, 636, 658, 662-664 |
| src/llm\_prompts/size\_limits.py                                              |       67 |        1 |     99% |       155 |
| src/llm\_prompts/size\_report.py                                              |      207 |        2 |     99% |  207, 209 |
| src/llm\_prompts/skill\_injection.py                                          |       37 |        2 |     95% |    33, 36 |
| src/llm\_prompts/squash\_subject.py                                           |        6 |        0 |    100% |           |
| src/llm\_prompts/telemetry.py                                                 |      167 |        2 |     99% |   400-401 |
| src/llm\_prompts/telemetry\_core.py                                           |      335 |       13 |     96% |78-79, 87-88, 227, 308-309, 496-497, 535-537, 620 |
| src/llm\_prompts/tool\_paths.py                                               |       26 |        0 |    100% |           |
| src/llm\_prompts/watch/\_\_init\_\_.py                                        |        0 |        0 |    100% |           |
| src/llm\_prompts/watch/core/\_\_init\_\_.py                                   |        0 |        0 |    100% |           |
| src/llm\_prompts/watch/core/condition.py                                      |       50 |        3 |     94% | 61, 88-89 |
| src/llm\_prompts/watch/core/registry.py                                       |       13 |        0 |    100% |           |
| src/llm\_prompts/watch/core/runner.py                                         |       91 |        1 |     99% |       100 |
| src/llm\_prompts/watch/core/source.py                                         |       29 |        0 |    100% |           |
| src/llm\_prompts/watch/core/store.py                                          |       61 |        1 |     98% |        43 |
| src/llm\_prompts/watch/sources/\_\_init\_\_.py                                |        0 |        0 |    100% |           |
| src/llm\_prompts/watch/sources/command.py                                     |       36 |        1 |     97% |        55 |
| src/llm\_prompts/watch/sources/github\_pr.py                                  |      215 |        9 |     96% |70, 105, 126, 219-223, 228 |
| src/llm\_prompts/watch/sources/github\_triage.py                              |      107 |        6 |     94% |136, 164, 241, 252-253, 255 |
| src/llm\_prompts/watch/sources/rest.py                                        |       20 |        2 |     90% |     27-28 |
| src/llm\_prompts/worktrees.py                                                 |       89 |        3 |     97% |119, 148-149 |
| tests/benchmark/\_\_init\_\_.py                                               |        0 |        0 |    100% |           |
| tests/benchmark/conftest.py                                                   |      192 |        0 |    100% |           |
| tests/benchmark/test\_bench\_agents.py                                        |       72 |        0 |    100% |           |
| tests/benchmark/test\_bench\_audit.py                                         |       81 |        0 |    100% |           |
| tests/benchmark/test\_bench\_cell.py                                          |      247 |        4 |     98% |216, 340, 345, 457 |
| tests/benchmark/test\_bench\_check\_sandbox.py                                |       59 |        0 |    100% |           |
| tests/benchmark/test\_bench\_checks.py                                        |      212 |        0 |    100% |           |
| tests/benchmark/test\_bench\_command.py                                       |      482 |        1 |     99% |       803 |
| tests/benchmark/test\_bench\_e2e.py                                           |       56 |       32 |     43% |38-40, 51-57, 61, 69-115 |
| tests/benchmark/test\_bench\_env.py                                           |       62 |        0 |    100% |           |
| tests/benchmark/test\_bench\_fail\_fast.py                                    |       42 |        0 |    100% |           |
| tests/benchmark/test\_bench\_fork\_cost.py                                    |       34 |        0 |    100% |           |
| tests/benchmark/test\_bench\_fork\_mode.py                                    |       39 |        0 |    100% |           |
| tests/benchmark/test\_bench\_guard\_pi.py                                     |       41 |        0 |    100% |           |
| tests/benchmark/test\_bench\_guard\_rules.py                                  |       17 |        0 |    100% |           |
| tests/benchmark/test\_bench\_live\_view.py                                    |       83 |        0 |    100% |           |
| tests/benchmark/test\_bench\_memory\_entry.py                                 |       43 |        0 |    100% |           |
| tests/benchmark/test\_bench\_memory\_metrics.py                               |       31 |        0 |    100% |           |
| tests/benchmark/test\_bench\_memory\_server.py                                |       87 |        1 |     99% |        86 |
| tests/benchmark/test\_bench\_paths.py                                         |       18 |        0 |    100% |           |
| tests/benchmark/test\_bench\_process.py                                       |      232 |        0 |    100% |           |
| tests/benchmark/test\_bench\_real\_sandbox.py                                 |       59 |       36 |     39% |40, 72, 75-76, 79, 84-91, 97-111, 117-135 |
| tests/benchmark/test\_bench\_repo\_checks.py                                  |      112 |        0 |    100% |           |
| tests/benchmark/test\_bench\_report.py                                        |      300 |        0 |    100% |           |
| tests/benchmark/test\_bench\_runner\_events.py                                |       81 |        0 |    100% |           |
| tests/benchmark/test\_bench\_sandbox\_policy.py                               |       78 |        0 |    100% |           |
| tests/benchmark/test\_bench\_scenarios.py                                     |      156 |        0 |    100% |           |
| tests/benchmark/test\_bench\_scheduler.py                                     |      351 |        0 |    100% |           |
| tests/benchmark/test\_bench\_tool\_dirs.py                                    |       36 |        0 |    100% |           |
| tests/benchmark/test\_bench\_types.py                                         |       21 |        0 |    100% |           |
| tests/benchmark/test\_bench\_variant.py                                       |      301 |        1 |     99% |       541 |
| tests/benchmark/traces.py                                                     |        3 |        0 |    100% |           |
| tests/conftest.py                                                             |      509 |       26 |     95% |178, 320-321, 324, 327, 330, 335, 391, 474-485, 490-492, 510-511, 525, 602-606, 698, 907, 947, 957, 1143, 1151 |
| tests/test\_auto\_update.py                                                   |      226 |        0 |    100% |           |
| tests/test\_build\_wave.py                                                    |      282 |        1 |     99% |       112 |
| tests/test\_check\_reduction\_script.py                                       |       61 |        0 |    100% |           |
| tests/test\_check\_repos\_script.py                                           |       67 |        0 |    100% |           |
| tests/test\_claude\_models.py                                                 |       25 |        0 |    100% |           |
| tests/test\_cli.py                                                            |     1259 |        1 |     99% |      1594 |
| tests/test\_cli\_uninstall.py                                                 |       15 |        0 |    100% |           |
| tests/test\_clones.py                                                         |      251 |        0 |    100% |           |
| tests/test\_commit\_guard.py                                                  |      481 |        7 |     99% |386-387, 404, 822-823, 835-836 |
| tests/test\_config\_edit.py                                                   |       99 |        0 |    100% |           |
| tests/test\_conftest.py                                                       |       94 |        4 |     96% |194-196, 209 |
| tests/test\_contribute.py                                                     |      499 |        0 |    100% |           |
| tests/test\_contribute\_worktrees.py                                          |     2461 |        0 |    100% |           |
| tests/test\_e2e\_git.py                                                       |      267 |        0 |    100% |           |
| tests/test\_extension\_factories.py                                           |       29 |        0 |    100% |           |
| tests/test\_filter\_findings\_script.py                                       |       73 |        0 |    100% |           |
| tests/test\_focus.py                                                          |     1056 |        1 |     99% |        52 |
| tests/test\_git\_snapshot.py                                                  |      168 |        0 |    100% |           |
| tests/test\_github\_api.py                                                    |      161 |        0 |    100% |           |
| tests/test\_handoff\_block.py                                                 |       14 |        0 |    100% |           |
| tests/test\_home.py                                                           |      204 |        0 |    100% |           |
| tests/test\_hooks.py                                                          |      851 |        0 |    100% |           |
| tests/test\_inspect\_range\_script.py                                         |       89 |        0 |    100% |           |
| tests/test\_install.py                                                        |     1808 |        0 |    100% |           |
| tests/test\_install\_agents.py                                                |      668 |        0 |    100% |           |
| tests/test\_install\_antigravity.py                                           |       62 |        4 |     94% |     20-23 |
| tests/test\_install\_claude.py                                                |      170 |        0 |    100% |           |
| tests/test\_install\_claude\_permissions.py                                   |      267 |        1 |     99% |       312 |
| tests/test\_install\_codex.py                                                 |      273 |        0 |    100% |           |
| tests/test\_install\_opencode.py                                              |       66 |        0 |    100% |           |
| tests/test\_install\_pi.py                                                    |     1967 |        1 |     99% |      2827 |
| tests/test\_jsonfile.py                                                       |       23 |        0 |    100% |           |
| tests/test\_main\_sync.py                                                     |      324 |        0 |    100% |           |
| tests/test\_manifest.py                                                       |       83 |        0 |    100% |           |
| tests/test\_mcp.py                                                            |       27 |        2 |     93% |     43-44 |
| tests/test\_network.py                                                        |       36 |        0 |    100% |           |
| tests/test\_overlay\_merge.py                                                 |       19 |        0 |    100% |           |
| tests/test\_path\_migration.py                                                |      270 |        0 |    100% |           |
| tests/test\_pi\_context\_rules.py                                             |       19 |        0 |    100% |           |
| tests/test\_pi\_extension\_factories.py                                       |        8 |        0 |    100% |           |
| tests/test\_pi\_permission\_seed.py                                           |       22 |        0 |    100% |           |
| tests/test\_plugins.py                                                        |      383 |        0 |    100% |           |
| tests/test\_pr.py                                                             |      163 |        0 |    100% |           |
| tests/test\_prompt\_checks\_entry\_points.py                                  |       13 |        0 |    100% |           |
| tests/test\_prompt\_sizes.py                                                  |      816 |        0 |    100% |           |
| tests/test\_removed\_agents\_notice.py                                        |       29 |        0 |    100% |           |
| tests/test\_render\_template.py                                               |      158 |        0 |    100% |           |
| tests/test\_retrospective\_extract.py                                         |       90 |        0 |    100% |           |
| tests/test\_review\_limit.py                                                  |       66 |        0 |    100% |           |
| tests/test\_rewrite\_range\_script.py                                         |       96 |        0 |    100% |           |
| tests/test\_services.py                                                       |       36 |        0 |    100% |           |
| tests/test\_session\_start\_checklist.py                                      |       38 |        0 |    100% |           |
| tests/test\_settings.py                                                       |       97 |        0 |    100% |           |
| tests/test\_settings\_app.py                                                  |      181 |        0 |    100% |           |
| tests/test\_setup.py                                                          |      515 |        0 |    100% |           |
| tests/test\_shell\_rules.py                                                   |       47 |        0 |    100% |           |
| tests/test\_size\_guard.py                                                    |      168 |        0 |    100% |           |
| tests/test\_size\_report.py                                                   |      254 |        0 |    100% |           |
| tests/test\_skill\_injection.py                                               |       36 |        0 |    100% |           |
| tests/test\_squash\_subject.py                                                |        7 |        0 |    100% |           |
| tests/test\_telemetry.py                                                      |      611 |        0 |    100% |           |
| tests/test\_telemetry\_core.py                                                |      273 |        1 |     99% |       128 |
| tests/test\_todos\_script.py                                                  |       88 |        0 |    100% |           |
| tests/test\_tool\_paths.py                                                    |       43 |        0 |    100% |           |
| tests/test\_uninstall.py                                                      |      186 |        0 |    100% |           |
| tests/test\_worker\_share.py                                                  |       74 |        0 |    100% |           |
| tests/test\_worktrees.py                                                      |       82 |        0 |    100% |           |
| tests/watch/sources/test\_github\_pr.py                                       |      345 |        0 |    100% |           |
| tests/watch/sources/test\_github\_triage.py                                   |       92 |        0 |    100% |           |
| tests/watch/test\_runner.py                                                   |      120 |        0 |    100% |           |
| tests/watch/test\_watch\_cli.py                                               |       59 |        0 |    100% |           |
| tests/worker\_share.py                                                        |       54 |        1 |     98% |        21 |
| **TOTAL**                                                                     | **40805** |  **848** | **98%** |           |


## Setup coverage badge

Below are examples of the badges you can use in your main branch `README` file.

### Direct image

[![Coverage badge](https://raw.githubusercontent.com/alexfayers/llm-prompts/python-coverage-comment-action-data/badge.svg)](https://htmlpreview.github.io/?https://github.com/alexfayers/llm-prompts/blob/python-coverage-comment-action-data/htmlcov/index.html)

This is the one to use if your repository is private or if you don't want to customize anything.

### [Shields.io](https://shields.io) Json Endpoint

[![Coverage badge](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/alexfayers/llm-prompts/python-coverage-comment-action-data/endpoint.json)](https://htmlpreview.github.io/?https://github.com/alexfayers/llm-prompts/blob/python-coverage-comment-action-data/htmlcov/index.html)

Using this one will allow you to [customize](https://shields.io/endpoint) the look of your badge.
It won't work with private repositories. It won't be refreshed more than once per five minutes.

### [Shields.io](https://shields.io) Dynamic Badge

[![Coverage badge](https://img.shields.io/badge/dynamic/json?color=brightgreen&label=coverage&query=%24.message&url=https%3A%2F%2Fraw.githubusercontent.com%2Falexfayers%2Fllm-prompts%2Fpython-coverage-comment-action-data%2Fendpoint.json)](https://htmlpreview.github.io/?https://github.com/alexfayers/llm-prompts/blob/python-coverage-comment-action-data/htmlcov/index.html)

This one will always be the same color. It won't work for private repos. I'm not even sure why we included it.

## What is that?

This branch is part of the
[python-coverage-comment-action](https://github.com/marketplace/actions/python-coverage-comment)
GitHub Action. All the files in this branch are automatically generated and may be
overwritten at any moment.