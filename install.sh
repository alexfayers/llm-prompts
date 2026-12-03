#!/usr/bin/env sh
set -e

REPO_BASE="${LLM_PROMPTS_REPO_BASE:-https://github.com/fayers-ai}"
REPO_BASE="${REPO_BASE%/}"
# Each tool as <package>:<repo>, in the order of src/llm_prompts/repos.json
TOOLS="llm-prompts:prompts cline-hooks:hooks mcp-memory:memory"
CLONES="$HOME/.llm-prompts"
CLONE="$CLONES/llm-prompts"
RECOVERED=

starts() {
    llm-prompts --version >/dev/null 2>&1
}

# Install uv if not available
if ! command -v uv >/dev/null 2>&1; then
    echo "Installing uv..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
fi

# Print a git URL as host/owner/repo, the parts that equal origins share
repo_path() {
    url="${1%/}"
    url="${url%.git}"
    case "$url" in
        *://*) url="${url#*://}" && url="${url#*@}" ;;
        *:*) url="${url#*@}" && url="${url%%:*}/${url#*:}" ;;
    esac
    echo "$url"
}

# Clone a tool at its newest vX.Y.Z tag, or reuse an existing clone as it is.
# A folder that is not a clone stops the install for llm-prompts, and skips another tool.
clone_tool() {
    dest="$CLONES/$1"
    url="$REPO_BASE/$2.git"
    if [ -d "$dest" ] && [ -n "$(ls -A "$dest")" ]; then
        origin=
        if [ "$(git -C "$dest" rev-parse --show-toplevel 2>/dev/null)" = "$(cd "$dest" && pwd -P)" ]; then
            origin=$(git -C "$dest" remote get-url origin 2>/dev/null) || origin=
        fi
        if [ -z "$origin" ] && [ "$1" = llm-prompts ]; then
            echo "$dest is not a clone of $url. Move it away, then run this script again." >&2
            exit 1
        elif [ -z "$origin" ]; then
            echo "Warning: $dest is not a clone of $url. Skipping $1. Move $dest away, or point the $1 source in the config at a clone." >&2
        elif [ "$(repo_path "$origin")" != "$(repo_path "$url")" ]; then
            echo "Warning: $dest has origin $origin, not $url. Reusing it as it is." >&2
        fi
        return
    fi
    echo "Cloning $1 to $dest..."
    GIT_TERMINAL_PROMPT=0 git clone --quiet "$url" "$dest" </dev/null
    tag=$(git -C "$dest" tag --list 'v*' --sort=-version:refname | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | head -n 1)
    if [ -n "$tag" ]; then
        git -C "$dest" reset --hard --quiet "$tag"
    fi
}

if command -v llm-prompts >/dev/null 2>&1 && ! starts \
    && command -v llm-prompts-recover >/dev/null 2>&1; then
    echo "llm-prompts cannot start, restoring the copy saved before the last update..."
    llm-prompts-recover </dev/null && starts && RECOVERED=1
fi

if [ -n "$RECOVERED" ]; then
    echo "Restored llm-prompts."
else
    if ! command -v git >/dev/null 2>&1; then
        echo "git is required. Install it, then run this script again." >&2
        exit 1
    fi
    for tool in $TOOLS; do
        clone_tool "${tool%%:*}" "${tool#*:}"
    done
    echo "Installing llm-prompts from $CLONE..."
    uv tool install "$CLONE" --reinstall --force </dev/null
fi

if ! command -v llm-prompts >/dev/null 2>&1; then
    echo ""
    echo "llm-prompts is installed in $(uv tool dir --bin), which is not on your PATH."
    echo "Add it to your PATH, then run this script again."
    exit 0
elif llm-prompts setup --init >/dev/null 2>&1 </dev/null; then
    echo "Created a default config."
elif [ -z "$RECOVERED" ]; then
    echo "Reinstalling the configured tools..."
    llm-prompts setup </dev/null
fi

echo ""
echo "Done! Run \`llm-prompts settings\` to customise the config, then run:"
echo "  llm-prompts install {agent}    # kiro, claude-code, codex, antigravity, opencode, pi, or all"
