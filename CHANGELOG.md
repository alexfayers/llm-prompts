# Changelog

## [0.18.0](https://github.com/fayers-ai/prompts/compare/v0.17.0...v0.18.0) (2026-12-05)


### ⚠ BREAKING CHANGES

* remove the old-path fallbacks and add llm-prompts doctor ([#1381](https://github.com/fayers-ai/prompts/issues/1381))

### Features

* **afk:** make the lead fill free fork slots with open work ([#1409](https://github.com/fayers-ai/prompts/issues/1409)) ([9edba0b](https://github.com/fayers-ai/prompts/commit/9edba0b473fd460df51b23fd211200e2dc2271c4))
* **afk:** stay in AFK mode until the user says they are back ([#1361](https://github.com/fayers-ai/prompts/issues/1361)) ([9eb1e6a](https://github.com/fayers-ai/prompts/commit/9eb1e6a1b794c50939878d7582a27e3400e4801c))
* **afk:** track AFK state in a file and scale parallel limits ([#1493](https://github.com/fayers-ai/prompts/issues/1493)) ([882f0c1](https://github.com/fayers-ai/prompts/commit/882f0c14f9d22f13bf3e7d367bf99fafb45cbf88))
* **agents:** add coordinator model variants and low/mid/deep brain-level aliases ([#1512](https://github.com/fayers-ai/prompts/issues/1512)) ([8b1ed64](https://github.com/fayers-ai/prompts/commit/8b1ed640370ff0253887ac1e56e90e394317172d))
* **check:** lint prompt prose against the wording rules ([#1406](https://github.com/fayers-ai/prompts/issues/1406)) ([1e763ef](https://github.com/fayers-ai/prompts/commit/1e763ef01f3c9d0da36184632ab35afa7513778a))
* **check:** lint wrapped and repeated sentences ([#1412](https://github.com/fayers-ai/prompts/issues/1412)) ([baa7020](https://github.com/fayers-ai/prompts/commit/baa70208d7962a8c5516764e7738c51b466b788f))
* **checkpoint:** show a fold collapsed and keep only the newest summary ([#1397](https://github.com/fayers-ai/prompts/issues/1397)) ([108e3b1](https://github.com/fayers-ai/prompts/commit/108e3b1b6af86ba8258075b766b6b5d5ee1509e9))
* **claude-code:** add rules for Claude Code's Code Mode ([#1468](https://github.com/fayers-ai/prompts/issues/1468)) ([c736f7a](https://github.com/fayers-ai/prompts/commit/c736f7a4062984fc2a4bc886ba2bd4e1697838de))
* **claude:** add a consult tool to the fai mod ([#1437](https://github.com/fayers-ai/prompts/issues/1437)) ([2c7cab4](https://github.com/fayers-ai/prompts/commit/2c7cab4c0a7d7c1371c91919719fc3cf81767193))
* **claude:** add a fai mods plugin behind the claude.mods setting ([#1415](https://github.com/fayers-ai/prompts/issues/1415)) ([9eb5045](https://github.com/fayers-ai/prompts/commit/9eb50452e7fc265b8c784d0fad6b064f08b3dca2))
* **claude:** add a state command to the fai mod ([#1510](https://github.com/fayers-ai/prompts/issues/1510)) ([eb9c9a7](https://github.com/fayers-ai/prompts/commit/eb9c9a7b4fe374ce0b91421a03b0e8da1d1eb864))
* **claude:** add an asks command to the fai mod ([#1431](https://github.com/fayers-ai/prompts/issues/1431)) ([cb84461](https://github.com/fayers-ai/prompts/commit/cb84461514a7263ed7f672f762db666b0c87498a))
* **claude:** keep the no-yap mode in the fai mod ([#1429](https://github.com/fayers-ai/prompts/issues/1429)) ([1dfcb4e](https://github.com/fayers-ai/prompts/commit/1dfcb4e861f9a73733c61aaa0d63f9c53f28d0d0))
* **codemode:** reject MCP calls whose result has isError ([#1385](https://github.com/fayers-ai/prompts/issues/1385)) ([5470ddc](https://github.com/fayers-ai/prompts/commit/5470ddc195319b33bc879c45ef8e572ade4475b0))
* **contribute:** count a branch as landed when a main commit once held its content ([#1378](https://github.com/fayers-ai/prompts/issues/1378)) ([e01e1c1](https://github.com/fayers-ai/prompts/commit/e01e1c1ef668e34ee6179a109e1f5d531935240d))
* **contribute:** request a Copilot review when marking a PR ready ([#1402](https://github.com/fayers-ai/prompts/issues/1402)) ([45e5e37](https://github.com/fayers-ai/prompts/commit/45e5e37d6ed9356b566134781b6612de46d7c1d5))
* delete landed branches and leftover refs ([#1372](https://github.com/fayers-ai/prompts/issues/1372)) ([78f5ca9](https://github.com/fayers-ai/prompts/commit/78f5ca93a57e84cc7606ef1d630773d6fa69b636))
* **fork:** colour each outcome in the collapsed fork results view ([#1408](https://github.com/fayers-ai/prompts/issues/1408)) ([af3530f](https://github.com/fayers-ai/prompts/commit/af3530fd01e9759ef675a4118150039a7aa225a2))
* **fork:** pick a cold worker's model and role from an agent type ([#1395](https://github.com/fayers-ai/prompts/issues/1395)) ([5c1e3b8](https://github.com/fayers-ai/prompts/commit/5c1e3b87c6579384d1fc7ebaf338aee33858d9f2))
* **fork:** upgrade a finished reader to a writer with fork_resume role writer ([#1386](https://github.com/fayers-ai/prompts/issues/1386)) ([6920398](https://github.com/fayers-ai/prompts/commit/69203987a0a23e108398b2afa9727c5c9cc935f1))
* **guards:** block banned wording in commit, PR and issue text ([#1436](https://github.com/fayers-ai/prompts/issues/1436)) ([95a61f6](https://github.com/fayers-ai/prompts/commit/95a61f69d33de765177f9a4c1651df747551333f))
* **guards:** block git push while the agent gate finds quality problems ([#1439](https://github.com/fayers-ai/prompts/issues/1439)) ([dfae1f8](https://github.com/fayers-ai/prompts/commit/dfae1f8dcfb2df2319135b287324920258accc61))
* **guards:** block git stash in linked worktrees ([#1517](https://github.com/fayers-ai/prompts/issues/1517)) ([a77c597](https://github.com/fayers-ai/prompts/commit/a77c59765d2ea5a864835d22853c1c464b16dc1d))
* **guards:** block partial reads of skill and rule files ([#1462](https://github.com/fayers-ai/prompts/issues/1462)) ([79df319](https://github.com/fayers-ai/prompts/commit/79df3194723a8a3fa4e8a7c50b7112518ba7d700))
* **guards:** detect Gradle wrapper test runs ([#1376](https://github.com/fayers-ai/prompts/issues/1376)) ([734483d](https://github.com/fayers-ai/prompts/commit/734483db69a565b1232b6f1ac5049ccbfde8c0f0))
* **guards:** flag long files, duplicated code and test-heavy changes ([#1433](https://github.com/fayers-ai/prompts/issues/1433)) ([92aa33a](https://github.com/fayers-ai/prompts/commit/92aa33aa6874c62c10dcc2625ba65ab868408a89))
* **guards:** note code-quality findings after a file edit ([#1434](https://github.com/fayers-ai/prompts/issues/1434)) ([02e3a99](https://github.com/fayers-ai/prompts/commit/02e3a994d8f6785d5a79d129908dcc29f9eb7a49))
* **guards:** run the repo's eslint config on changed JS and TS files ([#1428](https://github.com/fayers-ai/prompts/issues/1428)) ([dc05c11](https://github.com/fayers-ai/prompts/commit/dc05c11df963ed1b219008b99926e041e31d6516))
* **guards:** run the repo's ruff config on changed Python files ([#1425](https://github.com/fayers-ai/prompts/issues/1425)) ([192b087](https://github.com/fayers-ai/prompts/commit/192b08786a3848dab14724b0f9f7d7ea13c28100))
* **guards:** skip test tools that are missing and detect more test setups ([#1369](https://github.com/fayers-ai/prompts/issues/1369)) ([db0b40b](https://github.com/fayers-ai/prompts/commit/db0b40b65db49334df6fd51307b92da5e9f67a12))
* **pi-context:** add a fork picker and live transcript view ([#1405](https://github.com/fayers-ai/prompts/issues/1405)) ([48b8a50](https://github.com/fayers-ai/prompts/commit/48b8a50ad182a04945d730433f75857f7d199f7d))
* **pi-context:** let a writer continue a branch that exists on origin ([#1531](https://github.com/fayers-ai/prompts/issues/1531)) ([52100aa](https://github.com/fayers-ai/prompts/commit/52100aad2f8ea58512fdf3b3c41401aba009a812))
* **pi-context:** name the PR's writer fork in a reviewer's done message ([#1508](https://github.com/fayers-ai/prompts/issues/1508)) ([c493028](https://github.com/fayers-ai/prompts/commit/c49302805e1997555e4e15540dae95164e88f323))
* **pi-context:** start queued forks in order of their cache deadline ([#1509](https://github.com/fayers-ai/prompts/issues/1509)) ([1c5db20](https://github.com/fayers-ai/prompts/commit/1c5db20c754a8184f4f8653474bca12e60fb5133))
* **pi-context:** steer a fork from its transcript view ([#1410](https://github.com/fayers-ai/prompts/issues/1410)) ([f86167c](https://github.com/fayers-ai/prompts/commit/f86167c017b082f1fc03701d12298ebf9735da3f))
* **pi-context:** stream a live fork's message in its transcript view ([#1414](https://github.com/fayers-ai/prompts/issues/1414)) ([fae83bb](https://github.com/fayers-ai/prompts/commit/fae83bb3135567393d75616f42ab01f769152910))
* **pi:** add a restart tool that resumes the session in the same Herdr pane ([#1375](https://github.com/fayers-ai/prompts/issues/1375)) ([a3096cf](https://github.com/fayers-ai/prompts/commit/a3096cfffdfc3ee662552df3fda8c819e6dde54e))
* **pi:** add a setting to keep Claude plugin skills out of pi ([#1465](https://github.com/fayers-ai/prompts/issues/1465)) ([b746228](https://github.com/fayers-ai/prompts/commit/b74622895c3bb70d1b8511f0a468c539eb94f43b))
* **pi:** add maintenance mode and flag doing asks with no live fork ([#1492](https://github.com/fayers-ai/prompts/issues/1492)) ([d20bc70](https://github.com/fayers-ai/prompts/commit/d20bc70aef3d61ce8bde205c3de96382ad35c0ad))
* **pi:** adopt newer pi markdown and settings features ([#1449](https://github.com/fayers-ai/prompts/issues/1449)) ([5011a9c](https://github.com/fayers-ai/prompts/commit/5011a9cb8615c80372c1e697b7c1a1f1a1e5633d))
* **pi:** dedupe repeated context into receipts ([#1486](https://github.com/fayers-ai/prompts/issues/1486)) ([64c1243](https://github.com/fayers-ai/prompts/commit/64c1243b2556d85c8e91aba36a4f7113c165bcfc))
* **pi:** flag stale asks outside maintenance mode ([#1513](https://github.com/fayers-ai/prompts/issues/1513)) ([dcf6a9c](https://github.com/fayers-ai/prompts/commit/dcf6a9c4c08e6a221aaa9127718733ec6e003786))
* **pi:** lay out the asks and work widgets as labelled, wrapped rows ([#1456](https://github.com/fayers-ai/prompts/issues/1456)) ([959e361](https://github.com/fayers-ai/prompts/commit/959e361956548624d8f10601e1b00d467d907b13))
* **pi:** link a fork to the work ask it staffs ([#1527](https://github.com/fayers-ai/prompts/issues/1527)) ([f3951a9](https://github.com/fayers-ai/prompts/commit/f3951a9b16568f7940b294cae566c1efbb0f7068))
* **pi:** make checkpoint advice rewind-only and add built-in rewind targets ([#1370](https://github.com/fayers-ai/prompts/issues/1370)) ([c4660b6](https://github.com/fayers-ai/prompts/commit/c4660b6aace4441f35d1e1fa8dac127c0b209ef1))
* **pi:** name a fork in a check-in each time its turns pass a limit ([#1551](https://github.com/fayers-ai/prompts/issues/1551)) ([fc14f92](https://github.com/fayers-ai/prompts/commit/fc14f92715cf64cd70a99f6a7863bc345717d2a7))
* **pi:** refuse a checkpoint summary longer than the steps it folds ([#1524](https://github.com/fayers-ai/prompts/issues/1524)) ([8381472](https://github.com/fayers-ai/prompts/commit/8381472afa0e1ada3b3480b9dd3848817f5c0cce))
* **pi:** reorder queued asks with work move ([#1453](https://github.com/fayers-ai/prompts/issues/1453)) ([4daed05](https://github.com/fayers-ai/prompts/commit/4daed05488ec1ecda169514d8606795fca3adf73))
* **pi:** restart pi with the args of its own resume command ([#1522](https://github.com/fayers-ai/prompts/issues/1522)) ([d1da2ea](https://github.com/fayers-ai/prompts/commit/d1da2eab7c953c8b7b5e89279ade2b9031ebece4))
* **pi:** resume lost forks after any reload or restart ([#1388](https://github.com/fayers-ai/prompts/issues/1388)) ([4ccea17](https://github.com/fayers-ai/prompts/commit/4ccea170cd5ed90ad0c2e20abe387812283360b8))
* **pi:** send an /answer reply as a steer, not a follow-up ([#1519](https://github.com/fayers-ai/prompts/issues/1519)) ([6ec8770](https://github.com/fayers-ai/prompts/commit/6ec8770914177b9e6efd08be8897579f300537db))
* **pi:** show a fork's agent type in the fork views ([#1458](https://github.com/fayers-ai/prompts/issues/1458)) ([8fc27ad](https://github.com/fayers-ai/prompts/commit/8fc27ad68d2cb23e9b278b968582fe790e7d5be7))
* **pi:** show the live token total and shorten the context-total footer ([#1530](https://github.com/fayers-ai/prompts/issues/1530)) ([0477b3e](https://github.com/fayers-ai/prompts/commit/0477b3eb6528f5bcde113cf62f1227c52e5c93a5))
* **pi:** tell the model when its reply breaks the wording rules ([#1440](https://github.com/fayers-ai/prompts/issues/1440)) ([215953b](https://github.com/fayers-ai/prompts/commit/215953b3920f5276dbe31c390dcbab9e7bd3d8c5))
* **pi:** tidy the asks and work widget headers and wrapping ([#1476](https://github.com/fayers-ai/prompts/issues/1476)) ([80b817d](https://github.com/fayers-ai/prompts/commit/80b817dbb8a04d0f944b934b72bcc421fa90e412))
* **quality:** decide per repo whether code-quality checks run ([#1411](https://github.com/fayers-ai/prompts/issues/1411)) ([f379873](https://github.com/fayers-ai/prompts/commit/f379873908033536ddb568dc1d9b4017068a2852))
* **quality:** flag new files in folders over the file limit ([#1518](https://github.com/fayers-ai/prompts/issues/1518)) ([7e7a4e9](https://github.com/fayers-ai/prompts/commit/7e7a4e9739cb3bfcfcfb84a44f3073fa0eb65d1a))
* remove the old-path fallbacks and add llm-prompts doctor ([#1381](https://github.com/fayers-ai/prompts/issues/1381)) ([aa0b5a2](https://github.com/fayers-ai/prompts/commit/aa0b5a2c31a27a19a15db928a9c4ab4631d01b64))
* **render:** load templates from the core and overlay prompt roots ([#1421](https://github.com/fayers-ai/prompts/issues/1421)) ([afeed2f](https://github.com/fayers-ai/prompts/commit/afeed2fd0daf69fae306eb850f66a05d92f794a1))
* **rules:** compact before a cache break or a long idle wait ([#1382](https://github.com/fayers-ai/prompts/issues/1382)) ([528188c](https://github.com/fayers-ai/prompts/commit/528188c1e85db0887ebcd958aeffefe959f11926))
* **rules:** make each pinned ask say exactly what it is ([#1448](https://github.com/fayers-ai/prompts/issues/1448)) ([2510628](https://github.com/fayers-ai/prompts/commit/25106280cd2765df860722a0bdc931665cfd7ac7))
* **settings:** edit settings in a plain keyboard list ([#1452](https://github.com/fayers-ai/prompts/issues/1452)) ([4e02b3c](https://github.com/fayers-ai/prompts/commit/4e02b3c1f9b51d40bb05183cc5ed1d2c33e2fbdf))
* **settings:** run the settings editor inline without header and footer ([#1491](https://github.com/fayers-ai/prompts/issues/1491)) ([28159a7](https://github.com/fayers-ai/prompts/commit/28159a767a752cea5aad402fcde098e057b51190))
* **settings:** show settings in collapsible groups with descriptions ([#1368](https://github.com/fayers-ai/prompts/issues/1368)) ([b8b2fb4](https://github.com/fayers-ai/prompts/commit/b8b2fb46710e37026e98d2ec78299f6a55817961))
* **setup:** accept an index package as a tool source ([#1417](https://github.com/fayers-ai/prompts/issues/1417)) ([43b60c0](https://github.com/fayers-ai/prompts/commit/43b60c0b244ff89bb3d2c67284cf04d95a0e35ae))
* **skills:** add the code-rules skill ([#1438](https://github.com/fayers-ai/prompts/issues/1438)) ([958704b](https://github.com/fayers-ai/prompts/commit/958704bbca71887ee36d97056b024dbdd1583616))
* **skills:** set issue fields and file under a parent issue ([#1464](https://github.com/fayers-ai/prompts/issues/1464)) ([43c1b9c](https://github.com/fayers-ai/prompts/commit/43c1b9cfab96f1d5adbea77763b3225da4fdacab))
* **telemetry:** count PRs opened with gh pr create from any agent ([#1393](https://github.com/fayers-ai/prompts/issues/1393)) ([e00e169](https://github.com/fayers-ai/prompts/commit/e00e1695bfa70cb90ba1c0d5cbfea96d99ae4423))
* **update:** log blocked and held automatic updates ([#1373](https://github.com/fayers-ai/prompts/issues/1373)) ([0edbf35](https://github.com/fayers-ai/prompts/commit/0edbf359e54bb6d59439bdda78407cd19cf9fff1))
* **watch:** report ci=cancelled for a cancelled run with no rerun ([#1536](https://github.com/fayers-ai/prompts/issues/1536)) ([9c13bea](https://github.com/fayers-ai/prompts/commit/9c13beade624f83a11e9a9382535bd1b5ac7dfb7))


### Bug Fixes

* **commit-guard:** require no test run for a commit after a git rm of the gate files ([#1403](https://github.com/fayers-ai/prompts/issues/1403)) ([2fc8d66](https://github.com/fayers-ai/prompts/commit/2fc8d66d80bcf9a21079609e5957c35624f6b1f5))
* **commit-guard:** require no test run on an orphan branch whose index has no gate file ([#1401](https://github.com/fayers-ai/prompts/issues/1401)) ([b9564b3](https://github.com/fayers-ai/prompts/commit/b9564b347cb5186aacddcd7f868b31fe1e2b0ca1))
* **contribute:** count a PR in the merge queue as auto-merge on ([#1488](https://github.com/fayers-ai/prompts/issues/1488)) ([247e47c](https://github.com/fayers-ai/prompts/commit/247e47c45ab89acb160731c062656d50a14beb46))
* **contribute:** retry a PR create until GitHub indexes the pushed branch ([#1534](https://github.com/fayers-ai/prompts/issues/1534)) ([0de91a5](https://github.com/fayers-ai/prompts/commit/0de91a5f2aa2ca9881036b54d2d820725e49ac55))
* **contribute:** say to rebase first when ready is blocked by conflicts ([#1528](https://github.com/fayers-ai/prompts/issues/1528)) ([94d38ac](https://github.com/fayers-ai/prompts/commit/94d38ac98bc3b7f8414811c1abda8655b496669e))
* **contribute:** stop requesting a Copilot review when marking a PR ready ([#1404](https://github.com/fayers-ai/prompts/issues/1404)) ([ba278c5](https://github.com/fayers-ai/prompts/commit/ba278c53fcf9903db411a6a25682badbc6318540))
* **guards:** close full-read guard gaps for redirects, rg -L, edits and rule dirs ([#1471](https://github.com/fayers-ai/prompts/issues/1471)) ([5dfb126](https://github.com/fayers-ai/prompts/commit/5dfb126884483507ac11d2ebcf0eec1e2bfb1352))
* **guards:** compare a renamed long file against its old path ([#1480](https://github.com/fayers-ai/prompts/issues/1480)) ([c12352b](https://github.com/fayers-ai/prompts/commit/c12352b32ada1bb0bb8a7e6f6dbbb0e29ed44335))
* **guards:** count a test run followed by any echo of its exit status (+2 more) ([#1540](https://github.com/fayers-ai/prompts/issues/1540)) ([c1d7fbf](https://github.com/fayers-ai/prompts/commit/c1d7fbfc896ce9e68040054276aa4604fefdf875))
* **guards:** count a test run that more steps follow after its echoed exit code ([#1487](https://github.com/fayers-ai/prompts/issues/1487)) ([44d3ab4](https://github.com/fayers-ai/prompts/commit/44d3ab48ce7ee72177b6cc6274cc65d68ee2f545))
* **guards:** count test runs behind an env prefix or an echoed "name $?" exit code ([#1479](https://github.com/fayers-ai/prompts/issues/1479)) ([f4d2e0b](https://github.com/fayers-ai/prompts/commit/f4d2e0b95daa23bf5efeddfe38054070005b83d4))
* **guards:** flag a long file only when the change grows it ([#1478](https://github.com/fayers-ai/prompts/issues/1478)) ([64a77b7](https://github.com/fayers-ai/prompts/commit/64a77b748d458523172d8c9c3f62972a0ab717d9))
* **guards:** flag quality findings only where the change adds them ([#1484](https://github.com/fayers-ai/prompts/issues/1484)) ([b29c02f](https://github.com/fayers-ai/prompts/commit/b29c02f3a628ca7daa6cb9368ab2db0322904227))
* **guards:** match gate files by exact name on case-insensitive filesystems ([#1525](https://github.com/fayers-ai/prompts/issues/1525)) ([d972881](https://github.com/fayers-ai/prompts/commit/d97288115f23431d7cb2ef38923921697c95e4cd))
* **guards:** skip linguist-generated files in the code-quality limits ([#1533](https://github.com/fayers-ai/prompts/issues/1533)) ([8880dde](https://github.com/fayers-ai/prompts/commit/8880ddecb97b14d3766950400adc0aceb5535991))
* **guards:** skip the test-ratio check below a source-line floor ([#1535](https://github.com/fayers-ai/prompts/issues/1535)) ([3dcd61f](https://github.com/fayers-ai/prompts/commit/3dcd61fb0cb22cf1bc999442923560a2fc169472))
* **guards:** stop ShellRules crashing on a 2&gt;&1 redirect ([#1511](https://github.com/fayers-ai/prompts/issues/1511)) ([04b50fd](https://github.com/fayers-ai/prompts/commit/04b50fd52ba4253c470d08a63a1484d0cf86604e))
* **handoff:** close the skill frontmatter on its own line ([#1497](https://github.com/fayers-ai/prompts/issues/1497)) ([c0863e8](https://github.com/fayers-ai/prompts/commit/c0863e82df907527314f39b095ad8638ef831ceb))
* **install:** follow a redirected home when PI_CODING_AGENT_DIR names the default pi dir ([#1506](https://github.com/fayers-ai/prompts/issues/1506)) ([43baca7](https://github.com/fayers-ai/prompts/commit/43baca753c9c3c7522b905a9a5f77257d0f0b2ea))
* **install:** keep and prune skill dirs the manifest lost ([#1499](https://github.com/fayers-ai/prompts/issues/1499)) ([955bd98](https://github.com/fayers-ai/prompts/commit/955bd98c25688ca8ddef8430160d00dc2cf4d70f))
* **install:** list pi models once and without the hook memory cap ([#1502](https://github.com/fayers-ai/prompts/issues/1502)) ([92e1acc](https://github.com/fayers-ai/prompts/commit/92e1accc6c1ab04481ccadefef8eaede03e6e51f))
* **install:** point to install --help instead of a hardcoded agent list ([#1416](https://github.com/fayers-ai/prompts/issues/1416)) ([86e3525](https://github.com/fayers-ai/prompts/commit/86e3525c7aa627c002ca958560888908b923bbe6))
* **just:** refuse pnpm install through a symlinked node_modules ([#1475](https://github.com/fayers-ai/prompts/issues/1475)) ([0fa989f](https://github.com/fayers-ai/prompts/commit/0fa989fbec2067bb2694f441e8fd5db1661c91eb))
* **pi-context:** count transcript and result_query lookups as inline work ([#1507](https://github.com/fayers-ai/prompts/issues/1507)) ([4104f38](https://github.com/fayers-ai/prompts/commit/4104f38e7b0ee7e097d37ab071abd9714927ae28))
* **pi-context:** keep a queued stub build's lock fresh ([#1470](https://github.com/fayers-ai/prompts/issues/1470)) ([ad38d97](https://github.com/fayers-ai/prompts/commit/ad38d9769543e7bc4d180c4585f2677adeedf5fb))
* **pi:** count a codemode script's own calls in the inline-work guard, not the codemode call ([#1544](https://github.com/fayers-ai/prompts/issues/1544)) ([ccaba34](https://github.com/fayers-ai/prompts/commit/ccaba34c531dd43818d3f86eeac2f9f2652cddb9))
* **pi:** count and label queued forks the same everywhere ([#1472](https://github.com/fayers-ai/prompts/issues/1472)) ([edabc52](https://github.com/fayers-ai/prompts/commit/edabc52ee1c393dd62e88fc1dd352b99df3b147c))
* **pi:** count team members toward the fork cap ([#1371](https://github.com/fayers-ai/prompts/issues/1371)) ([5a1efb8](https://github.com/fayers-ai/prompts/commit/5a1efb8291bafda944a6d3238818916b65d27d4a))
* **pi:** delete a landed fork branch whose commits the base or remote holds ([#1504](https://github.com/fayers-ai/prompts/issues/1504)) ([48dbf0c](https://github.com/fayers-ai/prompts/commit/48dbf0ce9990610df220d74f053d497f0b02c348))
* **pi:** drop the agent type when a fork becomes a writer ([#1467](https://github.com/fayers-ai/prompts/issues/1467)) ([3266b3a](https://github.com/fayers-ai/prompts/commit/3266b3abe93dcc08e55c2f4c289afc261aa58308))
* **pi:** keep mouse clicks and wheel working under Herdr ([#1505](https://github.com/fayers-ai/prompts/issues/1505)) ([6f8b8eb](https://github.com/fayers-ai/prompts/commit/6f8b8eb768d392a16abfeb843f2f4da074af51cc))
* **pi:** keep mouse tracking to button motion under Herdr ([#1443](https://github.com/fayers-ai/prompts/issues/1443)) ([ef93396](https://github.com/fayers-ai/prompts/commit/ef93396008e7eab1631d8172bf29eff74324176a))
* **pi:** let a click expand a checkpoint fold ([#1450](https://github.com/fayers-ai/prompts/issues/1450)) ([371ddaa](https://github.com/fayers-ai/prompts/commit/371ddaad74ba66a38b13fa24a8043bb750d0a09b))
* **pi:** let a warm fork read main's prompt cache when it lacks some of main's tools ([#1466](https://github.com/fayers-ai/prompts/issues/1466)) ([c0c3268](https://github.com/fayers-ai/prompts/commit/c0c326870e4f8d4882a9253978f5ef3b529fae66))
* **pi:** let pane-reaper see branches landed by a rebased squash or an older pull request ([#1463](https://github.com/fayers-ai/prompts/issues/1463)) ([b753a05](https://github.com/fayers-ai/prompts/commit/b753a05908c8b9e35b4101765a2554b419a64fb4))
* **pi:** let reader forks call sleep ([#1500](https://github.com/fayers-ai/prompts/issues/1500)) ([41e1100](https://github.com/fayers-ai/prompts/commit/41e11009d8d0cff2a8d282b1e8dc8f0537869e5b))
* **pi:** make fork counts and receipts match what forks do ([#1481](https://github.com/fayers-ai/prompts/issues/1481)) ([5d4080b](https://github.com/fayers-ai/prompts/commit/5d4080b15e1906d7f16f3cf6269d92dcd2d65a53))
* **pi:** name each task's memory project in compact_now summaries ([#1547](https://github.com/fayers-ai/prompts/issues/1547)) ([bd51179](https://github.com/fayers-ai/prompts/commit/bd51179a2e9baa815277223655dd7ca9cbf70f1d))
* **pi:** resume a fork over the context limit cold on a summary of its session ([#1549](https://github.com/fayers-ai/prompts/issues/1549)) ([26ea421](https://github.com/fayers-ai/prompts/commit/26ea42177dd7c6feab12ae646204c093ffc56c3c))
* **pi:** save only changed run fields and cache session name and branch reads ([#1501](https://github.com/fayers-ai/prompts/issues/1501)) ([c33ceaa](https://github.com/fayers-ai/prompts/commit/c33ceaa0dbdc7da37b951f144e505b7b6e8bbfee))
* **pi:** send each fork result line to main once ([#1548](https://github.com/fayers-ai/prompts/issues/1548)) ([30207a4](https://github.com/fayers-ai/prompts/commit/30207a45cc3aa83feeaf436cf8c97eeb4005117e))
* **pi:** start a writer in a free directory and reuse a kept branch the base contains ([#1532](https://github.com/fayers-ai/prompts/issues/1532)) ([4c862ed](https://github.com/fayers-ai/prompts/commit/4c862ed38f54ed5405766ddbe499980baba58fd5))
* **pi:** stop background forks from lagging the main session UI ([#1364](https://github.com/fayers-ai/prompts/issues/1364)) ([fb34612](https://github.com/fayers-ai/prompts/commit/fb346123afb9da0d61ed70643e4b1c87c683a7ef))
* **pi:** stop pane-reaper removing worktrees on weak or stacked evidence ([#1473](https://github.com/fayers-ai/prompts/issues/1473)) ([72b8280](https://github.com/fayers-ai/prompts/commit/72b8280e5a5e4d2f1fd391a112b8960e965ebeab))
* **quality:** count a long Python file as grown only when it gains non-import statements ([#1526](https://github.com/fayers-ai/prompts/issues/1526)) ([0672705](https://github.com/fayers-ai/prompts/commit/0672705714fa9a756701a15f6c07628b2c0b4ad6))
* **quality:** name the grown size in the long-file message ([#1550](https://github.com/fayers-ai/prompts/issues/1550)) ([0d2e626](https://github.com/fayers-ai/prompts/commit/0d2e626b8ca1287875b8691220b5e05d7ae0b419))
* **quality:** skip duplicate check without pylint, fail ascii check on git errors ([#1469](https://github.com/fayers-ai/prompts/issues/1469)) ([6c7d4a0](https://github.com/fayers-ai/prompts/commit/6c7d4a08da20cb33b9e5cbb7ad57f92fae63c0bc))
* **retrospective:** drop the renamed tool-failure note from error texts ([#1392](https://github.com/fayers-ai/prompts/issues/1392)) ([2ddf96b](https://github.com/fayers-ai/prompts/commit/2ddf96b1fd4fe248b83080b1e5bea52f99f81fad))
* **setup:** reinstall only git dependencies a tool needs at runtime ([#1383](https://github.com/fayers-ai/prompts/issues/1383)) ([6ad1495](https://github.com/fayers-ai/prompts/commit/6ad1495113e7fe81036977069197b42483be18e5))
* **skills:** compress the issue rules under pi's collection size ([#1477](https://github.com/fayers-ai/prompts/issues/1477)) ([b366edf](https://github.com/fayers-ai/prompts/commit/b366edf9ccf61a0daa881b15604cedbdaae39d4b))
* **sync:** label a reviewed PR before marking it ready ([#1420](https://github.com/fayers-ai/prompts/issues/1420)) ([c7e589f](https://github.com/fayers-ai/prompts/commit/c7e589f0e6855bd3f9d9220163fcc8d975a6123c))
* **sync:** label a reviewed PR that sync adopts ([#1422](https://github.com/fayers-ai/prompts/issues/1422)) ([1ae716b](https://github.com/fayers-ai/prompts/commit/1ae716bafe111bc01753a9e587e140ee53d6ec27))
* **telemetry:** link events to their install's PostHog person ([#1441](https://github.com/fayers-ai/prompts/issues/1441)) ([cb50c09](https://github.com/fayers-ai/prompts/commit/cb50c0971c31b51b04e1d5cc59b17d4326e09805))
* **telemetry:** stop sending unknown or other for known values ([#1396](https://github.com/fayers-ai/prompts/issues/1396)) ([67957a3](https://github.com/fayers-ai/prompts/commit/67957a3abad18ea67c7e758c86fbff11f7947708))
* **tests:** keep tests independent of the caller's hook server and clock ([#1454](https://github.com/fayers-ai/prompts/issues/1454)) ([221321d](https://github.com/fayers-ai/prompts/commit/221321d619fd30dcea9461d7bd8eeeec9d83793b))
* **tests:** remove test temp dirs and fail the run when one is left ([#1474](https://github.com/fayers-ai/prompts/issues/1474)) ([cb3ad37](https://github.com/fayers-ai/prompts/commit/cb3ad377c426b1d9bcc2e89dd42844dca84839d5))
* **tests:** stop the quality-limits tests failing when a second passes after the commit ([#1503](https://github.com/fayers-ai/prompts/issues/1503)) ([c776dbe](https://github.com/fayers-ai/prompts/commit/c776dbef8a48f95c2ea455e060af4a0b39979ee9))
* **update:** reinstall a directory pi extension with update --only ([#1394](https://github.com/fayers-ai/prompts/issues/1394)) ([f54d34b](https://github.com/fayers-ai/prompts/commit/f54d34b6ae7a2c831175d1828a28aebd69bfc475))
* **update:** save a local commit on a branch when its reworded squash merge landed ([#1366](https://github.com/fayers-ai/prompts/issues/1366)) ([22877f5](https://github.com/fayers-ai/prompts/commit/22877f54ed4dc7020a9835ab0ba429493e6e8458))
* **update:** warn when the mcp-memory restart fails or hangs ([#1362](https://github.com/fayers-ai/prompts/issues/1362)) ([f1bf266](https://github.com/fayers-ai/prompts/commit/f1bf266684129a3d7eeeb9ac60ae110b1d206701))
* **watch:** count Copilot review comments in the gh-pr comments field ([#1399](https://github.com/fayers-ai/prompts/issues/1399)) ([92b2d86](https://github.com/fayers-ai/prompts/commit/92b2d862d9f8de279ee541834ea29895d99f4d22))
* **watch:** leave dependency-dashboard issues out of gh-issue discovery ([#1538](https://github.com/fayers-ai/prompts/issues/1538)) ([5fa5492](https://github.com/fayers-ai/prompts/commit/5fa54921a0a45be660a2479834a760c006bd9b68))
* **watch:** skip the PR author's review-thread replies in gh-pr comments ([#1451](https://github.com/fayers-ai/prompts/issues/1451)) ([57792cc](https://github.com/fayers-ai/prompts/commit/57792ccfb061cfe8c39a39ca7577bb99566b5b14))


### Performance Improvements

* **hooks:** defer imports only some hook events need ([#1413](https://github.com/fayers-ai/prompts/issues/1413)) ([4e80189](https://github.com/fayers-ai/prompts/commit/4e80189ed7f65f33918fb949139fd84829d5a032))
* **hooks:** defer the sync module import in the commit guard ([#1423](https://github.com/fayers-ai/prompts/issues/1423)) ([d51c944](https://github.com/fayers-ai/prompts/commit/d51c944c921e33f7664859a77bcb93552cd39168))
* **hooks:** load the hook plugins without the benchmark, install or jinja2 modules ([#1516](https://github.com/fayers-ai/prompts/issues/1516)) ([22d5f99](https://github.com/fayers-ai/prompts/commit/22d5f99900bae5da2cc52618a9bf170fdd7991a3))
* **install:** cut Claude Code startup tokens from custom-gated rules and agent variants ([#1457](https://github.com/fayers-ai/prompts/issues/1457)) ([9c12d0c](https://github.com/fayers-ai/prompts/commit/9c12d0c7449ee971e43b922fa4051717ffc47488))
* **just:** give test runs at most half the host's cores ([#1514](https://github.com/fayers-ai/prompts/issues/1514)) ([7725cc5](https://github.com/fayers-ai/prompts/commit/7725cc5f85641e9dbeb0a2337fa88605811e928e))
* **just:** run checks at low priority ([#1418](https://github.com/fayers-ai/prompts/issues/1418)) ([7393bef](https://github.com/fayers-ai/prompts/commit/7393bef142c74df84e43ea2e7a910e166055a6f3))
* **pi:** cache context usage between footer renders ([#1447](https://github.com/fayers-ai/prompts/issues/1447)) ([756d7ba](https://github.com/fayers-ai/prompts/commit/756d7ba213d9b78188c07f6487144486c7bea436))
* **pi:** reuse the session branch and entries between events ([#1442](https://github.com/fayers-ai/prompts/issues/1442)) ([38158f8](https://github.com/fayers-ai/prompts/commit/38158f89b1caaaaf428bbfa58882b9df91cf9dbc))
* **pi:** skip repeat git calls for unchanged worktrees in pane-reaper ([#1445](https://github.com/fayers-ai/prompts/issues/1445)) ([9fc0aad](https://github.com/fayers-ai/prompts/commit/9fc0aad274db8cdac36cd6162bd3f1ee3d7a8d58))
* **prompts:** move hook remedies into the hook messages ([#1498](https://github.com/fayers-ai/prompts/issues/1498)) ([659b245](https://github.com/fayers-ai/prompts/commit/659b245b62259d6180246d8fec51faab477fb861))
* **prompts:** move the reflection process into a session-end part ([#1521](https://github.com/fayers-ai/prompts/issues/1521)) ([7504f60](https://github.com/fayers-ai/prompts/commit/7504f606f1b0f0e10adc6487158b67bad7688290))
* **prompts:** move the side-request procedure into a todos skill part ([#1520](https://github.com/fayers-ai/prompts/issues/1520)) ([e07dac6](https://github.com/fayers-ai/prompts/commit/e07dac66f4a6fa2ce663351672716a6a0524588f))


### Miscellaneous Chores

* check dead code, duplicates, unused TS and non-ascii code ([#1459](https://github.com/fayers-ai/prompts/issues/1459)) ([28e7619](https://github.com/fayers-ai/prompts/commit/28e761900212f8d3088c62bb49d1550a41b18be6))
* **deps:** group and update pi-coding-agent, pi-ai and pi-tui ([#1363](https://github.com/fayers-ai/prompts/issues/1363)) ([aa51534](https://github.com/fayers-ai/prompts/commit/aa515340eff39add86f46e6a317be3bba88103e5))
* **deps:** update all non-major dependencies ([#1494](https://github.com/fayers-ai/prompts/issues/1494)) ([5dafb27](https://github.com/fayers-ai/prompts/commit/5dafb27feea4a3bda2a170b3ef5ace590018402e))
* format the synced shared tool paths test with ruff ([#1390](https://github.com/fayers-ai/prompts/issues/1390)) ([f392654](https://github.com/fayers-ai/prompts/commit/f392654b9372d1f2451d36d14f87477f52931c41))
* lint unused arguments and commented-out code ([#1461](https://github.com/fayers-ai/prompts/issues/1461)) ([4ca0c58](https://github.com/fayers-ai/prompts/commit/4ca0c5824d9793fbee4c17dc77a172adbb3aa2dd))

## [0.17.0](https://github.com/fayers-ai/prompts/compare/v0.16.0...v0.17.0) (2026-12-04)


### ⚠ BREAKING CHANGES

* **pi:** remove TowerDo ([#1240](https://github.com/fayers-ai/prompts/issues/1240))

### Features

#### benchmark

* answer ask_user in pi cells with a model playing the user ([#1352](https://github.com/fayers-ai/prompts/issues/1352)) ([d9e0783](https://github.com/fayers-ai/prompts/commit/d9e07838fe2e3f7f810e36baa3e8d640dc951389))
* answer AskUserQuestion in claude cells with a model playing the user ([#1355](https://github.com/fayers-ai/prompts/issues/1355)) ([117284c](https://github.com/fayers-ai/prompts/commit/117284c6b48b660f8f442e23af4a3c54161982dc))
* count the user model's tokens and cost in pi cell totals ([#1353](https://github.com/fayers-ai/prompts/issues/1353)) ([494c8f1](https://github.com/fayers-ai/prompts/commit/494c8f17260ef2be9ad6e715d7bf97a8c016cb57))
* default A to the latest release ([#1271](https://github.com/fayers-ai/prompts/issues/1271)) ([f57640a](https://github.com/fayers-ai/prompts/commit/f57640a946675d831327df85a1a66798f6ed4541))
* let a judge see the text before the first tool call ([#1223](https://github.com/fayers-ai/prompts/issues/1223)) ([630af79](https://github.com/fayers-ai/prompts/commit/630af79de90b30fa8c618a311fe1b53166537bec))

#### checkpoint

* tell a main session once to rewind, then compact, past a context ceiling ([#1297](https://github.com/fayers-ai/prompts/issues/1297)) ([d98c126](https://github.com/fayers-ai/prompts/commit/d98c126063c66e69f8f0c66a306f856d486f8c9e))

#### context-fold

* fold a fork report read with result_fetch to its OUTCOME line ([#1304](https://github.com/fayers-ai/prompts/issues/1304)) ([5861a5d](https://github.com/fayers-ai/prompts/commit/5861a5dbbc83fd13ff5988c1b4bf3b7bf43ea42a))

#### contribute

* mark a PR ready once CI passes and only dependencies block it ([#1146](https://github.com/fayers-ai/prompts/issues/1146)) ([5d385b9](https://github.com/fayers-ai/prompts/commit/5d385b9973a69fc531177f683431847a1478e166))
* open reviewed PRs ready and force-push to own non-draft PRs ([#1289](https://github.com/fayers-ai/prompts/issues/1289)) ([7efbcc1](https://github.com/fayers-ai/prompts/commit/7efbcc1728883553da6fc7aacf3f2a8a5bc42d73))

#### guards

* block a PR push without a clean review of its diff ([#1281](https://github.com/fayers-ai/prompts/issues/1281)) ([8ee9147](https://github.com/fayers-ai/prompts/commit/8ee914776a26f20800b980fc7c052e1c8a13fc4b))
* leave queued PRs out of the review limit ([#1235](https://github.com/fayers-ai/prompts/issues/1235)) ([40c1710](https://github.com/fayers-ai/prompts/commit/40c1710d3746c085f58d357949c59086fc6f57f7))

#### hooks

* reinstall and size-check prompt files a shell call changes ([#1358](https://github.com/fayers-ai/prompts/issues/1358)) ([e00b35b](https://github.com/fayers-ai/prompts/commit/e00b35bb28948c2221dd22df52e4d40309764a09))

#### install

* install every tool from a local clone ([#1351](https://github.com/fayers-ai/prompts/issues/1351)) ([75848d9](https://github.com/fayers-ai/prompts/commit/75848d9540aa22fa78eb9ee20c13197bf2a116a9))
* repair a broken install from the saved copy or local clone ([#1345](https://github.com/fayers-ai/prompts/issues/1345)) ([31da09d](https://github.com/fayers-ai/prompts/commit/31da09d8e5643688d619e1a85891df9f2f5056dc))

#### pi-context

* block inline work in main after a few calls without a fork or checkpoint ([#1302](https://github.com/fayers-ai/prompts/issues/1302)) ([362acac](https://github.com/fayers-ai/prompts/commit/362acac4b85390c7d87ca6eab5d94f6fdc30982b))
* give readers and writers compact_now and consult ([#1228](https://github.com/fayers-ai/prompts/issues/1228)) ([b9f29d6](https://github.com/fayers-ai/prompts/commit/b9f29d67d0847f3826a974dc3c1ef6697024f452))

#### pi

* collapse the fork list to a summary line ([#1219](https://github.com/fayers-ai/prompts/issues/1219)) ([903fb87](https://github.com/fayers-ai/prompts/commit/903fb87f4bcfe300416a9091eafccb29fc481433))
* compact instead of offering a handoff ([#1184](https://github.com/fayers-ai/prompts/issues/1184)) ([04f8f6b](https://github.com/fayers-ai/prompts/commit/04f8f6b67cd2dc2708a218a47eb261cc47312ba3))
* keep goals and in-progress tasks across compaction ([#1256](https://github.com/fayers-ai/prompts/issues/1256)) ([0b5a2ca](https://github.com/fayers-ai/prompts/commit/0b5a2ca4488ca2559caee77d3b7af0072e1c3eb4))
* let readers call MCP tools named with get, list, search or describe ([#1260](https://github.com/fayers-ai/prompts/issues/1260)) ([aa19d27](https://github.com/fayers-ai/prompts/commit/aa19d270454e6db5720a942d275dcb0677952f75))
* let writer forks use every tool main has but the fork and ask tools ([#1300](https://github.com/fayers-ai/prompts/issues/1300)) ([bd6f628](https://github.com/fayers-ai/prompts/commit/bd6f62817f004f8bb1570895263652f6a155e39f))
* offer an ask's options when the user answers it ([#1325](https://github.com/fayers-ai/prompts/issues/1325)) ([f63ac65](https://github.com/fayers-ai/prompts/commit/f63ac65657ea44872d3a0be7bcdc4b0cf2443d8b))
* queue a herdr prompt while the user is typing (+2 more) ([#1278](https://github.com/fayers-ai/prompts/issues/1278)) ([06dbee6](https://github.com/fayers-ai/prompts/commit/06dbee60b5cc898b8cdb3e6fc751c25fe8c72a09))
* remove TowerDo ([#1240](https://github.com/fayers-ai/prompts/issues/1240)) ([07206a6](https://github.com/fayers-ai/prompts/commit/07206a6fea0a9d99562065056704124c49e49281))
* show the fork results digest in fewer rows (+1 more) ([#1180](https://github.com/fayers-ai/prompts/issues/1180)) ([1235739](https://github.com/fayers-ai/prompts/commit/123573998eaa7ba9e3a5c5a5b232fa39319e6dfd))

#### prompts

* let agents run without needless asks or approval prompts ([#1141](https://github.com/fayers-ai/prompts/issues/1141)) ([15b8f15](https://github.com/fayers-ai/prompts/commit/15b8f159b1c0eeff5d82aabf8cf4c8caf88dab88))

#### retrospective

* record error text and drop hook feedback ([#1253](https://github.com/fayers-ai/prompts/issues/1253)) ([2e96f0e](https://github.com/fayers-ai/prompts/commit/2e96f0eaf2f3e56df91e2099aaaa697842d5e127))

#### rules

* cap and queue user asks with the work tool ([#1284](https://github.com/fayers-ai/prompts/issues/1284)) ([a18ca59](https://github.com/fayers-ai/prompts/commit/a18ca59d7bbed96ba6c4b864acc341e36d9f00ed))
* pi watchers that need no action do not wake a turn ([#1182](https://github.com/fayers-ai/prompts/issues/1182)) ([5811ce5](https://github.com/fayers-ai/prompts/commit/5811ce5cd0e6669c9a4cc3c9df44e469bb75edaf))
* prefer the simplest design ([#1266](https://github.com/fayers-ai/prompts/issues/1266)) ([1195129](https://github.com/fayers-ai/prompts/commit/11951296aef5ee65dcb1953e6ce8f78c3e160986))

#### settings

* show and edit the settings of every tool ([#1357](https://github.com/fayers-ai/prompts/issues/1357)) ([5c130d9](https://github.com/fayers-ai/prompts/commit/5c130d9ea1e9615e76077ab479b981598e6f9716))

#### setup

* install only from local clones ([#1354](https://github.com/fayers-ai/prompts/issues/1354)) ([bb66858](https://github.com/fayers-ai/prompts/commit/bb668584a89206d0189df3608aabfbc750a83218))
* move a git source with a ref to a clone and stop when one cannot move ([#1350](https://github.com/fayers-ai/prompts/issues/1350)) ([2207097](https://github.com/fayers-ai/prompts/commit/2207097eeb5f202c6229b5da915032b053e6c587))
* restore the previous tool env when an update fails ([#1252](https://github.com/fayers-ai/prompts/issues/1252)) ([2cf6fd9](https://github.com/fayers-ai/prompts/commit/2cf6fd9c4efaf1bb76d7df3a6b71e93b37e74978))

#### skills

* set the issue type instead of a type label ([#1282](https://github.com/fayers-ai/prompts/issues/1282)) ([38b9390](https://github.com/fayers-ai/prompts/commit/38b939021a055f7c471b3527ad2eed644a581976))

#### telemetry

* name the frontend in the session_end event ([#1245](https://github.com/fayers-ai/prompts/issues/1245)) ([7e8aca3](https://github.com/fayers-ai/prompts/commit/7e8aca33c128347f47a92deebb360a91f03807f1))
* report GPT models as their own tier ([#1254](https://github.com/fayers-ai/prompts/issues/1254)) ([5247a20](https://github.com/fayers-ai/prompts/commit/5247a2075901ad23baa5f0c8b3f47d23209ffa41))

#### update

* hold only the checkout a session uses in the automatic update ([#1348](https://github.com/fayers-ai/prompts/issues/1348)) ([d2fdf9c](https://github.com/fayers-ai/prompts/commit/d2fdf9c153728c908b8bc688aee2e00795099a2a))
* report the seconds of each update stage in telemetry ([#1332](https://github.com/fayers-ai/prompts/issues/1332)) ([6d280e0](https://github.com/fayers-ai/prompts/commit/6d280e05e364f53e90680d1dd35bccf9507466eb))
* say why auto-update was skipped and show branch versions ([#1327](https://github.com/fayers-ai/prompts/issues/1327)) ([cf03049](https://github.com/fayers-ai/prompts/commit/cf03049f84abbbb52e9e0c15ddd4b0d9235d9e1e))
* sync local commits and edits in the automatic update ([#1347](https://github.com/fayers-ai/prompts/issues/1347)) ([b41e508](https://github.com/fayers-ai/prompts/commit/b41e508d550f8788cc2760762d7703d3b099f331))

#### watch

* add a gh-issue source ([#1323](https://github.com/fayers-ai/prompts/issues/1323)) ([cdcc4a5](https://github.com/fayers-ai/prompts/commit/cdcc4a58fce0ee868d12a8196981b0e861091d1b))
* report PR branch, draft, auto-merge, ready and approval state ([#1317](https://github.com/fayers-ai/prompts/issues/1317)) ([6094820](https://github.com/fayers-ai/prompts/commit/6094820ab684e6b31ed6278f007bc54249e3c834))


### Bug Fixes

#### cache-warming

* keep pi's warming decision mid-run ([#1293](https://github.com/fayers-ai/prompts/issues/1293)) ([4410203](https://github.com/fayers-ai/prompts/commit/4410203093dabf249f932864990c869e4e23b6aa))

#### checkpoint

* count nudge tokens since the last checkpoint call, across user messages ([#1301](https://github.com/fayers-ai/prompts/issues/1301)) ([d5e282b](https://github.com/fayers-ai/prompts/commit/d5e282b0fdc3f27d2e1f1fd6833dbabeec5cfea2))

#### ci

* pass the org app secrets to the dependencies workflow ([#1233](https://github.com/fayers-ai/prompts/issues/1233)) ([f63928a](https://github.com/fayers-ai/prompts/commit/f63928acf017df556fe6d23f49f1513a571b7e00))

#### commit-guard

* check the review receipts filter_findings.py stores ([#1346](https://github.com/fayers-ai/prompts/issues/1346)) ([2f713de](https://github.com/fayers-ai/prompts/commit/2f713dee8e28554374c6cec8dbdc1fdfe1eb6f60))
* count a filter call only when it prints its own last line ([#1343](https://github.com/fayers-ai/prompts/issues/1343)) ([f6f5b55](https://github.com/fayers-ai/prompts/commit/f6f5b559b6faf8cd946b3f5b7662da747b5beafc))
* count every filter_findings.py call in one shell line ([#1341](https://github.com/fayers-ai/prompts/issues/1341)) ([3de8029](https://github.com/fayers-ai/prompts/commit/3de8029481f78f7da12490524395a7d82ed6176b))

#### contribute

* drop recorded branches whose PR merged or closed ([#1229](https://github.com/fayers-ai/prompts/issues/1229)) ([49ce2ed](https://github.com/fayers-ai/prompts/commit/49ce2edf6c31a8a0617610e12f8b1cd01bad42ed))
* restore a recorded branch that went missing ([#1225](https://github.com/fayers-ai/prompts/issues/1225)) ([d24f145](https://github.com/fayers-ai/prompts/commit/d24f145a5c43e7d72b909e6aebb810c294a9989d))
* use the remote's default branch as the base ref ([#1264](https://github.com/fayers-ai/prompts/issues/1264)) ([8c2781a](https://github.com/fayers-ai/prompts/commit/8c2781a23c0ce68616fe7f21f03790b947c59519))

#### guards

* count a git add before a commit with a heredoc message ([#1349](https://github.com/fayers-ai/prompts/issues/1349)) ([7a80cd5](https://github.com/fayers-ai/prompts/commit/7a80cd51fde9df32a5680fbf66b18127974c9ef3))
* count a locked uv run as the test gate ([#1324](https://github.com/fayers-ai/prompts/issues/1324)) ([5c7ce5a](https://github.com/fayers-ai/prompts/commit/5c7ce5af920a14c0e583f560a7c898180ae14e52))
* count a passing test run after timeout options or an earlier command ([#1246](https://github.com/fayers-ai/prompts/issues/1246)) ([da46071](https://github.com/fayers-ai/prompts/commit/da460715c44c22725f3fdde1d4b81a3e479b0a31))
* credit a git add before a commit that a pipeline follows ([#1248](https://github.com/fayers-ai/prompts/issues/1248)) ([8a5ce48](https://github.com/fayers-ai/prompts/commit/8a5ce488ff8f0dd7caf54d0343d25ca043f9678d))
* name only the fixes still unstaged when blocking a commit ([#1244](https://github.com/fayers-ai/prompts/issues/1244)) ([55d2ddb](https://github.com/fayers-ai/prompts/commit/55d2ddb1d61013d15d70aa01cd1cc81afa596e84))
* name the tool to use in shell rule blocks ([#1214](https://github.com/fayers-ai/prompts/issues/1214)) ([625e302](https://github.com/fayers-ai/prompts/commit/625e302e4682b1f6a615a82b4be10da0b770fa17))
* say to stage unstaged fixes in the commit shell call ([#1258](https://github.com/fayers-ai/prompts/issues/1258)) ([b0fbd53](https://github.com/fayers-ai/prompts/commit/b0fbd5373bc860083819a89815930310584e6e62))
* skip files a test run only touched when naming its fixes ([#1186](https://github.com/fayers-ai/prompts/issues/1186)) ([4ae0404](https://github.com/fayers-ai/prompts/commit/4ae0404f58ecba5988a2a889226bcd641277df0f))

#### lead

* the lead's watch resumes the pi owner instead of a fork watch ([#1312](https://github.com/fayers-ai/prompts/issues/1312)) ([af28a8b](https://github.com/fayers-ai/prompts/commit/af28a8b963e6d632c61a6eff98833ff1691249da))

#### pi-context

* count every delegate in the tree against the fork limit ([#1303](https://github.com/fayers-ai/prompts/issues/1303)) ([7f38552](https://github.com/fayers-ai/prompts/commit/7f38552271a9b5195bab441607dd3177501f8a93))
* keep registry methods current across a reload ([#1307](https://github.com/fayers-ai/prompts/issues/1307)) ([10a3130](https://github.com/fayers-ai/prompts/commit/10a3130c06c3e9aa8871af1aa98f9e5a4b46557f))
* let readers keep the read-only tools of a server the readMcp setting names ([#1310](https://github.com/fayers-ai/prompts/issues/1310)) ([900709b](https://github.com/fayers-ai/prompts/commit/900709be1d13408a3771649c9161d4767360f937))
* stop nudging delegates to reply while their forks run ([#1262](https://github.com/fayers-ai/prompts/issues/1262)) ([59620e0](https://github.com/fayers-ai/prompts/commit/59620e08569bc649e874dda10772f38301779901))

#### pi

* freeze built-in system prompt sections after the first system message ([#1299](https://github.com/fayers-ai/prompts/issues/1299)) ([5639b78](https://github.com/fayers-ai/prompts/commit/5639b788e0fea44e3dfdc97e7eb12c45603c5b9d))
* give a delegate its own continue message after compact_now ([#1339](https://github.com/fayers-ai/prompts/issues/1339)) ([d7a282a](https://github.com/fayers-ai/prompts/commit/d7a282a96eb4f8540cb3b5c53d1d3109d7b63dce))
* give a writer a free fork branch when another fork kept its name ([#1319](https://github.com/fayers-ai/prompts/issues/1319)) ([e92f9d9](https://github.com/fayers-ai/prompts/commit/e92f9d9387d760e84e9120e350f068fdc46e8b58))
* keep earlier folds when a rewind folds them again ([#1222](https://github.com/fayers-ai/prompts/issues/1222)) ([e84e54f](https://github.com/fayers-ai/prompts/commit/e84e54f69d5bbb51375634cb2f22b9c4e9f2c339))
* keep the background fork list accurate and steady ([#1320](https://github.com/fayers-ai/prompts/issues/1320)) ([b3853af](https://github.com/fayers-ai/prompts/commit/b3853af1152617c6b747eada76a24b904af5a575))
* keep the prompt cache when no-yap is toggled ([#1188](https://github.com/fayers-ai/prompts/issues/1188)) ([ec0e50e](https://github.com/fayers-ai/prompts/commit/ec0e50e614ef2028445e29500b5b301bc8116ba8))
* report a cache miss from a turn with no tool call ([#1192](https://github.com/fayers-ai/prompts/issues/1192)) ([32ec25f](https://github.com/fayers-ai/prompts/commit/32ec25fcf6959fa63c5b31f2ee466f926efc01c9))

#### retrospective

* keep a correction typed before hook feedback ([#1329](https://github.com/fayers-ai/prompts/issues/1329)) ([20e6cdb](https://github.com/fayers-ai/prompts/commit/20e6cdb8cf63d4929d625f026018fd9ac0a6c6a7))

#### rules

* keep a delegate's reply format before the emoji ([#1326](https://github.com/fayers-ai/prompts/issues/1326)) ([392ad6a](https://github.com/fayers-ai/prompts/commit/392ad6a05c50bc6cfa7df783ac2a58ccab4ba37d))

#### setup

* leave no folder behind when a clone times out ([#1356](https://github.com/fayers-ai/prompts/issues/1356)) ([a26c788](https://github.com/fayers-ai/prompts/commit/a26c7882c15d62e770c72206228e5373b81c4a55))
* restore a script link a failed update removed ([#1328](https://github.com/fayers-ai/prompts/issues/1328)) ([094e37a](https://github.com/fayers-ai/prompts/commit/094e37aebc04f9f986e9590742d18c50b57f4c4f))

#### tests

* clear inherited pi session and delegate env vars before the TS tests ([#1309](https://github.com/fayers-ai/prompts/issues/1309)) ([c581121](https://github.com/fayers-ai/prompts/commit/c5811211e9c5f8731a9195da308e9c115e0eaebb))
* clear inherited pi session vars when a TS test file runs on its own ([#1322](https://github.com/fayers-ai/prompts/issues/1322)) ([79c799f](https://github.com/fayers-ai/prompts/commit/79c799fd2ff1d8de283ea1f3ced7f145465dec90))

#### update

* bound the update check's freshness reads to 10s and 2 attempts ([#1315](https://github.com/fayers-ai/prompts/issues/1315)) ([e616fef](https://github.com/fayers-ai/prompts/commit/e616fef78fe285df5770f835e1193e500230bb25))
* finish with a partial update when a source fails ([#1232](https://github.com/fayers-ai/prompts/issues/1232)) ([c780d6c](https://github.com/fayers-ai/prompts/commit/c780d6ce45c51fbbfcbdd874c0cfd13cd63f3ebb))
* keep local work safe while moving the source to upstream ([#1273](https://github.com/fayers-ai/prompts/issues/1273)) ([41668f7](https://github.com/fayers-ai/prompts/commit/41668f729ad1f7921fe83ab511b7c4ace3c6d0c3))
* name the real cause a source is held ([#1311](https://github.com/fayers-ai/prompts/issues/1311)) ([c5775ec](https://github.com/fayers-ai/prompts/commit/c5775ecdfaa318095c9f61ff8115726986465b89))
* report the rebase's own error when the rebase never starts ([#1306](https://github.com/fayers-ai/prompts/issues/1306)) ([d8b9f1d](https://github.com/fayers-ai/prompts/commit/d8b9f1dbb4cdb1d6ebaffde824bebe6cb850d0fc))

#### watch

* drop a cancelled check run that a newer run of its workflow replaced ([#1318](https://github.com/fayers-ai/prompts/issues/1318)) ([8ca2d1c](https://github.com/fayers-ai/prompts/commit/8ca2d1c3d0dc2b35572c9486306169cce4c72337))
* match the blocked alias to the labels contribute ready refuses ([#1321](https://github.com/fayers-ai/prompts/issues/1321)) ([027000a](https://github.com/fayers-ai/prompts/commit/027000a3a48cb603f9e370cbf7408b6d1b1403ce))


### Performance Improvements

#### contribute

* skip the landed check for branch tips already found landed ([#1314](https://github.com/fayers-ai/prompts/issues/1314)) ([871894a](https://github.com/fayers-ai/prompts/commit/871894aa422e8e1bb5c23ae5b4c36a00aad44d7f))

#### pi-context

* build the fork widget once per render with indexed parents ([#1295](https://github.com/fayers-ai/prompts/issues/1295)) ([6967dfe](https://github.com/fayers-ai/prompts/commit/6967dfe04fd381601f834bd693135c0138526915))

#### setup

* hard link the env files into the last-good copy ([#1337](https://github.com/fayers-ai/prompts/issues/1337)) ([357cd9a](https://github.com/fayers-ai/prompts/commit/357cd9abdf4bf253bc00906b250d8222024bcbca))


### Miscellaneous Chores

* stop passing PROJECTS_TOKEN to the dependencies workflow ([#1207](https://github.com/fayers-ai/prompts/issues/1207)) ([2f58a79](https://github.com/fayers-ai/prompts/commit/2f58a793c017558597655d1e4eaaa0262ab127c2))

#### deps

* update all non-major dependencies ([#1331](https://github.com/fayers-ai/prompts/issues/1331)) ([7fc2070](https://github.com/fayers-ai/prompts/commit/7fc207048b4a8126abf9d3b5aced2b6ca7d8904d))
* update github actions ([#1316](https://github.com/fayers-ai/prompts/issues/1316)) ([a339332](https://github.com/fayers-ai/prompts/commit/a3393329565357220c9033581170c6cb54c0a5c2))
* update pi extensions ([#1308](https://github.com/fayers-ai/prompts/issues/1308)) ([9085230](https://github.com/fayers-ai/prompts/commit/908523072ec3b95f622e13e112403a510bf6965c))
* update pi extensions ([#1344](https://github.com/fayers-ai/prompts/issues/1344)) ([d00455e](https://github.com/fayers-ai/prompts/commit/d00455e2efe73159f189fc2227670dc6909a532e))

## [0.16.0](https://github.com/fayers-ai/prompts/compare/v0.15.0...v0.16.0) (2026-12-02)


### Features

* read package and repo names from repos.json ([#1153](https://github.com/fayers-ai/prompts/issues/1153)) ([4db3f15](https://github.com/fayers-ai/prompts/commit/4db3f15a8bba8f5e791cfe24522f32d973ca3c11))

#### pi

* let a click expand the fork results digest ([#1170](https://github.com/fayers-ai/prompts/issues/1170)) ([88cfedd](https://github.com/fayers-ai/prompts/commit/88cfeddcf92f4936ed703c894d4cfb971884dd00))
* show links too long for the terminal as a file path ([#1152](https://github.com/fayers-ai/prompts/issues/1152)) ([26130b2](https://github.com/fayers-ai/prompts/commit/26130b26afc0f497eef24c6bbd3cecd36071531d))

#### rules

* write one test per user-facing goal instead of per slice ([#1175](https://github.com/fayers-ai/prompts/issues/1175)) ([e5f3f22](https://github.com/fayers-ai/prompts/commit/e5f3f221ae41562c490868d2389cacba2f24c998))

#### skills

* add afk skill for unattended runs ([#1202](https://github.com/fayers-ai/prompts/issues/1202)) ([4b58ef2](https://github.com/fayers-ai/prompts/commit/4b58ef26d70790ef4c8a68b6e54e10a78a161fd4))

#### watch

* add --json to print each match as a JSON object ([#1169](https://github.com/fayers-ai/prompts/issues/1169)) ([246900d](https://github.com/fayers-ai/prompts/commit/246900d90e6298866b3c9bc58682d64b11587094))


### Bug Fixes

#### ci

* pass the org app secrets to release dispatch ([#1204](https://github.com/fayers-ai/prompts/issues/1204)) ([2194e91](https://github.com/fayers-ai/prompts/commit/2194e91438b7e18fe7625fefd0a32b9bc4693c04))

#### contribute

* pass merge-tree commits, not trees, so git 2.43 can sync ([#1139](https://github.com/fayers-ai/prompts/issues/1139)) ([1b1cd79](https://github.com/fayers-ai/prompts/commit/1b1cd790b10edac84798c05382c80babe8536b69))

#### guards

* count fixes an earlier git add in the commit line stages ([#1177](https://github.com/fayers-ai/prompts/issues/1177)) ([64c74f5](https://github.com/fayers-ai/prompts/commit/64c74f56de7dcc1638721c7c3bd577b96f710695))

#### hooks

* check prompt size limits on Claude Code edits ([#1167](https://github.com/fayers-ai/prompts/issues/1167)) ([dacc377](https://github.com/fayers-ai/prompts/commit/dacc37777992cbabf3634a49c74516738a553ed6))
* gate prompt-size writes and pi/opencode edits on canonical calls ([#1151](https://github.com/fayers-ai/prompts/issues/1151)) ([b6eb7b4](https://github.com/fayers-ai/prompts/commit/b6eb7b4ffd8481225642906ff2c89bd0efbb7280))

#### pi-context

* hold a steer for a fork that is still starting ([#1147](https://github.com/fayers-ai/prompts/issues/1147)) ([aed5551](https://github.com/fayers-ai/prompts/commit/aed5551a208f66d0f51e35847acfa53e2018e026))

#### pi

* give forks the same MCP result objects as the lead ([#1176](https://github.com/fayers-ai/prompts/issues/1176)) ([ee3862a](https://github.com/fayers-ai/prompts/commit/ee3862a5c5879f292b9942e85019a49edfffd277))

#### rules

* answer a user's question first in the reply ([#1171](https://github.com/fayers-ai/prompts/issues/1171)) ([ffb7021](https://github.com/fayers-ai/prompts/commit/ffb7021d974eed84999d0d086c02b7eb4b6df6e0))

#### update

* skip the update-check fetch while an update runs ([#1143](https://github.com/fayers-ai/prompts/issues/1143)) ([d7f3dcd](https://github.com/fayers-ai/prompts/commit/d7f3dcdcadf458a8f24dfdbb000c4f3a39181542))

#### watch

* print every condition that matches in one --follow poll ([#1138](https://github.com/fayers-ai/prompts/issues/1138)) ([37399a5](https://github.com/fayers-ai/prompts/commit/37399a59963cf5c9c7680e1efc0374415b5f86c5))


### Miscellaneous Chores

* sync shared files from ci ([#1181](https://github.com/fayers-ai/prompts/issues/1181)) ([4aca451](https://github.com/fayers-ai/prompts/commit/4aca451b209096b68cf4b6b3e7b87817c8eac2ff))
* sync shared files from ci ([#1193](https://github.com/fayers-ai/prompts/issues/1193)) ([82875cc](https://github.com/fayers-ai/prompts/commit/82875cc22f17b1835e6c1c3c3e30a5c5159666ee))
* sync shared files from ci ([#1199](https://github.com/fayers-ai/prompts/issues/1199)) ([a7fd50d](https://github.com/fayers-ai/prompts/commit/a7fd50deca77c1b469e9e1fcc43871aafa3eb4c8))
* sync shared files from ci ([#1200](https://github.com/fayers-ai/prompts/issues/1200)) ([622e8e1](https://github.com/fayers-ai/prompts/commit/622e8e16eabc3c481d9689104811c75114b6ac97))
* sync shared files from llm-prompts-ci ([#1148](https://github.com/fayers-ai/prompts/issues/1148)) ([5a8f8fb](https://github.com/fayers-ai/prompts/commit/5a8f8fb2c94a8f09816c819be9e68ad8d72a37d6))

## [0.15.0](https://github.com/alexfayers/llm-prompts/compare/v0.14.0...v0.15.0) (2026-12-01)


### Features

* add a no-yap mode with an output.no_yap setting ([#1119](https://github.com/alexfayers/llm-prompts/issues/1119)) ([63aa7bf](https://github.com/alexfayers/llm-prompts/commit/63aa7bf9781a5115e33faf91c8bb688f74eb1458))

#### contribute

* check PR bodies with the llm-prompts-ci checker ([#1115](https://github.com/alexfayers/llm-prompts/issues/1115)) ([f980c3d](https://github.com/alexfayers/llm-prompts/commit/f980c3ddabbe1df4666a24acf83b7ad518ec4337))

#### home

* keep each kind of file in its own XDG folder ([#1101](https://github.com/alexfayers/llm-prompts/issues/1101)) ([d6e0c85](https://github.com/alexfayers/llm-prompts/commit/d6e0c85e7badabe87431e034917722e9525f4490))

#### pi-context

* mark queued forks and always show fork context ([#1121](https://github.com/alexfayers/llm-prompts/issues/1121)) ([19e5c00](https://github.com/alexfayers/llm-prompts/commit/19e5c00f996db70a6ab1d4b2daa414848f4a4d7e))
* show fork results collapsed in the chat ([#1116](https://github.com/alexfayers/llm-prompts/issues/1116)) ([2b4911f](https://github.com/alexfayers/llm-prompts/commit/2b4911fce58d0ad664e72c8760f476455ee529c2))

#### rules

* find why an existing mechanism falls short before replacing it ([#1104](https://github.com/alexfayers/llm-prompts/issues/1104)) ([7e4f858](https://github.com/alexfayers/llm-prompts/commit/7e4f858a525ee6d6456435ea57e56ecec1ad574c))
* keep one source of truth for each value, rule and gate ([#1107](https://github.com/alexfayers/llm-prompts/issues/1107)) ([8fc5eb0](https://github.com/alexfayers/llm-prompts/commit/8fc5eb0dce9f61808ede5d8edb1100860ac06e08))
* read skills and workflows in full before acting on them ([#1117](https://github.com/alexfayers/llm-prompts/issues/1117)) ([5229260](https://github.com/alexfayers/llm-prompts/commit/52292606365b0fa9b64922c2b515be9c0ca0e7a2))

#### watch

* add a comments field to watch gh-pr ([#1120](https://github.com/alexfayers/llm-prompts/issues/1120)) ([a636586](https://github.com/alexfayers/llm-prompts/commit/a6365867349c50558e45b899f355eca0ea5e6e3e))


### Bug Fixes

* skip MCP servers a pi extension registers when syncing to pi ([#1102](https://github.com/alexfayers/llm-prompts/issues/1102)) ([40338ab](https://github.com/alexfayers/llm-prompts/commit/40338abd373cd3304fb19152208af1ae156427ce))

#### benchmark

* break the audit and claude adapter import cycle ([#1103](https://github.com/alexfayers/llm-prompts/issues/1103)) ([39a7c19](https://github.com/alexfayers/llm-prompts/commit/39a7c19ade0a33810eadde49aa63134e6b80de7c))
* find the real mcp-memory unit and database through a shared services helper ([#1100](https://github.com/alexfayers/llm-prompts/issues/1100)) ([4596ca0](https://github.com/alexfayers/llm-prompts/commit/4596ca0059168115390f28dac2fa8b9324260a93))

#### contribute

* reach the PRs of a moved repository ([#1132](https://github.com/alexfayers/llm-prompts/issues/1132)) ([5cbf4fa](https://github.com/alexfayers/llm-prompts/commit/5cbf4fa235004d3feb8b4e652bc49ff2ad7fd452))

#### pi-context

* share one prompt prefix between cold readers and writers ([#1090](https://github.com/alexfayers/llm-prompts/issues/1090)) ([da75544](https://github.com/alexfayers/llm-prompts/commit/da755446c3b27bc59210828086696ea5a45d31ec))

#### pi

* show the tower-do widget by default ([#1099](https://github.com/alexfayers/llm-prompts/issues/1099)) ([854b545](https://github.com/alexfayers/llm-prompts/commit/854b5450e7e3c515af39b616b8dc1f500a1852c3))

#### setup

* keep the working directory off sys.path in tool python checks ([#1130](https://github.com/alexfayers/llm-prompts/issues/1130)) ([bef06df](https://github.com/alexfayers/llm-prompts/commit/bef06df447b4a20ac0aa6c73a4646fa873815a44))

#### watch

* skip bot comments in the gh-pr comments field ([#1127](https://github.com/alexfayers/llm-prompts/issues/1127)) ([4d43219](https://github.com/alexfayers/llm-prompts/commit/4d43219cd1e605bc89194d6eee0cd48d8da7c478))
* skip the owner approval comment in the gh-pr comments field ([#1128](https://github.com/alexfayers/llm-prompts/issues/1128)) ([7ec63c5](https://github.com/alexfayers/llm-prompts/commit/7ec63c5076d1a0bd8394b84140d9677e094e96ff))


### Miscellaneous Chores

* sync shared files from llm-prompts-ci ([#1097](https://github.com/alexfayers/llm-prompts/issues/1097)) ([10562ea](https://github.com/alexfayers/llm-prompts/commit/10562ea6480947b40e5c0a13b9bdddf0fcaf454d))
* sync shared files from llm-prompts-ci ([#1106](https://github.com/alexfayers/llm-prompts/issues/1106)) ([32a0eee](https://github.com/alexfayers/llm-prompts/commit/32a0eee5ccdf35d317f35b5002222b2c63f68a1e))
* sync shared files from llm-prompts-ci ([#1123](https://github.com/alexfayers/llm-prompts/issues/1123)) ([b4f3a75](https://github.com/alexfayers/llm-prompts/commit/b4f3a758442ad35b9c59c58f6a2246980c151a6b))
* sync shared files from llm-prompts-ci ([#1126](https://github.com/alexfayers/llm-prompts/issues/1126)) ([772f64e](https://github.com/alexfayers/llm-prompts/commit/772f64ea2eaf9ee3763a33b02d78490605670b58))
* sync shared files from llm-prompts-ci ([#1129](https://github.com/alexfayers/llm-prompts/issues/1129)) ([0996773](https://github.com/alexfayers/llm-prompts/commit/0996773c231fbf44879704f0eb3d0b52014b14e5))
* sync shared files from llm-prompts-ci ([#1131](https://github.com/alexfayers/llm-prompts/issues/1131)) ([24f2d56](https://github.com/alexfayers/llm-prompts/commit/24f2d56adae456de3c095a8747f08aa36cd57ec2))
* sync shared files from llm-prompts-ci ([#1134](https://github.com/alexfayers/llm-prompts/issues/1134)) ([241346b](https://github.com/alexfayers/llm-prompts/commit/241346b093d6450836ecf124b3078e03ecc7c662))
* sync shared files from llm-prompts-ci ([#1135](https://github.com/alexfayers/llm-prompts/issues/1135)) ([625f4e7](https://github.com/alexfayers/llm-prompts/commit/625f4e736037bee971da93bf2d65f05413277a92))

#### deps

* update all non-major dependencies ([#1137](https://github.com/alexfayers/llm-prompts/issues/1137)) ([17dbd59](https://github.com/alexfayers/llm-prompts/commit/17dbd5978b5d6668417cfc485de6c76b396fc8cc))

## [0.14.0](https://github.com/alexfayers/llm-prompts/compare/v0.13.0...v0.14.0) (2026-11-30)


### Features

* **fork:** start a fork cold when its start costs less than a warm copy ([#1076](https://github.com/alexfayers/llm-prompts/issues/1076)) ([1076e81](https://github.com/alexfayers/llm-prompts/commit/1076e81aea66da1d9855d9dc64f6e8b8ab2171fb))
* **telemetry:** name the failed pi install step in the command event ([#1081](https://github.com/alexfayers/llm-prompts/issues/1081)) ([6511b34](https://github.com/alexfayers/llm-prompts/commit/6511b34c32407c33edf5bb1654d97f48918f4f58))

## [0.13.0](https://github.com/alexfayers/llm-prompts/compare/v0.12.0...v0.13.0) (2026-11-30)


### ⚠ BREAKING CHANGES

* **contribute:** add review tiers to contribute ready ([#1026](https://github.com/alexfayers/llm-prompts/issues/1026))

### Features

* add an absolute bench gate that runs only ref B ([#1074](https://github.com/alexfayers/llm-prompts/issues/1074)) ([78b660f](https://github.com/alexfayers/llm-prompts/commit/78b660f3c32ad46040508f0ecb66091d14ae2a07))
* add max_turns, max_tokens and max_cost bench checks ([#1071](https://github.com/alexfayers/llm-prompts/issues/1071)) ([5aa4da5](https://github.com/alexfayers/llm-prompts/commit/5aa4da50f0e3f203c9b9288af289025389879727))
* **benchmark:** add pi feature scenarios with budgets ([#1077](https://github.com/alexfayers/llm-prompts/issues/1077)) ([24df4f6](https://github.com/alexfayers/llm-prompts/commit/24df4f62234b7b110f422f424ef250c94f6dbee3))
* **benchmark:** measure warm and cold fork cost per main context size ([#987](https://github.com/alexfayers/llm-prompts/issues/987)) ([5d8e4bb](https://github.com/alexfayers/llm-prompts/commit/5d8e4bb2995ffd32b45f2941eb7c34ec6fdf666f))
* **contribute:** add review tiers to contribute ready ([#1026](https://github.com/alexfayers/llm-prompts/issues/1026)) ([2f9c5cb](https://github.com/alexfayers/llm-prompts/commit/2f9c5cbad0aeed848e237e784aa5a804cab63104))
* **contribute:** report blocked labels on a ready PR ([#992](https://github.com/alexfayers/llm-prompts/issues/992)) ([ea8542c](https://github.com/alexfayers/llm-prompts/commit/ea8542c785315a7810cf302905b966d39afb23ce))
* **fork:** remove the shared tasks stub ([#983](https://github.com/alexfayers/llm-prompts/issues/983)) ([b5ed066](https://github.com/alexfayers/llm-prompts/commit/b5ed066570121db7452d3e09b28d5da5abe355c7))
* **fork:** start a fork cold with a summary when its mode is cold ([#1073](https://github.com/alexfayers/llm-prompts/issues/1073)) ([cdf20ff](https://github.com/alexfayers/llm-prompts/commit/cdf20ff2d05f9bed9ef70bad2fb4e59627c2e379))
* **git-usage:** commit from the repo directory instead of git -C ([#1041](https://github.com/alexfayers/llm-prompts/issues/1041)) ([58972e1](https://github.com/alexfayers/llm-prompts/commit/58972e175f11608f27c090ca2e40fa4762b2d457))
* **pi-context:** show warm or cold and the fork tree in the fork widget ([#1039](https://github.com/alexfayers/llm-prompts/issues/1039)) ([bc286c9](https://github.com/alexfayers/llm-prompts/commit/bc286c9983a4eda56011ff7c49e13984bf37cdb5))
* **pi:** add an --orchestrate flag that limits the top-level session to coordination ([#948](https://github.com/alexfayers/llm-prompts/issues/948)) ([550d197](https://github.com/alexfayers/llm-prompts/commit/550d197dfa6e98828198e1bba70dd0529de86af7))
* **pi:** let writer forks call every MCP tool, and reader forks call read-named ones ([#950](https://github.com/alexfayers/llm-prompts/issues/950)) ([e8c35d4](https://github.com/alexfayers/llm-prompts/commit/e8c35d47ff0c6411f98d8c35bd46a57e68db32d7))
* **pi:** show the Herdr pane as working while forks run ([#956](https://github.com/alexfayers/llm-prompts/issues/956)) ([ae9490c](https://github.com/alexfayers/llm-prompts/commit/ae9490c403cf26509def0fc4a5d64c4a360aeadc))
* **rules:** give PR and issue states in summaries with the time they were read ([#980](https://github.com/alexfayers/llm-prompts/issues/980)) ([bb3776e](https://github.com/alexfayers/llm-prompts/commit/bb3776e29da2146448f2a588268154b194b0fdd7))
* **rules:** give warm forks a one-line task instead of the full spawn contract ([#963](https://github.com/alexfayers/llm-prompts/issues/963)) ([9ab9622](https://github.com/alexfayers/llm-prompts/commit/9ab9622c84b4824725e14ebc6ad8582d5a73582e))
* **rules:** restore three rules from local-only branches ([#943](https://github.com/alexfayers/llm-prompts/issues/943)) ([aab1e21](https://github.com/alexfayers/llm-prompts/commit/aab1e2118da84dbba107c8eb41fd2ee16b180ce4))
* **settings:** install textual by default so the settings editor always works ([#958](https://github.com/alexfayers/llm-prompts/issues/958)) ([1c609e9](https://github.com/alexfayers/llm-prompts/commit/1c609e96fb393b3ad5680bbd6cc1853af98b7bc2))
* **settings:** print the telemetry install id in settings --check ([#1031](https://github.com/alexfayers/llm-prompts/issues/1031)) ([8a15055](https://github.com/alexfayers/llm-prompts/commit/8a15055f46a9c8b56bf1fc334b6f4cd52787b054))
* **telemetry:** give every tool version one shape with a label ([#942](https://github.com/alexfayers/llm-prompts/issues/942)) ([a038de1](https://github.com/alexfayers/llm-prompts/commit/a038de1b9a0ccc3ede4f7099abe70030599d522f))
* **telemetry:** send a session_end event with the session's usage counts ([#984](https://github.com/alexfayers/llm-prompts/issues/984)) ([349aee3](https://github.com/alexfayers/llm-prompts/commit/349aee300f9cfe5f136badb601d7f73167986053))
* **telemetry:** send each pi session's fork mode ([#962](https://github.com/alexfayers/llm-prompts/issues/962)) ([7dd4664](https://github.com/alexfayers/llm-prompts/commit/7dd466410129ea89034489a7bfce912fbf91b20f))
* **update:** keep updating the other sources when one source's check fails ([#986](https://github.com/alexfayers/llm-prompts/issues/986)) ([96a5759](https://github.com/alexfayers/llm-prompts/commit/96a5759d37ce09be5bfcd57f5fb0953308c90bac))
* **update:** warn about unrecorded branches with work not on origin/main ([#941](https://github.com/alexfayers/llm-prompts/issues/941)) ([f778454](https://github.com/alexfayers/llm-prompts/commit/f778454bde33a38cfe05f92c01f9c3b1d30dde0c))


### Bug Fixes

* **benchmark:** drop removed features and default side B to HEAD ([#1069](https://github.com/alexfayers/llm-prompts/issues/1069)) ([dedc261](https://github.com/alexfayers/llm-prompts/commit/dedc261c9410fc8b7b3ee75accd740e981cd858e))
* **benchmark:** pick a new run id when the id is already taken ([#977](https://github.com/alexfayers/llm-prompts/issues/977)) ([727ee79](https://github.com/alexfayers/llm-prompts/commit/727ee794b4335aa080f210847ef83669cfd59854))
* **benchmark:** skip fork stub prefixes and kept sessions in the isolation audit ([#999](https://github.com/alexfayers/llm-prompts/issues/999)) ([bc2d5cb](https://github.com/alexfayers/llm-prompts/commit/bc2d5cb6a011b25414e35cb5762d55bd6a8b30f5))
* **contribute:** list exits cleanly with no local checkouts ([#1040](https://github.com/alexfayers/llm-prompts/issues/1040)) ([4c23c79](https://github.com/alexfayers/llm-prompts/commit/4c23c79d3e77f12aaa873f0eb7e793703358c6de))
* **fork:** send the stub's system prompt from a cold worker ([#982](https://github.com/alexfayers/llm-prompts/issues/982)) ([e2e8b24](https://github.com/alexfayers/llm-prompts/commit/e2e8b2479ad4b30aba30967a14831547fe59d67a))
* **guards:** block a git push while a rebase is in progress or the branch holds nothing new ([#993](https://github.com/alexfayers/llm-prompts/issues/993)) ([9baec8a](https://github.com/alexfayers/llm-prompts/commit/9baec8adfcf389abd38fb22c2d167a7b81db82f5))
* hide asks tools in non-interactive pi sessions ([#1066](https://github.com/alexfayers/llm-prompts/issues/1066)) ([02318fc](https://github.com/alexfayers/llm-prompts/commit/02318fc9445b2d7038ea63d73dec1a0423d81ada))
* keep a resumed fork's prompt cache and name rewind misses ([#1057](https://github.com/alexfayers/llm-prompts/issues/1057)) ([4138768](https://github.com/alexfayers/llm-prompts/commit/41387682432db26e4a20808d982d9e8d8146c5f4))
* name the signal and skip startup warnings in a benchmark failure reason ([#1072](https://github.com/alexfayers/llm-prompts/issues/1072)) ([ada6ae7](https://github.com/alexfayers/llm-prompts/commit/ada6ae7c7fe875e36e5fe9ea517a359d59cb1ea4))
* **pi-context:** cut warm fork cache misses and cache write cost ([#1056](https://github.com/alexfayers/llm-prompts/issues/1056)) ([9ef91ca](https://github.com/alexfayers/llm-prompts/commit/9ef91ca19d8e7a3e80857ac3416721524360dec1))
* **pi:** append the text of the lead's result refs a fork's task names ([#969](https://github.com/alexfayers/llm-prompts/issues/969)) ([68d498f](https://github.com/alexfayers/llm-prompts/commit/68d498fb3a8411b6a78ab64f7ab4de2af3ec9efd))
* **pi:** drop the yoloMode key that pi-permission-system no longer reads ([#973](https://github.com/alexfayers/llm-prompts/issues/973)) ([2d143ed](https://github.com/alexfayers/llm-prompts/commit/2d143ede19a54cf92618fabdecbf91de3f1a8cbb))
* **pi:** keep session telemetry working after a reload from an older version ([#967](https://github.com/alexfayers/llm-prompts/issues/967)) ([33f6e41](https://github.com/alexfayers/llm-prompts/commit/33f6e41bb0da56aa9d1f6d3f3b661afde0147704))
* **pi:** keep the first cwd in the first user message so warm forks hit the prompt cache ([#1037](https://github.com/alexfayers/llm-prompts/issues/1037)) ([f8ed369](https://github.com/alexfayers/llm-prompts/commit/f8ed36948a0ee8833174645b268cd3656404ab79))
* **pi:** land a writer fork by push when its base branch was deleted on the remote ([#971](https://github.com/alexfayers/llm-prompts/issues/971)) ([5aa2434](https://github.com/alexfayers/llm-prompts/commit/5aa2434463a48e3cf0f3c665d2c54ee33ea62f8b))
* **pi:** let a team's writer take a branch and work in another checkout ([#981](https://github.com/alexfayers/llm-prompts/issues/981)) ([37970c3](https://github.com/alexfayers/llm-prompts/commit/37970c3fd607ed1a9cafb4f9c1ec41dcef393e2d))
* **pi:** send fork permission asks to the lead session ([#976](https://github.com/alexfayers/llm-prompts/issues/976)) ([48ba53b](https://github.com/alexfayers/llm-prompts/commit/48ba53b303124ebc8d1e9a2831f2f9335091c56f))
* **pi:** start a cold child in its own directory when the stub's worktree is gone ([#988](https://github.com/alexfayers/llm-prompts/issues/988)) ([d4a79f5](https://github.com/alexfayers/llm-prompts/commit/d4a79f59b5fd979316effc4d9801e178f1762786))
* **pi:** stop asking for permission on git commit messages that hold push or -f ([#995](https://github.com/alexfayers/llm-prompts/issues/995)) ([475f707](https://github.com/alexfayers/llm-prompts/commit/475f70710746f0eca7aba85adb8a26b230fcb1af))
* **pi:** tell delegates to put review findings in the reply's findings field ([#1028](https://github.com/alexfayers/llm-prompts/issues/1028)) ([59b7c49](https://github.com/alexfayers/llm-prompts/commit/59b7c4940035b6dc806e01cbbd51f579d9e10b4d))
* **prompts:** push only when the user or the task says to ([#1004](https://github.com/alexfayers/llm-prompts/issues/1004)) ([4cf2a77](https://github.com/alexfayers/llm-prompts/commit/4cf2a77ecc4542fced02e6a1a8daa8a1a1d924ff))
* quality-second-feature check and reworded directives in the edit skill ([#1068](https://github.com/alexfayers/llm-prompts/issues/1068)) ([ca14987](https://github.com/alexfayers/llm-prompts/commit/ca149871d02de10a5352529dae13628875da29d3))
* **refine-plan:** have the lead validate evidence when a delegate cannot ([#952](https://github.com/alexfayers/llm-prompts/issues/952)) ([71e039a](https://github.com/alexfayers/llm-prompts/commit/71e039aa3c86e9cb7ed396856d5ab0f271f41280))
* **rules:** trust the commit guard's tests-already-passed skip ([#1035](https://github.com/alexfayers/llm-prompts/issues/1035)) ([2abafca](https://github.com/alexfayers/llm-prompts/commit/2abafca9ada762f72d37927a6bea828e2c3cf0df))
* **telemetry:** count fresh session starts as fresh ([#1032](https://github.com/alexfayers/llm-prompts/issues/1032)) ([4bfe9d0](https://github.com/alexfayers/llm-prompts/commit/4bfe9d0982751ed35c366fd330e037478d56d9bf))
* **telemetry:** name only overlays from public GitHub repos ([#940](https://github.com/alexfayers/llm-prompts/issues/940)) ([59d0b3d](https://github.com/alexfayers/llm-prompts/commit/59d0b3dbe322caef5e3af96b967bbc21250b80c3))
* **telemetry:** send nothing from dev runs ([#1003](https://github.com/alexfayers/llm-prompts/issues/1003)) ([a588c6c](https://github.com/alexfayers/llm-prompts/commit/a588c6cc3bdb78d2133fc11dac436775f86e4c79))
* **telemetry:** spool events so a killed sender loses none ([#939](https://github.com/alexfayers/llm-prompts/issues/939)) ([2fc2c32](https://github.com/alexfayers/llm-prompts/commit/2fc2c327debf2f3c38ebdebb64e20659d1487f51))
* **tests:** fail the Pi role size test with the install failure ([#1043](https://github.com/alexfayers/llm-prompts/issues/1043)) ([2d6e96a](https://github.com/alexfayers/llm-prompts/commit/2d6e96adb32d2dc848a72eff948200b755f44190))
* **update:** list commit subjects without fetching trees one by one ([#1050](https://github.com/alexfayers/llm-prompts/issues/1050)) ([4f75a03](https://github.com/alexfayers/llm-prompts/commit/4f75a03af32671170ba952abd39cd2bac74317b2))
* **update:** update pi when it is behind the pinned version ([#1044](https://github.com/alexfayers/llm-prompts/issues/1044)) ([9b02a55](https://github.com/alexfayers/llm-prompts/commit/9b02a55de3e713b7be09922ad506a557d5819804))
* **watch:** keep ci pending while a machine commit status is pending ([#1000](https://github.com/alexfayers/llm-prompts/issues/1000)) ([b7ce8ad](https://github.com/alexfayers/llm-prompts/commit/b7ce8ad87216c7f8b7eb18b5f102a0955d2d0341))


### Miscellaneous Chores

* **deps:** lock file maintenance ([#1042](https://github.com/alexfayers/llm-prompts/issues/1042)) ([a1d96f1](https://github.com/alexfayers/llm-prompts/commit/a1d96f1da0168eea3e407103aca48e887bc88fc3))
* **deps:** lock file maintenance ([#1046](https://github.com/alexfayers/llm-prompts/issues/1046)) ([35e3bac](https://github.com/alexfayers/llm-prompts/commit/35e3bac5dd8f31b32efb95686cae993491ac25a7))
* **deps:** lock file maintenance ([#1049](https://github.com/alexfayers/llm-prompts/issues/1049)) ([3a545e0](https://github.com/alexfayers/llm-prompts/commit/3a545e0d0af394fac98fd1170286d6aaa54da194))
* **deps:** update pi extensions ([#1022](https://github.com/alexfayers/llm-prompts/issues/1022)) ([49adff6](https://github.com/alexfayers/llm-prompts/commit/49adff624b4521774f71a4e82fed1d959b696140))
* **deps:** update pi extensions ([#1038](https://github.com/alexfayers/llm-prompts/issues/1038)) ([4c331e7](https://github.com/alexfayers/llm-prompts/commit/4c331e7148efdd1427029d045104eae0a6babc8a))
* sync shared files from llm-prompts-ci ([#1021](https://github.com/alexfayers/llm-prompts/issues/1021)) ([118dd33](https://github.com/alexfayers/llm-prompts/commit/118dd33383dc9cffb7a97212e48df9c5f5fa8343))
* sync shared files from llm-prompts-ci ([#1047](https://github.com/alexfayers/llm-prompts/issues/1047)) ([44250b5](https://github.com/alexfayers/llm-prompts/commit/44250b53e1cd30f225d0f4470e0732d95af5848b))
* sync shared files from llm-prompts-ci ([#949](https://github.com/alexfayers/llm-prompts/issues/949)) ([2df35cd](https://github.com/alexfayers/llm-prompts/commit/2df35cd5cf118f503306fce71e2c6f3029407f69))

## [0.12.0](https://github.com/alexfayers/llm-prompts/compare/v0.11.0...v0.12.0) (2026-11-29)


### Features

* **pi:** pin only asks that await the user, not a fork's asks ([#926](https://github.com/alexfayers/llm-prompts/issues/926)) ([0cfa047](https://github.com/alexfayers/llm-prompts/commit/0cfa047638d5e454eaf853bec8c2fa68f851785d))
* **telemetry:** report why the startup check did not start the auto-update ([#937](https://github.com/alexfayers/llm-prompts/issues/937)) ([325199c](https://github.com/alexfayers/llm-prompts/commit/325199c64dcd91b782b76c51a10991b491763f14))
* **telemetry:** send a session_start event on each agent session start ([#936](https://github.com/alexfayers/llm-prompts/issues/936)) ([7e408f8](https://github.com/alexfayers/llm-prompts/commit/7e408f8cefd90a490f60d0b4cd0e2d05bda89189))


### Miscellaneous Chores

* **deps:** update all non-major dependencies to v1.7.0 ([#944](https://github.com/alexfayers/llm-prompts/issues/944)) ([70261b4](https://github.com/alexfayers/llm-prompts/commit/70261b4b64ea9dc45a5464603ff5deaf69112f99))
* **deps:** update pi extensions ([#945](https://github.com/alexfayers/llm-prompts/issues/945)) ([2ddbe5e](https://github.com/alexfayers/llm-prompts/commit/2ddbe5e3a8782c1be3dae16d0f01be0d0bf8b308))
* **deps:** update pi extensions ([#946](https://github.com/alexfayers/llm-prompts/issues/946)) ([9993dc5](https://github.com/alexfayers/llm-prompts/commit/9993dc57a739440d0b6554d6d981feba1b85c782))

## [0.11.0](https://github.com/alexfayers/llm-prompts/compare/v0.10.0...v0.11.0) (2026-11-28)


### Features

* **benchmark:** add a scenario for the vote size on a direct user instruction ([#910](https://github.com/alexfayers/llm-prompts/issues/910)) ([a73d271](https://github.com/alexfayers/llm-prompts/commit/a73d271be404e7453523bc4d243a6309e9725a06))
* **benchmark:** add memory scenarios for delegate writes and entity location ([#894](https://github.com/alexfayers/llm-prompts/issues/894)) ([ac65839](https://github.com/alexfayers/llm-prompts/commit/ac65839dc0b46be7e6a56db41e4f944ec3274c96))
* **benchmark:** measure context fold on and off with --feature ([#776](https://github.com/alexfayers/llm-prompts/issues/776)) ([8a50565](https://github.com/alexfayers/llm-prompts/commit/8a50565d70cec48861e737871fc70de6615a8395))
* **benchmark:** measure fork start-up time and MCP server cost ([#922](https://github.com/alexfayers/llm-prompts/issues/922)) ([1890003](https://github.com/alexfayers/llm-prompts/commit/1890003f5b7d9af2d91e0815d9e41b9aab8f38fa))
* **benchmark:** name each check in results.jsonl and report.json ([#912](https://github.com/alexfayers/llm-prompts/issues/912)) ([ecc5850](https://github.com/alexfayers/llm-prompts/commit/ecc58503d2e25465eb12df4e5b299e4ca8e9d81d))
* **cli:** add --version ([#914](https://github.com/alexfayers/llm-prompts/issues/914)) ([1b279cb](https://github.com/alexfayers/llm-prompts/commit/1b279cb0c2da688fa32321c869dd42619f23c50d))
* **contribute:** leave auto-merge PRs to the rebase queue in update ([#908](https://github.com/alexfayers/llm-prompts/issues/908)) ([f70670e](https://github.com/alexfayers/llm-prompts/commit/f70670ebc8ab75d6608ed5ce873287679af66721))
* **guards:** block inline python and node scripts that parse JSON ([#890](https://github.com/alexfayers/llm-prompts/issues/890)) ([b0fa5e4](https://github.com/alexfayers/llm-prompts/commit/b0fa5e48c872bfff333305c7af7e41c7e7f2d7c6))
* **pi-context:** turn the MCP proxy on by default in forks ([#907](https://github.com/alexfayers/llm-prompts/issues/907)) ([7a44c72](https://github.com/alexfayers/llm-prompts/commit/7a44c726c92c36ef94bfdb090f1fd056365985ff))
* **tower-do-slim:** remove open board tasks idle for more than 3 days on session start (+1 more) ([#911](https://github.com/alexfayers/llm-prompts/issues/911)) ([d76c09e](https://github.com/alexfayers/llm-prompts/commit/d76c09e04400f70410fadfcda499d97579cafdfb))
* **uninstall:** remove companion tool hooks and memory service ([#884](https://github.com/alexfayers/llm-prompts/issues/884)) ([13834f0](https://github.com/alexfayers/llm-prompts/commit/13834f0c022bed6fe0ebb8c4895562fe370fceeb))
* **update:** warn when local main holds commits on no open PR ([#902](https://github.com/alexfayers/llm-prompts/issues/902)) ([e66c8e0](https://github.com/alexfayers/llm-prompts/commit/e66c8e086b5af4c206688a465c61cae8029b532b))


### Bug Fixes

* **guards:** count a test run followed by `; echo rc=$?` that prints rc=0 ([#915](https://github.com/alexfayers/llm-prompts/issues/915)) ([07ef7f4](https://github.com/alexfayers/llm-prompts/commit/07ef7f4395e5723d3414277af0ac679ddc07977a))
* **guards:** do not count a test run that left its own fixes unstaged ([#919](https://github.com/alexfayers/llm-prompts/issues/919)) ([85296a9](https://github.com/alexfayers/llm-prompts/commit/85296a9cf045324a4c9f946e5e11df25696f314d))
* **watch:** reject an --until value a field never takes ([#921](https://github.com/alexfayers/llm-prompts/issues/921)) ([d9645ba](https://github.com/alexfayers/llm-prompts/commit/d9645ba90d480ca14c6e55b34e36c2de13d83c4b))


### Miscellaneous Chores

* **deps:** update pi extensions ([#893](https://github.com/alexfayers/llm-prompts/issues/893)) ([ae3c544](https://github.com/alexfayers/llm-prompts/commit/ae3c54491eeb66287c479551878aed38d4e68f1b))

## [0.10.0](https://github.com/alexfayers/llm-prompts/compare/v0.9.0...v0.10.0) (2026-11-27)


### ⚠ BREAKING CHANGES

* remove the lsp feature ([#762](https://github.com/alexfayers/llm-prompts/issues/762))
* treat a "btw" message as side work and remove //btw ([#769](https://github.com/alexfayers/llm-prompts/issues/769))
* remove the attic feature ([#761](https://github.com/alexfayers/llm-prompts/issues/761))

### Features

* add the shared tool path contract and a one-time copy into it ([#756](https://github.com/alexfayers/llm-prompts/issues/756)) ([b8c0cd6](https://github.com/alexfayers/llm-prompts/commit/b8c0cd6a16469ce69dcf65e780446d134197583d))
* **benchmark:** measure a warm fork after the lead read a long handbook ([#886](https://github.com/alexfayers/llm-prompts/issues/886)) ([816abdd](https://github.com/alexfayers/llm-prompts/commit/816abdd2f24e62942343627c85cb70b788701f7c))
* **benchmark:** measure cache warming on and off with --feature ([#779](https://github.com/alexfayers/llm-prompts/issues/779)) ([fdf8391](https://github.com/alexfayers/llm-prompts/commit/fdf8391f3334ddba4bfaaf7fdb8b2f40f641e63a))
* **benchmark:** measure the shared tasks stub on and off with --feature shared-tasks ([#766](https://github.com/alexfayers/llm-prompts/issues/766)) ([fc0d540](https://github.com/alexfayers/llm-prompts/commit/fc0d540dd6747e304cb3cb98068f5b850f5bf361))
* **benchmark:** measure the warm fork against a cold fork with --feature warm-fork ([#767](https://github.com/alexfayers/llm-prompts/issues/767)) ([8c91bcc](https://github.com/alexfayers/llm-prompts/commit/8c91bcc071f06351f8592ca47b1c433188985533))
* **benchmark:** report each fork's own start context in the run summary ([#834](https://github.com/alexfayers/llm-prompts/issues/834)) ([237d725](https://github.com/alexfayers/llm-prompts/commit/237d7252862e38e1ce939716d6876bfe8105e128))
* **claude-code:** seed default permissions into Claude Code settings on install ([#750](https://github.com/alexfayers/llm-prompts/issues/750)) ([c32edac](https://github.com/alexfayers/llm-prompts/commit/c32edacb45da1ac29976cac2cac3a54b1a6db652))
* **contribute:** add sync --only BRANCH to sync one recorded branch ([#864](https://github.com/alexfayers/llm-prompts/issues/864)) ([b76b464](https://github.com/alexfayers/llm-prompts/commit/b76b464d5972fd4966c211684d6176bf99c9ac8c))
* **contribute:** open no new PR at the review limit ([#848](https://github.com/alexfayers/llm-prompts/issues/848)) ([047fa1e](https://github.com/alexfayers/llm-prompts/commit/047fa1eff945921f58f0acc1f2c42257118dfc05))
* formalise how agents file issues and set issue status ([#784](https://github.com/alexfayers/llm-prompts/issues/784)) ([c86ef60](https://github.com/alexfayers/llm-prompts/commit/c86ef6027deb5e94c8571c6094f90424b8cd7e44))
* **install:** substitute the skill directory path at install time ([#743](https://github.com/alexfayers/llm-prompts/issues/743)) ([ff78b1b](https://github.com/alexfayers/llm-prompts/commit/ff78b1b37a6b4b163e8b62efa31bf501b23826d4))
* keep llm-prompts files under the shared root and copy old ones there ([#768](https://github.com/alexfayers/llm-prompts/issues/768)) ([a9b7841](https://github.com/alexfayers/llm-prompts/commit/a9b7841df296776d8a7b643f829a07ee77af5bc2))
* **lead:** add a skill for running a pipeline of PR delegates ([#809](https://github.com/alexfayers/llm-prompts/issues/809)) ([c9bb30d](https://github.com/alexfayers/llm-prompts/commit/c9bb30db9e9b52e823c7469b39a64ffbfc20429e))
* **pi-context:** add a team role that forks members one level deep ([#729](https://github.com/alexfayers/llm-prompts/issues/729)) ([4e92818](https://github.com/alexfayers/llm-prompts/commit/4e92818317dbe67c2693c24f268c1ebe88b27bc6))
* **pi-context:** expose the read-only tools of every MCP server to delegates ([#832](https://github.com/alexfayers/llm-prompts/issues/832)) ([9d288f6](https://github.com/alexfayers/llm-prompts/commit/9d288f60b40b3882d38d3f6ae84b061cfdb171be))
* **pi-context:** keep reused forks small with checkpoint nudges and resume limits ([#878](https://github.com/alexfayers/llm-prompts/issues/878)) ([aa46e2d](https://github.com/alexfayers/llm-prompts/commit/aa46e2db21185a29135091e1752d8aadfe4dd922))
* **pi-context:** let fork_resume give a task to a cancelled fork ([#831](https://github.com/alexfayers/llm-prompts/issues/831)) ([624f06a](https://github.com/alexfayers/llm-prompts/commit/624f06a458bbb91e360c692212d010b05dee778c))
* **pi-context:** make a worktree for a writer fork started in a primary checkout ([#785](https://github.com/alexfayers/llm-prompts/issues/785)) ([e2484f9](https://github.com/alexfayers/llm-prompts/commit/e2484f90af3ed597c23d51a7a0a02e300601cf6c))
* **pi-context:** make shared-tasks children read the stub's cache ([#813](https://github.com/alexfayers/llm-prompts/issues/813)) ([131fd8d](https://github.com/alexfayers/llm-prompts/commit/131fd8d78fba88cf43f7c6fd7d4be74b6dad098e))
* **pi-context:** make the fork widget and result blocks less crowded ([#806](https://github.com/alexfayers/llm-prompts/issues/806)) ([cac316e](https://github.com/alexfayers/llm-prompts/commit/cac316e89972a58feff051cac68708c2a97decbf))
* **pi-context:** note a fork that runs over the check-in interval in the next tool result ([#709](https://github.com/alexfayers/llm-prompts/issues/709)) ([cc770bc](https://github.com/alexfayers/llm-prompts/commit/cc770bca159d0d69e76c9c72b2cd561de0ad9df0))
* **pi-context:** prune old kept fork archives at session start ([#807](https://github.com/alexfayers/llm-prompts/issues/807)) ([d9c031e](https://github.com/alexfayers/llm-prompts/commit/d9c031e20d19b830d6e163098e7adb75af2a6f69))
* **pi-context:** remove a fork's worktree after an escalation when its work is on origin ([#783](https://github.com/alexfayers/llm-prompts/issues/783)) ([9a5958f](https://github.com/alexfayers/llm-prompts/commit/9a5958fb6951d6a33a282aa0de2675f84bb16aaa))
* **pi-context:** resume forks that a reload_now reload ended ([#805](https://github.com/alexfayers/llm-prompts/issues/805)) ([aa2c92e](https://github.com/alexfayers/llm-prompts/commit/aa2c92eeada942831d752029b4de76d8d06e2b4d))
* **pi-context:** show finished forks as one summary row in the widget ([#790](https://github.com/alexfayers/llm-prompts/issues/790)) ([e6f00ea](https://github.com/alexfayers/llm-prompts/commit/e6f00ea9913de3d1df5b854c4dd8e2e476e4ac9d))
* **pi-context:** show free fork slots and ready board tasks in fork results ([#852](https://github.com/alexfayers/llm-prompts/issues/852)) ([0e34377](https://github.com/alexfayers/llm-prompts/commit/0e34377c385bc119aaa4dc3ad9ac815b847f696a))
* **pi-context:** start cold forks from one stub per model and effort level ([#730](https://github.com/alexfayers/llm-prompts/issues/730)) ([86a1997](https://github.com/alexfayers/llm-prompts/commit/86a1997cb82a46892384b29cfa23f54fd97ce189))
* **pi:** end the turn and compact at once in compact_now, keeping later entries ([#812](https://github.com/alexfayers/llm-prompts/issues/812)) ([d765dbc](https://github.com/alexfayers/llm-prompts/commit/d765dbcf628d29f3f0bf8f39f34cef4199f1946e))
* **pi:** fold the output of a test or build run once it has been acted on ([#787](https://github.com/alexfayers/llm-prompts/issues/787)) ([111fb91](https://github.com/alexfayers/llm-prompts/commit/111fb91484288bded88f6166e9b435c2a3c444da))
* **pi:** give reader forks a smaller delegate rule file ([#842](https://github.com/alexfayers/llm-prompts/issues/842)) ([045c6a6](https://github.com/alexfayers/llm-prompts/commit/045c6a64556dbdb1737ca34c9f0946b4b9cda7ab))
* **pi:** group pane-reaper notices and delete merged branches ([#804](https://github.com/alexfayers/llm-prompts/issues/804)) ([ab5600f](https://github.com/alexfayers/llm-prompts/commit/ab5600fa0e1427ec30c6736ed1159a6b2295c48c))
* **pi:** let a writer fork start its own branch from a base ref ([#817](https://github.com/alexfayers/llm-prompts/issues/817)) ([2ed7517](https://github.com/alexfayers/llm-prompts/commit/2ed751729f9be42ef8356941acb76765decd093c))
* **pi:** let fork_resume queue a task for a running fork ([#826](https://github.com/alexfayers/llm-prompts/issues/826)) ([9e36423](https://github.com/alexfayers/llm-prompts/commit/9e36423752a6e957f04dad8e69882529380b3517))
* **pi:** remove finished worktrees in pane-reaper ([#786](https://github.com/alexfayers/llm-prompts/issues/786)) ([28742b7](https://github.com/alexfayers/llm-prompts/commit/28742b74287df4e145c566b70998e04479905cfe))
* **pi:** use the notices settings ([#668](https://github.com/alexfayers/llm-prompts/issues/668)) ([1abda40](https://github.com/alexfayers/llm-prompts/commit/1abda40192d06d030c675d9f22c34df25eebe136))
* **pr-review:** block only on likely findings and narrow late re-reviews ([#788](https://github.com/alexfayers/llm-prompts/issues/788)) ([4573174](https://github.com/alexfayers/llm-prompts/commit/457317431b5578928a2d9cd09e4cc8e178c11041))
* **prompts:** trigger session-end on a "thanks" only when it closes the work ([#858](https://github.com/alexfayers/llm-prompts/issues/858)) ([ce17a53](https://github.com/alexfayers/llm-prompts/commit/ce17a53ba530418be366d96664a78b85ef310968))
* remove the attic feature ([#761](https://github.com/alexfayers/llm-prompts/issues/761)) ([83e89ea](https://github.com/alexfayers/llm-prompts/commit/83e89ea9ef4e20489c52ba2eb10f61751d05cb68))
* remove the lsp feature ([#762](https://github.com/alexfayers/llm-prompts/issues/762)) ([bb42491](https://github.com/alexfayers/llm-prompts/commit/bb424911539b26b20371372e08e43f38d4ff1632))
* **settings:** add a settings command that prints and checks the config ([#757](https://github.com/alexfayers/llm-prompts/issues/757)) ([d4d2105](https://github.com/alexfayers/llm-prompts/commit/d4d2105a52022c7bcbac147e178f1c05ba9d4d44))
* **settings:** add an interactive editor for the config's settings ([#764](https://github.com/alexfayers/llm-prompts/issues/764)) ([fd02594](https://github.com/alexfayers/llm-prompts/commit/fd0259439cd58b7cabd84a9ec111ce4f7f05d2ed))
* **settings:** edit plugin frontmatter_overrides in the settings editor ([#833](https://github.com/alexfayers/llm-prompts/issues/833)) ([d80f6a5](https://github.com/alexfayers/llm-prompts/commit/d80f6a5e2938638c6aee92565b7faeea97781aaa))
* **settings:** edit the tools, plugins and per-repo review limits in the settings editor ([#793](https://github.com/alexfayers/llm-prompts/issues/793)) ([5396b20](https://github.com/alexfayers/llm-prompts/commit/5396b20a33df9a29350f700d5fbfedf09b18bb44))
* **settings:** load, check and save the config file keeping its comments ([#754](https://github.com/alexfayers/llm-prompts/issues/754)) ([6ce0120](https://github.com/alexfayers/llm-prompts/commit/6ce01205b7fdb84a6f536d76f5efc3add6c65910))
* **setup:** clone git-sourced tools locally and point their source at the clone ([#753](https://github.com/alexfayers/llm-prompts/issues/753)) ([b91ced2](https://github.com/alexfayers/llm-prompts/commit/b91ced2297f904f914d47722b91e45f99c829d4e))
* **telemetry:** send cline-hooks and mcp-memory versions on pi_session events ([#874](https://github.com/alexfayers/llm-prompts/issues/874)) ([ed460da](https://github.com/alexfayers/llm-prompts/commit/ed460da6a669a38b1382cedd24af2f1c006a789b))
* **telemetry:** send one anonymous event per pi session ([#818](https://github.com/alexfayers/llm-prompts/issues/818)) ([d1d6d39](https://github.com/alexfayers/llm-prompts/commit/d1d6d39a363246fd35fa34392978d63cfae72b08))
* **telemetry:** send the cause when update stops on a source sync failure ([#877](https://github.com/alexfayers/llm-prompts/issues/877)) ([265ff25](https://github.com/alexfayers/llm-prompts/commit/265ff2596e1304a66f59471aeeef76c7c7dec761))
* **telemetry:** send tool versions on exception events ([#875](https://github.com/alexfayers/llm-prompts/issues/875)) ([11516bc](https://github.com/alexfayers/llm-prompts/commit/11516bcfacdb0b2f14c9c18ed2fb7ad477e75bdb))
* **telemetry:** send workflow time split, review rounds and time to PR ([#885](https://github.com/alexfayers/llm-prompts/issues/885)) ([47cb56a](https://github.com/alexfayers/llm-prompts/commit/47cb56ae347e07999119bc96d4da5bf2a7b5a4ef))
* treat a "btw" message as side work and remove //btw ([#769](https://github.com/alexfayers/llm-prompts/issues/769)) ([1451a0e](https://github.com/alexfayers/llm-prompts/commit/1451a0ec7d09bc1200935ec242496163fe19f382))
* **watch:** stop gh-pr on a PR label with --until label=GLOB ([#839](https://github.com/alexfayers/llm-prompts/issues/839)) ([9692ba5](https://github.com/alexfayers/llm-prompts/commit/9692ba5a5f9d157dc38e930695d15dda6af6c450))
* **watch:** stop gh-pr on merge conflicts with --until conflicts ([#845](https://github.com/alexfayers/llm-prompts/issues/845)) ([8e791aa](https://github.com/alexfayers/llm-prompts/commit/8e791aa69dd1f212c2090924a2f2dc4e46b40d43))


### Bug Fixes

* **benchmark:** keep another run's variant builds while it uses them ([#868](https://github.com/alexfayers/llm-prompts/issues/868)) ([8880d61](https://github.com/alexfayers/llm-prompts/commit/8880d6162d89acdd87477f81fa6328532ff0cd42))
* **benchmark:** leave npm debug logs out of the variant audit ([#797](https://github.com/alexfayers/llm-prompts/issues/797)) ([5e29360](https://github.com/alexfayers/llm-prompts/commit/5e29360f63751c984be1178bb0d5476537f4f4bb))
* **benchmark:** let the audit accept the guard interpreter path ([#811](https://github.com/alexfayers/llm-prompts/issues/811)) ([d48cc81](https://github.com/alexfayers/llm-prompts/commit/d48cc81306eabed26434920b5c19d5fbf1ff70ac))
* **checkpoint:** rewind nudge honours AWS_BEDROCK_FORCE_CACHE ([#739](https://github.com/alexfayers/llm-prompts/issues/739)) ([0640c04](https://github.com/alexfayers/llm-prompts/commit/0640c046cbbd53418bae148dcbbcdfe9b4132d0d))
* **contribute:** report an unreadable PR body file instead of crashing ([#867](https://github.com/alexfayers/llm-prompts/issues/867)) ([be564a8](https://github.com/alexfayers/llm-prompts/commit/be564a8c88d0b3ee6c71246c78a7dfd8fb108847))
* **guards:** count a just run with a uv_run override as the test run ([#860](https://github.com/alexfayers/llm-prompts/issues/860)) ([66b95dd](https://github.com/alexfayers/llm-prompts/commit/66b95dd9535a07f3e4d844a35a005a173805d2da))
* **guards:** let gh and git help calls past the primary checkout guard ([#846](https://github.com/alexfayers/llm-prompts/issues/846)) ([5622e55](https://github.com/alexfayers/llm-prompts/commit/5622e5509a3d312f77d3ff18506dfae6311c0f5a))
* **guards:** say when a test run was not counted because its shell line did not parse ([#879](https://github.com/alexfayers/llm-prompts/issues/879)) ([7341e45](https://github.com/alexfayers/llm-prompts/commit/7341e455f09862df773e893b87fb90aeca3ab392))
* **hooks:** keep update-check stamps in the cline-hooks data dir ([#880](https://github.com/alexfayers/llm-prompts/issues/880)) ([e190da2](https://github.com/alexfayers/llm-prompts/commit/e190da23dc4b1d7fa32807a5e57dc5aa75b2db66))
* **install:** hide npm output from pi package installs unless verbose or failed ([#857](https://github.com/alexfayers/llm-prompts/issues/857)) ([c453750](https://github.com/alexfayers/llm-prompts/commit/c4537507c8bd48d11deac01bad3a0b03bce5532f))
* **install:** keep managed pi packages when update runs outside the installed tool ([#863](https://github.com/alexfayers/llm-prompts/issues/863)) ([c998efb](https://github.com/alexfayers/llm-prompts/commit/c998efb594f0811d86bababae4a07610242fe4fe))
* **install:** name unreplaced variables once per source in the size guard report ([#856](https://github.com/alexfayers/llm-prompts/issues/856)) ([cffcbbe](https://github.com/alexfayers/llm-prompts/commit/cffcbbecab40dd7bf36960819c717695e44086ee))
* **install:** print one short line when another pi shadows the managed pi ([#855](https://github.com/alexfayers/llm-prompts/issues/855)) ([8078f02](https://github.com/alexfayers/llm-prompts/commit/8078f0284132d7c199ffa6bd816b1e83c62672d3))
* **just:** install pnpm dependencies before the TypeScript checks ([#751](https://github.com/alexfayers/llm-prompts/issues/751)) ([45a4784](https://github.com/alexfayers/llm-prompts/commit/45a4784357e629259e2f497ee84a3c744f73df24))
* **lead:** skip manual rebases and landing checkouts for one-PR-per-writer work ([#825](https://github.com/alexfayers/llm-prompts/issues/825)) ([ad61f29](https://github.com/alexfayers/llm-prompts/commit/ad61f2978cafef56b1f948ca5097c8d8fe2c85bd))
* **network:** stop git network calls waiting on a terminal credential prompt ([#847](https://github.com/alexfayers/llm-prompts/issues/847)) ([b32e62b](https://github.com/alexfayers/llm-prompts/commit/b32e62b2541d080d093a8c97ff1c68e48632d5d7))
* **pi-context:** deliver a fork result that ends after main's last turn when main settles ([#851](https://github.com/alexfayers/llm-prompts/issues/851)) ([0a5a23a](https://github.com/alexfayers/llm-prompts/commit/0a5a23a31f42d3376f014c00f80bf697b3eb82f4))
* **pi-context:** deliver fork results at the end of a busy turn and start a cancelled fork once ([#841](https://github.com/alexfayers/llm-prompts/issues/841)) ([4b34c42](https://github.com/alexfayers/llm-prompts/commit/4b34c42023da9175875c49114537efd69327c61a))
* **pi-context:** give read-only forks a shared agent dir so they share a cache prefix ([#778](https://github.com/alexfayers/llm-prompts/issues/778)) ([f67daee](https://github.com/alexfayers/llm-prompts/commit/f67daeebb00b795c98cae9d501a0fb33da49ec89))
* **pi-context:** keep a session without a UI waiting for the children of a cold stub ([#887](https://github.com/alexfayers/llm-prompts/issues/887)) ([f8ee62b](https://github.com/alexfayers/llm-prompts/commit/f8ee62bc9673835983ee86dab49c760d6c8ee8c6))
* **pi-context:** keep the lead's tool loadout in a warm fork's seed after a compaction ([#866](https://github.com/alexfayers/llm-prompts/issues/866)) ([0c08491](https://github.com/alexfayers/llm-prompts/commit/0c0849191f41823c5fdd6fc1011e1cff51baab2b))
* **pi-context:** land a writer that pushed a branch it switched to by that push ([#881](https://github.com/alexfayers/llm-prompts/issues/881)) ([02c3ecd](https://github.com/alexfayers/llm-prompts/commit/02c3ecdd2440403775bfbdef6a90c4b765e039c7))
* **pi-context:** restore only the latest entry of each needed run ([#796](https://github.com/alexfayers/llm-prompts/issues/796)) ([72d296d](https://github.com/alexfayers/llm-prompts/commit/72d296d4b663220cb726b3c9bcfd36fbc94200e0))
* **pi-context:** say cache time left in the warm-fork hint and keep escalation phrases whole ([#850](https://github.com/alexfayers/llm-prompts/issues/850)) ([8a87e06](https://github.com/alexfayers/llm-prompts/commit/8a87e06b2ab43a51c3f921b117388ac59147eeb3))
* **pi-context:** steer fork results into the lead's turn with a live fork count ([#836](https://github.com/alexfayers/llm-prompts/issues/836)) ([6738c58](https://github.com/alexfayers/llm-prompts/commit/6738c5881c4bedb428997abb039c97bb92239e60))
* **pi-context:** summarise large forks through the model registry ([#828](https://github.com/alexfayers/llm-prompts/issues/828)) ([34f1221](https://github.com/alexfayers/llm-prompts/commit/34f12214ee1226926a5d09cda0e816b179386f9e))
* **pi:** read process lists larger than 1 MiB in pane-reaper ([#861](https://github.com/alexfayers/llm-prompts/issues/861)) ([a4b2461](https://github.com/alexfayers/llm-prompts/commit/a4b24615019daa5913704621940a101cd062e934))
* **pi:** read the running pi version from the pi on PATH ([#844](https://github.com/alexfayers/llm-prompts/issues/844)) ([676dd20](https://github.com/alexfayers/llm-prompts/commit/676dd209cbe979aba67c16547e824946f1754d3e))
* quiet two noisy update output lines ([#854](https://github.com/alexfayers/llm-prompts/issues/854)) ([99c34bd](https://github.com/alexfayers/llm-prompts/commit/99c34bdd7427cd218627b5d1e5b28eb12c157958))
* read background git status without taking the index lock ([#882](https://github.com/alexfayers/llm-prompts/issues/882)) ([b38f816](https://github.com/alexfayers/llm-prompts/commit/b38f816e8933f517deb0c8bd82e0f4e93046d983))
* **watch:** report author PRs that merged or closed between polls ([#820](https://github.com/alexfayers/llm-prompts/issues/820)) ([cc3184f](https://github.com/alexfayers/llm-prompts/commit/cc3184f1285ef2100c45339dc440c5002f649845))


### Performance Improvements

* batch git reads and ref writes in contribute sync ([#741](https://github.com/alexfayers/llm-prompts/issues/741)) ([2f3378c](https://github.com/alexfayers/llm-prompts/commit/2f3378c1797d7af0d66e267cbc8fd88b6a918c6d))
* **pi-context:** scan the session for open asks once per branch change in the widget ([#794](https://github.com/alexfayers/llm-prompts/issues/794)) ([685ed75](https://github.com/alexfayers/llm-prompts/commit/685ed75e68dd4dc899962876ba442c125f65ef9d))
* **test:** split pytest workers between concurrent test runs ([#712](https://github.com/alexfayers/llm-prompts/issues/712)) ([a58ecb8](https://github.com/alexfayers/llm-prompts/commit/a58ecb8fdf0a9bff576d7767ec29924c460f6254))


### Miscellaneous Chores

* **deps:** update all non-major dependencies ([#758](https://github.com/alexfayers/llm-prompts/issues/758)) ([089f377](https://github.com/alexfayers/llm-prompts/commit/089f377cfa990f53845aef638c53478d54e90f8c))
* **deps:** update all non-major dependencies ([#760](https://github.com/alexfayers/llm-prompts/issues/760)) ([ae523df](https://github.com/alexfayers/llm-prompts/commit/ae523dff6989aec1921e320e8f0953801aa07b7a))
* **deps:** update all non-major dependencies ([#829](https://github.com/alexfayers/llm-prompts/issues/829)) ([5ab2e77](https://github.com/alexfayers/llm-prompts/commit/5ab2e77298954be29e058a561bc19ac40a54d865))
* **deps:** update all non-major dependencies ([#888](https://github.com/alexfayers/llm-prompts/issues/888)) ([4d45565](https://github.com/alexfayers/llm-prompts/commit/4d45565040814756cc72931b126ea224a39f9491))
* **deps:** update pi extensions ([#830](https://github.com/alexfayers/llm-prompts/issues/830)) ([0c77b8f](https://github.com/alexfayers/llm-prompts/commit/0c77b8f451885e24c00dc515071cb870998fd071))
* **deps:** update pi extensions ([#873](https://github.com/alexfayers/llm-prompts/issues/873)) ([2abc286](https://github.com/alexfayers/llm-prompts/commit/2abc2865b6137cb2ef76fe9d4ace13d01e3a2ed4))
* **deps:** update pi extensions ([#889](https://github.com/alexfayers/llm-prompts/issues/889)) ([0e7cde5](https://github.com/alexfayers/llm-prompts/commit/0e7cde500bd9fa9d3e41aa3e9e0402741aa08f9d))
* **deps:** update pi extensions ([#891](https://github.com/alexfayers/llm-prompts/issues/891)) ([3f0b373](https://github.com/alexfayers/llm-prompts/commit/3f0b3735e37229fcb393f4c3947ba9138795474d))

## [0.9.0](https://github.com/alexfayers/llm-prompts/compare/v0.8.0...v0.9.0) (2026-11-26)


### ⚠ BREAKING CHANGES

* **contribute:** stop stacking same-repo PRs and keep hand edits across syncs ([#497](https://github.com/alexfayers/llm-prompts/issues/497))

### Features

* **ask-codex:** review through a GPT fork on pi ([#617](https://github.com/alexfayers/llm-prompts/issues/617)) ([1f02acc](https://github.com/alexfayers/llm-prompts/commit/1f02acc7b2370be45c8d6424e28b682cfb5f03af))
* **benchmark:** measure a pi feature on and off with --feature ([#728](https://github.com/alexfayers/llm-prompts/issues/728)) ([fc42d7c](https://github.com/alexfayers/llm-prompts/commit/fc42d7cd90d269ac2a43111a506450c19dbbf69f))
* **checkpoint:** end a rewind fold with a reminder to keep using checkpoints ([#688](https://github.com/alexfayers/llm-prompts/issues/688)) ([f81fa3c](https://github.com/alexfayers/llm-prompts/commit/f81fa3c5f9dccfd092de208eed0adc548f4e7120))
* **checkpoint:** suggest a rewind when folding a long run costs less than carrying it ([#692](https://github.com/alexfayers/llm-prompts/issues/692)) ([790ecb8](https://github.com/alexfayers/llm-prompts/commit/790ecb85446aa2ac27efc31772cf1a4eaad56217))
* **claude-code:** set CLAUDE_CODE_ENABLE_TODO_TOOLS in Claude Code settings on install ([#740](https://github.com/alexfayers/llm-prompts/issues/740)) ([6ff33ea](https://github.com/alexfayers/llm-prompts/commit/6ff33eab71dba87b0cc26953dbe1d3a0f4048696))
* **commit-guard:** skip a test run when the files and tool versions already passed ([#695](https://github.com/alexfayers/llm-prompts/issues/695)) ([ff8486e](https://github.com/alexfayers/llm-prompts/commit/ff8486e93ed77cf303dc9e6e8fab63724717d533))
* **contribute:** check a PR body against the template before it is pushed ([#711](https://github.com/alexfayers/llm-prompts/issues/711)) ([70303f0](https://github.com/alexfayers/llm-prompts/commit/70303f0ac7c537c4c16058c11287abb754cf3499))
* **contribute:** link a dependency on a PR in any repo with --depends-on ([#545](https://github.com/alexfayers/llm-prompts/issues/545)) ([a61fc61](https://github.com/alexfayers/llm-prompts/commit/a61fc618707e980dfdfebee11ce8d61ead15e5e3))
* **contribute:** mark a PR ready with owner-reviewed and auto-merge in one step ([#725](https://github.com/alexfayers/llm-prompts/issues/725)) ([9eb6f86](https://github.com/alexfayers/llm-prompts/commit/9eb6f86d2a3a3cdc91da56c61f5a69664bef6cc5))
* **contribute:** stop stacking same-repo PRs and keep hand edits across syncs ([#497](https://github.com/alexfayers/llm-prompts/issues/497)) ([c98129b](https://github.com/alexfayers/llm-prompts/commit/c98129b52a9547a703fec6ef40fb5041c50eb352))
* **delegation:** reuse a warm fork before starting a cold one ([#690](https://github.com/alexfayers/llm-prompts/issues/690)) ([d2c3756](https://github.com/alexfayers/llm-prompts/commit/d2c3756a5a9e88d0fdd95a10252703136b55b78a))
* fail prompt sources with a prose line over 200 characters ([#546](https://github.com/alexfayers/llm-prompts/issues/546)) ([9bc318b](https://github.com/alexfayers/llm-prompts/commit/9bc318bfcf1b124bfdd87df7d8a85c1bf77e4144))
* **guards:** drop -e from set calls instead of blocking them ([#752](https://github.com/alexfayers/llm-prompts/issues/752)) ([89ee612](https://github.com/alexfayers/llm-prompts/commit/89ee6124ee7a70834e52797188831b5284cc2b1f))
* **install:** join Claude Code rules into one file in a fixed order ([#745](https://github.com/alexfayers/llm-prompts/issues/745)) ([738a27c](https://github.com/alexfayers/llm-prompts/commit/738a27cab9e2a12d4fbd34b31841cb2aae12c82b))
* keep few reviews in flight at once ([#578](https://github.com/alexfayers/llm-prompts/issues/578)) ([98e5964](https://github.com/alexfayers/llm-prompts/commit/98e5964faaa1c5b817eb7bc64d52562404bc189c))
* let a rule load only when its load_when condition holds or a paths file is read (+1 more) ([#571](https://github.com/alexfayers/llm-prompts/issues/571)) ([a6fa9dc](https://github.com/alexfayers/llm-prompts/commit/a6fa9dcf9a14e9f893b4c429314980a118ef9820))
* **pi-context:** cap each fork's memory and CPU in a systemd scope ([#718](https://github.com/alexfayers/llm-prompts/issues/718)) ([6e562de](https://github.com/alexfayers/llm-prompts/commit/6e562de22a1b927c14824d65b1812201dba9e4b3))
* **pi-context:** copy only history after the last compaction in warm forks ([#705](https://github.com/alexfayers/llm-prompts/issues/705)) ([f23431a](https://github.com/alexfayers/llm-prompts/commit/f23431a2be2104cce7be466eac2958edbb6d9878))
* **pi-context:** fork from a finished fork's session ([#625](https://github.com/alexfayers/llm-prompts/issues/625)) ([a6dff65](https://github.com/alexfayers/llm-prompts/commit/a6dff656a111fbb605e2613380ef7904246bf681))
* **pi-context:** keep 600 characters of a fork's summary in its result ([#666](https://github.com/alexfayers/llm-prompts/issues/666)) ([2e02dcf](https://github.com/alexfayers/llm-prompts/commit/2e02dcf301a1f22fbd23214835ee95d9ac11c251))
* **pi-context:** queue a fork over a configurable live limit ([#674](https://github.com/alexfayers/llm-prompts/issues/674)) ([d271d34](https://github.com/alexfayers/llm-prompts/commit/d271d34d8facec6b75eddc8979c8a96f4ccd0a01))
* **pi-context:** resume a finished fork when fork_steer names it ([#673](https://github.com/alexfayers/llm-prompts/issues/673)) ([1bdff01](https://github.com/alexfayers/llm-prompts/commit/1bdff01d8ad0776a73e9c1b75abeae49345a3fc4))
* **pi-context:** run every fork in the background ([#676](https://github.com/alexfayers/llm-prompts/issues/676)) ([cc2c01d](https://github.com/alexfayers/llm-prompts/commit/cc2c01d9b054b6c0b47c3e859552fcea0d21fd2d))
* **pi-context:** start a fork over 150k tokens of context cold with a summary ([#710](https://github.com/alexfayers/llm-prompts/issues/710)) ([3c35ec5](https://github.com/alexfayers/llm-prompts/commit/3c35ec5731feb40fcf255b27a6030dd83b6e4c0e))
* **pi-context:** start no language server in a read-only fork ([#708](https://github.com/alexfayers/llm-prompts/issues/708)) ([7d620e4](https://github.com/alexfayers/llm-prompts/commit/7d620e4ac6a179fb8348f6975a2ee4d1545f9c0c))
* **pi:** delegates end with a typed reply tool ([#749](https://github.com/alexfayers/llm-prompts/issues/749)) ([1fecdd8](https://github.com/alexfayers/llm-prompts/commit/1fecdd8683063a7ef4c77b88763e971f29237fd7))
* **pi:** move the pi.dev curl install to the npm install on update ([#685](https://github.com/alexfayers/llm-prompts/issues/685)) ([8b4c408](https://github.com/alexfayers/llm-prompts/commit/8b4c40892b8284041391de3431696e130c410a7f))
* **plugins:** install agents shipped by plugin checkouts ([#748](https://github.com/alexfayers/llm-prompts/issues/748)) ([624ac2c](https://github.com/alexfayers/llm-prompts/commit/624ac2cbd17d68071870520af931cf9ae0633106))
* **pr-review:** add a review loop guide with a stop rule ([#626](https://github.com/alexfayers/llm-prompts/issues/626)) ([a2b0b98](https://github.com/alexfayers/llm-prompts/commit/a2b0b98c5188e2d963fd63ab83a85a3bfd92cd96))
* **pr-review:** narrow re-review rounds to the fix and its regressions ([#707](https://github.com/alexfayers/llm-prompts/issues/707)) ([ba41e8e](https://github.com/alexfayers/llm-prompts/commit/ba41e8ec59622c8c92d361cda321392adbb7acec))
* **pr-review:** shrink your own diff before pushing ([#580](https://github.com/alexfayers/llm-prompts/issues/580)) ([3c78ee5](https://github.com/alexfayers/llm-prompts/commit/3c78ee51033525f411f442d29df445f0015a4659))
* **pr:** add a pr command that checks size, rebases and readies a PR ([#727](https://github.com/alexfayers/llm-prompts/issues/727)) ([349d522](https://github.com/alexfayers/llm-prompts/commit/349d5223ad9491656442ac1d2e454a915bb2feca))
* **prompts:** require jq to parse JSON instead of inline scripts ([#747](https://github.com/alexfayers/llm-prompts/issues/747)) ([509a5d6](https://github.com/alexfayers/llm-prompts/commit/509a5d6fbe9534b2f4626e1c40c5208afa461750))
* **pr:** review and fix a PR through pi or claude before marking it ready ([#733](https://github.com/alexfayers/llm-prompts/issues/733)) ([ff0f76c](https://github.com/alexfayers/llm-prompts/commit/ff0f76cecec255a7a363b8c22fe407a9f3dd7151))
* **size-guard:** name the amount to cut in a prompt-size block ([#684](https://github.com/alexfayers/llm-prompts/issues/684)) ([000c088](https://github.com/alexfayers/llm-prompts/commit/000c088683a9ac9bdbcfc4a62fe057f9322c55ae))
* **watch:** gh-pr follows every open PR of an author ([#714](https://github.com/alexfayers/llm-prompts/issues/714)) ([b1fb84d](https://github.com/alexfayers/llm-prompts/commit/b1fb84d5e2fee7dd3af2a70a98f03cbd8978b4db))


### Bug Fixes

* **contribute:** leave merge commits out of the PR What list ([#621](https://github.com/alexfayers/llm-prompts/issues/621)) ([4d3952a](https://github.com/alexfayers/llm-prompts/commit/4d3952a2365e2ce8013bb053d42e90547ff4a138))
* **install:** read the pi that sessions run for the version drift check ([#679](https://github.com/alexfayers/llm-prompts/issues/679)) ([f992295](https://github.com/alexfayers/llm-prompts/commit/f9922951f88ebfcf5c80e572900bfb2194e089dd))
* **pi-context:** accept an OUTCOME line that opens with an emoji ([#627](https://github.com/alexfayers/llm-prompts/issues/627)) ([327afc9](https://github.com/alexfayers/llm-prompts/commit/327afc915d746be769e81f6ead8b54bc72686ce7))
* **pi-context:** clear handled forks from the background forks widget and show their source ([#691](https://github.com/alexfayers/llm-prompts/issues/691)) ([568c172](https://github.com/alexfayers/llm-prompts/commit/568c1728ca4fc9dcfa2a05b996f270259a80b417))
* **pi-context:** keep the bridge socket path short ([#629](https://github.com/alexfayers/llm-prompts/issues/629)) ([080337d](https://github.com/alexfayers/llm-prompts/commit/080337de258dfe539e50671d69afc0ccc5c06cb7))
* **pi-context:** land a writer on the remote branch it already pushed to ([#667](https://github.com/alexfayers/llm-prompts/issues/667)) ([78014af](https://github.com/alexfayers/llm-prompts/commit/78014af8ea109c016a09665a8bd3794f35df07a8))
* **pi-context:** land a writer that folded a fixup into a PR branch commit ([#669](https://github.com/alexfayers/llm-prompts/issues/669)) ([31ffb45](https://github.com/alexfayers/llm-prompts/commit/31ffb4520ae660adf353784ad98f80f57bae802a))
* **pi:** show live fork count and context tokens in the context-total status bar ([#734](https://github.com/alexfayers/llm-prompts/issues/734)) ([e45df99](https://github.com/alexfayers/llm-prompts/commit/e45df99c05441e7f1f23981c622c402917aba544))
* **setup:** reinstall a tool when its configured source changes ([#670](https://github.com/alexfayers/llm-prompts/issues/670)) ([9727749](https://github.com/alexfayers/llm-prompts/commit/97277492e52686769047eec78dbf51f92f8500e1))
* **tower-do-slim:** stop board notes in forks and note each revision once ([#703](https://github.com/alexfayers/llm-prompts/issues/703)) ([a669e2e](https://github.com/alexfayers/llm-prompts/commit/a669e2ebe32133f5ce7a34da72dc65fad1549af1))
* **watch:** gh-pr ignores cancelled checks when deciding ci=fail ([#723](https://github.com/alexfayers/llm-prompts/issues/723)) ([499d9d5](https://github.com/alexfayers/llm-prompts/commit/499d9d5c88226f58e4cdb0a6fbaca2ba6118d618))
* **watch:** gh-pr matches a check across rerun attempts ([#738](https://github.com/alexfayers/llm-prompts/issues/738)) ([03f61d7](https://github.com/alexfayers/llm-prompts/commit/03f61d79c253f7687c0f5d80a785c0096a5a6d31))


### Performance Improvements

* answer contribute sync history reads from one snapshot ([#724](https://github.com/alexfayers/llm-prompts/issues/724)) ([97a4132](https://github.com/alexfayers/llm-prompts/commit/97a41325060cbf000a698789c5a0995a963b6a4c))
* cut git spawns in contribute sync ([#719](https://github.com/alexfayers/llm-prompts/issues/719)) ([107769c](https://github.com/alexfayers/llm-prompts/commit/107769c11ffddb0dd17dade07164ffae20251809))
* **tower-do:** fold the task board file only when it changes ([#726](https://github.com/alexfayers/llm-prompts/issues/726)) ([bdfc08f](https://github.com/alexfayers/llm-prompts/commit/bdfc08ffa739a4f905ee471e2fdb13e0465c244c))


### Miscellaneous Chores

* **deps:** update all non-major dependencies ([#628](https://github.com/alexfayers/llm-prompts/issues/628)) ([df54a9a](https://github.com/alexfayers/llm-prompts/commit/df54a9a2e1a809b56e4c4a88697181b7afac0109))
* sync shared files from llm-prompts-ci ([#624](https://github.com/alexfayers/llm-prompts/issues/624)) ([0202fcb](https://github.com/alexfayers/llm-prompts/commit/0202fcbd1424c14022aa41026e0d10ce19b6ddc1))

## [0.8.0](https://github.com/alexfayers/llm-prompts/compare/v0.7.0...v0.8.0) (2026-11-25)


### Features

* **guards:** let a test gate match its command by pattern ([#583](https://github.com/alexfayers/llm-prompts/issues/583)) ([b2b4193](https://github.com/alexfayers/llm-prompts/commit/b2b41932c768a7e4db38df9e1ad642b7bbf36beb))
* reinstall one pi extension with update --only ([#613](https://github.com/alexfayers/llm-prompts/issues/613)) ([8720bef](https://github.com/alexfayers/llm-prompts/commit/8720bef91a9fe3d68d1d74bdaf5f21372b7c7abc))
* **rules:** pick the cheapest option that fully works ([#535](https://github.com/alexfayers/llm-prompts/issues/535)) ([657f883](https://github.com/alexfayers/llm-prompts/commit/657f883c92518af3b5239a67d4b1b2600fa1df71))
* **size:** credit collection budget for declared overlay files ([#618](https://github.com/alexfayers/llm-prompts/issues/618)) ([7ac9d59](https://github.com/alexfayers/llm-prompts/commit/7ac9d59b62c2e73018ede517f2ddeda5455e6ac7))


### Bug Fixes

* **benchmark:** drop the host's pi-context vars from cell envs (+5 more) ([#563](https://github.com/alexfayers/llm-prompts/issues/563)) ([5d19aa9](https://github.com/alexfayers/llm-prompts/commit/5d19aa9c1888a5767a5ecd1e61ef6cb826e88f46))
* **contribute:** drop a merged worktree's main copy when its local branch differs from the PR head ([#620](https://github.com/alexfayers/llm-prompts/issues/620)) ([a9a0c8b](https://github.com/alexfayers/llm-prompts/commit/a9a0c8ba9c352ca978ec413360e49c788eebd968))
* **guards:** count a redirected test run before a read-only && step and name the counting forms ([#538](https://github.com/alexfayers/llm-prompts/issues/538)) ([1ab5749](https://github.com/alexfayers/llm-prompts/commit/1ab57492173dd5c7e5a466151dbf7b61bd8ecb27))
* **pi-context:** count fork usage without inherited history ([#616](https://github.com/alexfayers/llm-prompts/issues/616)) ([cbf2e4f](https://github.com/alexfayers/llm-prompts/commit/cbf2e4f18c7edc74cffe77d3077f89be55d87e72))
* **rules:** exempt the delegate timer from the coding-shell sleep ban ([#602](https://github.com/alexfayers/llm-prompts/issues/602)) ([86871d1](https://github.com/alexfayers/llm-prompts/commit/86871d1dc07e215e8153615443bf39cc2901849a))
* **update:** give the model the full changelog whenever an update is found or starts ([#543](https://github.com/alexfayers/llm-prompts/issues/543)) ([32cfffd](https://github.com/alexfayers/llm-prompts/commit/32cfffd789d0e492aa9ece33866b6cdabd40c005))


### Performance Improvements

* **update:** refresh the update check in the background ([#561](https://github.com/alexfayers/llm-prompts/issues/561)) ([db2979d](https://github.com/alexfayers/llm-prompts/commit/db2979d74f83c4a86ff3c8a252553a23935ec625))


### Miscellaneous Chores

* **deps:** update github actions ([#595](https://github.com/alexfayers/llm-prompts/issues/595)) ([f3558a7](https://github.com/alexfayers/llm-prompts/commit/f3558a70afd228ad673164c911135d0887cea08d))
* **deps:** update pi extensions ([#597](https://github.com/alexfayers/llm-prompts/issues/597)) ([d2ddfb9](https://github.com/alexfayers/llm-prompts/commit/d2ddfb9d15c3e4f01274f219cc1bde6be267cf26))
* **deps:** update pi extensions ([#615](https://github.com/alexfayers/llm-prompts/issues/615)) ([eaa28ef](https://github.com/alexfayers/llm-prompts/commit/eaa28ef4d6cb458f1ee00181a8d6b8ecde9d44aa))

## [0.7.0](https://github.com/alexfayers/llm-prompts/compare/v0.6.3...v0.7.0) (2026-11-24)


### Features

* add opencode as an install target ([#548](https://github.com/alexfayers/llm-prompts/issues/548)) ([1e4a8a6](https://github.com/alexfayers/llm-prompts/commit/1e4a8a6bd74885da9ce0d68d8b3d077e7f6b62db))
* install cline-hooks for opencode ([#549](https://github.com/alexfayers/llm-prompts/issues/549)) ([1fbbd00](https://github.com/alexfayers/llm-prompts/commit/1fbbd00da42b49fe983167bdc3a9504d8c639aad))


### Bug Fixes

* keep the old file when a managed file write fails ([#611](https://github.com/alexfayers/llm-prompts/issues/611)) ([278998c](https://github.com/alexfayers/llm-prompts/commit/278998c316ba70f3742a7ce7ed1054c07b07b534))
* **pi-context:** send main's prompt cache key from a warm fork ([#586](https://github.com/alexfayers/llm-prompts/issues/586)) ([0d20825](https://github.com/alexfayers/llm-prompts/commit/0d2082580358f66a393f6f5db3a2c6d53e19cffd))
* **pi:** rebuild the board note from visible notes and skip nested tool results ([#610](https://github.com/alexfayers/llm-prompts/issues/610)) ([6f14f9b](https://github.com/alexfayers/llm-prompts/commit/6f14f9bdbedb960d7a67aecbb0b9e627e13e0cb1))
* **update:** run the automatic update while unrelated forks run ([#585](https://github.com/alexfayers/llm-prompts/issues/585)) ([dac3db8](https://github.com/alexfayers/llm-prompts/commit/dac3db883275a5077d79de97e4869ccac3ad49ea))


### Miscellaneous Chores

* **deps:** update all non-major dependencies ([#607](https://github.com/alexfayers/llm-prompts/issues/607)) ([a936ae6](https://github.com/alexfayers/llm-prompts/commit/a936ae6f4cae558278ecbd6b4fca6708b8c381bd))
* run the just checks in parallel ([#612](https://github.com/alexfayers/llm-prompts/issues/612)) ([73c288c](https://github.com/alexfayers/llm-prompts/commit/73c288c2c5e4ea86c93bace3503d6adce389da6a))

## [0.6.3](https://github.com/alexfayers/llm-prompts/compare/v0.6.2...v0.6.3) (2026-11-23)


### Bug Fixes

* **pi:** time out a stuck tower_do_patch board call and stop it holding the nested-call queue ([#570](https://github.com/alexfayers/llm-prompts/issues/570)) ([6bbda79](https://github.com/alexfayers/llm-prompts/commit/6bbda79bf8d5ac386e423ce174430b0deabc98d3))


### Miscellaneous Chores

* **deps:** lock file maintenance ([#605](https://github.com/alexfayers/llm-prompts/issues/605)) ([55cd399](https://github.com/alexfayers/llm-prompts/commit/55cd399fc1187d018809197f18285aa1ed15dca4))

## [0.6.2](https://github.com/alexfayers/llm-prompts/compare/v0.6.1...v0.6.2) (2026-11-22)


### Miscellaneous Chores

* **deps:** update all non-major dependencies to v1.6.0 ([#596](https://github.com/alexfayers/llm-prompts/issues/596)) ([1d020d9](https://github.com/alexfayers/llm-prompts/commit/1d020d9003cdec8edbc27f605b31d0cf006a53d2))
* **deps:** update github actions ([#599](https://github.com/alexfayers/llm-prompts/issues/599)) ([e6891eb](https://github.com/alexfayers/llm-prompts/commit/e6891eb09480fc379c0e3738b6d7ffa8c7add280))

## [0.6.1](https://github.com/alexfayers/llm-prompts/compare/v0.6.0...v0.6.1) (2026-11-21)


### Bug Fixes

* **session-start:** allow running the checklist on Python 3.9 ([#589](https://github.com/alexfayers/llm-prompts/issues/589)) ([7f590d3](https://github.com/alexfayers/llm-prompts/commit/7f590d3376a5be6344c363650fc9f1fe3fbaafaa))
* **watch:** end a --follow watch at a source's terminal state ([#547](https://github.com/alexfayers/llm-prompts/issues/547)) ([8805414](https://github.com/alexfayers/llm-prompts/commit/88054141be5191b3c0e4f237523876b9745ae4f0))


### Miscellaneous Chores

* sync shared files from llm-prompts-ci ([#592](https://github.com/alexfayers/llm-prompts/issues/592)) ([0822389](https://github.com/alexfayers/llm-prompts/commit/082238976ce198ad4841812bc466ce6253ba915e))

## [0.6.0](https://github.com/alexfayers/llm-prompts/compare/v0.5.0...v0.6.0) (2026-11-20)


### Features

* **mcp-hints:** shorten the MCP tool list ([#564](https://github.com/alexfayers/llm-prompts/issues/564)) ([196ac1e](https://github.com/alexfayers/llm-prompts/commit/196ac1e8637162fbce2263a2f175337d456653ca))
* **pi:** tell agents to pass taskKey to tower_do_status ([#565](https://github.com/alexfayers/llm-prompts/issues/565)) ([8bfaa3d](https://github.com/alexfayers/llm-prompts/commit/8bfaa3d6b52cc1e67bfefd9d0e1b70520de3e7ba))
* **prompts:** require the simplest shell command without default-only flags ([#568](https://github.com/alexfayers/llm-prompts/issues/568)) ([23d84f6](https://github.com/alexfayers/llm-prompts/commit/23d84f6f4cc69a6008b22af9132a96976f676a6d))
* **update:** show users the version and changelog link, give agents the full changelog ([#557](https://github.com/alexfayers/llm-prompts/issues/557)) ([8c93e72](https://github.com/alexfayers/llm-prompts/commit/8c93e72ba20d86303e5ee89817e8821490b40fc8))


### Bug Fixes

* **auto-update:** ignore untracked files when checking for local changes (+2 more) ([#558](https://github.com/alexfayers/llm-prompts/issues/558)) ([485eba2](https://github.com/alexfayers/llm-prompts/commit/485eba27f7c2ecc610e6b0ade3aea705644d01f8))
* **benchmark:** run each variant's hooks from its own build ([#574](https://github.com/alexfayers/llm-prompts/issues/574)) ([16c63e2](https://github.com/alexfayers/llm-prompts/commit/16c63e27930a0a55d684b54624483e28989a454d))
* **checkpoint:** give the checkpoint advice only in the first nudge after a reset ([#567](https://github.com/alexfayers/llm-prompts/issues/567)) ([cabcd0d](https://github.com/alexfayers/llm-prompts/commit/cabcd0d3ba1ddda232f2289994d102912a4fd4ff))
* **install:** keep pi's managed manifest records across a frozen install ([#569](https://github.com/alexfayers/llm-prompts/issues/569)) ([984dd8f](https://github.com/alexfayers/llm-prompts/commit/984dd8f1281c5f98d187d2bf04d4c3a50761175e))
* **pi-context:** accept an empty ref at the end of an outcome line ([#566](https://github.com/alexfayers/llm-prompts/issues/566)) ([ad12c50](https://github.com/alexfayers/llm-prompts/commit/ad12c50772b29aaa9fd666db176a3b3cb854fb3c))
* **update:** update moved release tags instead of failing the fetch ([#556](https://github.com/alexfayers/llm-prompts/issues/556)) ([cc96d66](https://github.com/alexfayers/llm-prompts/commit/cc96d662938ffddf82828a369b2ad6a17bcc6e20))


### Performance Improvements

* **hooks:** load telemetry only when the plugin sends it (+1 more) ([#579](https://github.com/alexfayers/llm-prompts/issues/579)) ([a50c5c3](https://github.com/alexfayers/llm-prompts/commit/a50c5c33b6e5b0c958c32bdec9e4e57ae6513daf))


### Miscellaneous Chores

* **deps:** update github actions ([#588](https://github.com/alexfayers/llm-prompts/issues/588)) ([3ab8ad4](https://github.com/alexfayers/llm-prompts/commit/3ab8ad439901ef01e08a5cf2845b6c20ddc4c757))
* **deps:** update pi extensions ([#572](https://github.com/alexfayers/llm-prompts/issues/572)) ([8b69d84](https://github.com/alexfayers/llm-prompts/commit/8b69d8470b5570451944a971dfa2df43a2408557))
* **deps:** update pi extensions ([#576](https://github.com/alexfayers/llm-prompts/issues/576)) ([0e8b16f](https://github.com/alexfayers/llm-prompts/commit/0e8b16fe35d680b2dd1eb1debca4d670d88b6d9a))
* **deps:** update pi extensions ([#584](https://github.com/alexfayers/llm-prompts/issues/584)) ([3aaef29](https://github.com/alexfayers/llm-prompts/commit/3aaef29a80c0ef3144f2fa12c0dfaf52da2a2585))

## [0.5.0](https://github.com/alexfayers/llm-prompts/compare/v0.4.0...v0.5.0) (2026-11-19)


### Features

* **benchmark:** show a live view of running cells on a terminal ([#562](https://github.com/alexfayers/llm-prompts/issues/562)) ([dd19498](https://github.com/alexfayers/llm-prompts/commit/dd19498e75bceaeb87f66bc02364964c484cb2e8))
* **pi-context:** let a setting allow extra MCP tools for delegates ([#555](https://github.com/alexfayers/llm-prompts/issues/555)) ([98a5b63](https://github.com/alexfayers/llm-prompts/commit/98a5b638d24f61dece0be31e07447bb4f9ad98da))
* **prompts:** test real-use states and check rule compressions ([#528](https://github.com/alexfayers/llm-prompts/issues/528)) ([780f692](https://github.com/alexfayers/llm-prompts/commit/780f6922e756da2afc5874c21d9782e00ffd49a2))
* **telemetry:** send each source's release tag in versions ([#559](https://github.com/alexfayers/llm-prompts/issues/559)) ([54b60dc](https://github.com/alexfayers/llm-prompts/commit/54b60dc253df94bdb418ed1179ad142255882dcd))


### Bug Fixes

* **install:** hand the update lock to the install --no-update child ([#552](https://github.com/alexfayers/llm-prompts/issues/552)) ([c7c08f8](https://github.com/alexfayers/llm-prompts/commit/c7c08f879bf40b9eab448f2f81fddb793b3e645c))
* **update:** show git's error when an update check fails ([#551](https://github.com/alexfayers/llm-prompts/issues/551)) ([1f80a99](https://github.com/alexfayers/llm-prompts/commit/1f80a9930cbfbdf6f429809057ab5e6657c466ee))


### Performance Improvements

* **update:** fetch each checkout once per update ([#560](https://github.com/alexfayers/llm-prompts/issues/560)) ([b7a42f5](https://github.com/alexfayers/llm-prompts/commit/b7a42f57154f734d75a44593bb9d54cd8bd64f9c))


### Miscellaneous Chores

* sync shared files from llm-prompts-ci ([#553](https://github.com/alexfayers/llm-prompts/issues/553)) ([5c6c18c](https://github.com/alexfayers/llm-prompts/commit/5c6c18cf39d0f429c845c017eb3ef51bf39a4392))

## [0.4.0](https://github.com/alexfayers/llm-prompts/compare/v0.3.0...v0.4.0) (2026-11-18)


### ⚠ BREAKING CHANGES

* **pi:** delegate to cache-sharing forks and cut token use, retiring herdsman ([#513](https://github.com/alexfayers/llm-prompts/issues/513))

### Features

* **pi:** accept a tier name as a fork's model ([#540](https://github.com/alexfayers/llm-prompts/issues/540)) ([16d5d11](https://github.com/alexfayers/llm-prompts/commit/16d5d1165ac17923081a5352b645a3fbe82fd965))
* **pi:** add checkpoint extension ([#488](https://github.com/alexfayers/llm-prompts/issues/488)) ([dd08350](https://github.com/alexfayers/llm-prompts/commit/dd08350ed907ab38627b295c6d3fcf60e8d75821))
* **pi:** delegate to cache-sharing forks and cut token use, retiring herdsman ([#513](https://github.com/alexfayers/llm-prompts/issues/513)) ([694f04d](https://github.com/alexfayers/llm-prompts/commit/694f04d07ba9efe5c7c2f9bebf116e652263e25c))
* **prompts:** tighten author rules to avoid review rework ([#482](https://github.com/alexfayers/llm-prompts/issues/482)) ([51635ac](https://github.com/alexfayers/llm-prompts/commit/51635ac033e8ba9405c68a26de4763e829603765))
* **update:** hold the background update while a pi fork runs and say to reload ([#542](https://github.com/alexfayers/llm-prompts/issues/542)) ([751f6b4](https://github.com/alexfayers/llm-prompts/commit/751f6b4f6ae0ebc44f31488ebac29d25bc5e5e3c))
* **update:** update automatically at session start ([#533](https://github.com/alexfayers/llm-prompts/issues/533)) ([42eb4eb](https://github.com/alexfayers/llm-prompts/commit/42eb4eb93c00f1299560c2c55354d46a49421da2))


### Bug Fixes

* **pi:** accept an OUTCOME line with text after its ref ([#539](https://github.com/alexfayers/llm-prompts/issues/539)) ([2a7b94a](https://github.com/alexfayers/llm-prompts/commit/2a7b94aa05da25161b86785cd601f53fd7ef73b0))
* **pi:** send a warm fork main's system prompt and tools so it reads main's prompt cache ([#541](https://github.com/alexfayers/llm-prompts/issues/541)) ([51ac511](https://github.com/alexfayers/llm-prompts/commit/51ac511c6c7c0fc0077c53b4b284aa9e81fdbaf8))
* **update:** drop empty copies of merged pull requests from a current main ([#537](https://github.com/alexfayers/llm-prompts/issues/537)) ([6403574](https://github.com/alexfayers/llm-prompts/commit/64035741cc4c8300e6a217022eeac82589d1083a))
* **update:** drop local copies of merged pull requests when syncing main ([#536](https://github.com/alexfayers/llm-prompts/issues/536)) ([2f09b22](https://github.com/alexfayers/llm-prompts/commit/2f09b229aeb4b9a0e337d8efe6e3b5a0ccb894c7))
* **update:** skip closed pull requests when looking for a commit's open copy ([#534](https://github.com/alexfayers/llm-prompts/issues/534)) ([c24f68c](https://github.com/alexfayers/llm-prompts/commit/c24f68cd6adea2034a17b8f41cf97466c56ca7b4))


### Miscellaneous Chores

* **deps:** update pi extensions ([#531](https://github.com/alexfayers/llm-prompts/issues/531)) ([74fe711](https://github.com/alexfayers/llm-prompts/commit/74fe7118d254dc2f316fd32c6fca7d56a07abd34))

## [0.3.0](https://github.com/alexfayers/llm-prompts/compare/v0.2.0...v0.3.0) (2026-11-17)


### Features

* hide unused skills and tools in an attic, and test dropping rules ([#509](https://github.com/alexfayers/llm-prompts/issues/509)) ([4ae6be8](https://github.com/alexfayers/llm-prompts/commit/4ae6be8f1592d83073fb23ebc7f16b79ecc34ab3))
* **pi:** add a consult tool for a fresh-context, max-effort second opinion ([#516](https://github.com/alexfayers/llm-prompts/issues/516)) ([0257842](https://github.com/alexfayers/llm-prompts/commit/025784237a2bbb85d3566d9d0a744f3081aff06c))
* **pi:** add a reload_now tool ([#498](https://github.com/alexfayers/llm-prompts/issues/498)) ([fd59f72](https://github.com/alexfayers/llm-prompts/commit/fd59f7214870f12dca3ba2547bf5558be3b5d10a))
* **update:** keep local checkouts on the latest release ([#524](https://github.com/alexfayers/llm-prompts/issues/524)) ([ade466b](https://github.com/alexfayers/llm-prompts/commit/ade466bfaa598cea52cb85c2581bc7b3048eed85))


### Bug Fixes

* **benchmark:** judge pi with an inference profile and pin tool sources ([#515](https://github.com/alexfayers/llm-prompts/issues/515)) ([dc16665](https://github.com/alexfayers/llm-prompts/commit/dc16665739b92917393876ea9ac2bda63e41d720))
* **install:** compare the pinned pi with the pi on PATH ([#523](https://github.com/alexfayers/llm-prompts/issues/523)) ([fe22c3b](https://github.com/alexfayers/llm-prompts/commit/fe22c3b455204ceb1304d84f84af2d12de42fb66))
* **setup:** ignore tool.uv.sources for every installed tool ([#527](https://github.com/alexfayers/llm-prompts/issues/527)) ([9be70c5](https://github.com/alexfayers/llm-prompts/commit/9be70c508d9ff855ea49641986d0eda8eb65af9f))
* **setup:** name the file and parse error when config.toml is not valid TOML ([#522](https://github.com/alexfayers/llm-prompts/issues/522)) ([9975934](https://github.com/alexfayers/llm-prompts/commit/9975934f0a7c8b9e812e7710b4915feedf1313a1))
* **tests:** clear an inherited GIT_DIR before session fixtures run ([#518](https://github.com/alexfayers/llm-prompts/issues/518)) ([8cbaeba](https://github.com/alexfayers/llm-prompts/commit/8cbaeba2e2fce8c6ba5af3b8faf046239f728199))
* **tests:** ignore an inherited GIT_DIR ([#514](https://github.com/alexfayers/llm-prompts/issues/514)) ([84508c3](https://github.com/alexfayers/llm-prompts/commit/84508c390b502e9e47fb1c5252c0f1e45e328438))


### Miscellaneous Chores

* **deps:** update pi extensions ([#521](https://github.com/alexfayers/llm-prompts/issues/521)) ([23875d6](https://github.com/alexfayers/llm-prompts/commit/23875d61addf9f00d090226e905ec9f60ac47469))
* **deps:** update pi extensions ([#525](https://github.com/alexfayers/llm-prompts/issues/525)) ([985ab9e](https://github.com/alexfayers/llm-prompts/commit/985ab9e147a2715af6ba9276bb6629c4bd0b649d))
* **deps:** update pi extensions ([#526](https://github.com/alexfayers/llm-prompts/issues/526)) ([88ec716](https://github.com/alexfayers/llm-prompts/commit/88ec71650f6699a34a055268d7fe988ef25ffc2e))
* **deps:** update pi extensions ([#530](https://github.com/alexfayers/llm-prompts/issues/530)) ([4f00297](https://github.com/alexfayers/llm-prompts/commit/4f002978401a3945b25c58651903db9370240c75))
* sync shared files from llm-prompts-ci ([#529](https://github.com/alexfayers/llm-prompts/issues/529)) ([6614fa4](https://github.com/alexfayers/llm-prompts/commit/6614fa405e69142e363a7e10df0bf334ba776b95))

## [0.2.0](https://github.com/alexfayers/llm-prompts/compare/v0.1.0...v0.2.0) (2026-11-16)


### Features

* **prompts:** track gaps found in delivered work as issues ([#490](https://github.com/alexfayers/llm-prompts/issues/490)) ([6e85300](https://github.com/alexfayers/llm-prompts/commit/6e85300bec0c84dd356e9aa1eeed8685e6324ed3))


### Miscellaneous Chores

* **deps:** lock file maintenance ([#512](https://github.com/alexfayers/llm-prompts/issues/512)) ([d99d237](https://github.com/alexfayers/llm-prompts/commit/d99d237503f5d61000a8c750fe3a6642afbc773b))
* **deps:** update all non-major dependencies ([#489](https://github.com/alexfayers/llm-prompts/issues/489)) ([650178f](https://github.com/alexfayers/llm-prompts/commit/650178fd894897cc1eb68fc7de33c6b18257ee92))
* **deps:** update pi extensions ([#491](https://github.com/alexfayers/llm-prompts/issues/491)) ([923df94](https://github.com/alexfayers/llm-prompts/commit/923df9475f3ffb4bfe22462ba612d1bc78508a5e))
* **deps:** update pi extensions ([#494](https://github.com/alexfayers/llm-prompts/issues/494)) ([1bef9b7](https://github.com/alexfayers/llm-prompts/commit/1bef9b7a1c6ba46e907dc8216c550c9d470e2720))
* sync Copilot review rules from llm-prompts-ci ([#492](https://github.com/alexfayers/llm-prompts/issues/492)) ([2426e15](https://github.com/alexfayers/llm-prompts/commit/2426e15b77fd470c1106619198d67a0eb3037cd2))
* sync shared files from llm-prompts-ci ([#496](https://github.com/alexfayers/llm-prompts/issues/496)) ([55e1417](https://github.com/alexfayers/llm-prompts/commit/55e1417665d3ed9ce3f360bd497547da19126497))
* sync shared files from llm-prompts-ci ([#511](https://github.com/alexfayers/llm-prompts/issues/511)) ([03bf6fc](https://github.com/alexfayers/llm-prompts/commit/03bf6fc73e0327ed2b97b8c89c34bec9e8e38884))
