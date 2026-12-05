ts_test_heap_mb := "4096"
export LLM_PROMPTS_DEV_RUN := "1"
ts_test_timeout_seconds := "900"
low := `command -v nice > /dev/null && echo "nice -n 10"`
# Half the host's cores, at least 4.
test_cores := `n="$(getconf _NPROCESSORS_ONLN)"; echo $(( n / 2 > 4 ? n / 2 : 4 ))`

@_default: lint _checks

[parallel]
ci: lint-check _checks

[parallel]
_checks: type-check type-check-ts test (test-ts '2') test-scripts check validate-mods dead-code duplicates ascii-code file-length ts-lint

@_uv:
    uv -V 2> /dev/null || { echo 'Please install uv: https://docs.astral.sh/uv/getting-started/installation/'; exit 1;}

lint: _uv
    uv run ruff check --fix --show-fixes src/ tests/
    uv run ruff format src/ tests/

lint-check: _uv
    uv run ruff check src/ tests/

# Report unused imports and arguments and unreachable code. Vulture rates other dead code below min_confidence.
dead-code: _uv
    uv run vulture

duplicates: _uv
    {{low}} uv run pylint --disable=all --enable=duplicate-code src/

# Fail on a source file changed since the merge base with origin/main that is over quality.max_file_lines and longer than at that base.
file-length: _uv
    #!/usr/bin/env bash
    git fetch -q origin main:refs/remotes/origin/main 2> /dev/null || {
        git rev-parse -q --verify origin/main > /dev/null || { echo 'file-length: cannot fetch origin/main and none exists locally, skipping.' >&2; exit 0; }
        echo 'file-length: cannot fetch origin/main, using the local copy.' >&2
    }
    base="$(git merge-base origin/main HEAD)" || { git fetch -q --unshallow origin 2> /dev/null && base="$(git merge-base origin/main HEAD)"; } || { echo 'file-length: cannot find the merge base with origin/main, skipping.' >&2; exit 0; }
    { git diff --name-only --diff-filter=d "$base"; git ls-files --others --exclude-standard; } | BASE="$base" uv run python -c 'import os, sys; from pathlib import Path; from llm_prompts.guards.quality_limits import SOURCE_SUFFIXES, long_files; found = long_files(Path.cwd(), [name for name in sys.stdin.read().split() if name.endswith(SOURCE_SUFFIXES)], os.environ["BASE"]); sys.exit("\n".join(found) or None)'

# Lint the pi extensions.
ts-lint: _pnpm
    {{low}} pnpm exec biome lint --error-on-warnings

# Fail on any non-ascii character in code. Write one as an escape such as \u00b7.
ascii-code:
    git grep -nP '[^\x00-\x7f]' -- '*.py' '*.ts' '*.js' '*.mjs'; test $? -eq 1

type-check: _uv
    {{low}} uv run mypy src/ tests/

@_pnpm:
    [ ! -L node_modules ] || { echo 'node_modules is a symlink, so pnpm would write into the checkout it points at. Remove it and run pnpm install in this checkout.' >&2; exit 1; }
    pnpm install --frozen-lockfile

type-check-ts: _pnpm
    {{low}} pnpm type-check

test: _uv
    TEST_CORES={{test_cores}} {{low}} uv run pytest -q --nf -n auto --dist worksteal --cov=. --cov-report=xml

test-ts min_runs='1': _pnpm _uv
    MIN_ACTIVE_RUNS={{min_runs}} NODE_OPTIONS=--max-old-space-size={{ts_test_heap_mb}} TEST_CORES={{test_cores}} {{low}} uv run python tests/worker_share.py node tests/ts/temp-root.mjs node tests/ts/run-with-timeout.mjs {{ts_test_timeout_seconds}} node --test --test-concurrency={share} --experimental-test-module-mocks --import ./tests/ts/clean-env.ts tests/ts/*.test.ts tests/ts/*/*.test.ts

test-scripts:
    {{low}} node tests/ts/temp-root.mjs node --test .github/scripts/*.test.js

check: _uv
    {{low}} uv run llm-prompts check

# Validate the Claude Code mod plugins with claude, each with the shared core copied in as the installer does. It skips where claude is not on PATH.
validate-mods:
    #!/usr/bin/env bash
    command -v claude > /dev/null || { echo 'validate-mods: claude is not on PATH, skipping.'; exit 0; }
    scratch="$(mktemp -d)"
    trap 'rm -r "$scratch"' EXIT
    for plugin in src/llm_prompts/prompts/claude-code/mods/*/; do
        cp -r "$plugin" "$scratch/"
        cp -r src/llm_prompts/prompts/pi/extensions/core "$scratch/$(basename "$plugin")/core"
        claude plugin validate --strict "$scratch/$(basename "$plugin")" || exit 1
    done

# Seed state for the upgrade smoke test. Setup of the latest release already seeds all of it.
upgrade-seed:
    @echo 'upgrade-seed: the latest release setup holds all the state upgrade-smoke checks.'

# Check an upgraded install: the tool env's startup imports, an update under the hook resource caps, and Claude Code files that match this checkout.
upgrade-smoke: _uv
    #!/usr/bin/env bash
    fail() { echo "upgrade-smoke: $*" >&2; exit 1; }
    tool_python="$(uv tool dir)/llm-prompts/bin/python"
    [ -x "$tool_python" ] || fail "no llm-prompts tool env at $tool_python."
    startup_check="$(uv run python -c 'from llm_prompts.setup import _STARTUP_CHECK; print(_STARTUP_CHECK)')" \
        || fail "this checkout cannot report its startup check."
    "$tool_python" -c "$startup_check" || fail "the installed tool env cannot run '$startup_check'."
    # Runs a command under the data, CPU and git pack caps the installed cline-hooks gives its hooks and their children.
    hook_capped() {
        "$tool_python" -c '
    import os, resource, sys
    from cline_hooks._main import _limit_resources
    _limit_resources()
    data = resource.getrlimit(resource.RLIMIT_DATA)[0]
    cap = "no data limit" if data == resource.RLIM_INFINITY else f"a {data >> 20} MB data limit"
    print(f"upgrade-smoke: running {sys.argv[1:]} under {cap}.", file=sys.stderr)
    os.execvp(sys.argv[1], sys.argv[1:])
    ' "$@"
    }
    hook_capped gh --version > /dev/null || fail "gh failed under the cline-hooks resource caps (CLINE_HOOKS_MAX_MEMORY_MB)."
    hook_capped llm-prompts update < /dev/null \
        || fail "llm-prompts update failed under the cline-hooks resource caps (CLINE_HOOKS_MAX_MEMORY_MB)."
    rendered="$(cd "$(mktemp -d)" && pwd -P)"
    trap 'rm -r "$rendered"' EXIT
    # The render reads the MCP servers, and so the memory tool names agents list, from .claude.json.
    if [ -f "$HOME/.claude.json" ]; then cp "$HOME/.claude.json" "$rendered/"; fi
    # Renders with this checkout's code and the overlay packages the upgrade installed.
    PYTHONPATH='{{justfile_directory()}}/src' "$tool_python" -c 'from llm_prompts.cli import main; raise SystemExit(main())' \
        install claude-code --no-update --root "$rendered" > /dev/null \
        || fail "this checkout cannot render the claude-code files."
    # Skills embed their own install path.
    find "$rendered/.claude" -type f -exec env FROM="$rendered" perl -pi -e 's/\Q$ENV{FROM}\E/$ENV{HOME}/g' {} +
    for dir in rules agents; do
        diff -r "$rendered/.claude/$dir" "$HOME/.claude/$dir" \
            || fail "~/.claude/$dir does not match what this checkout builds."
    done
    for skill in "$rendered"/.claude/skills/*; do
        diff -r "$skill" "$HOME/.claude/skills/${skill##*/}" \
            || fail "~/.claude/skills/${skill##*/} does not match what this checkout builds."
    done
    echo 'upgrade-smoke: the upgraded install matches this checkout.'
