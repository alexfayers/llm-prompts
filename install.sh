#!/usr/bin/env sh
set -e

REPO="git+https://github.com/fayers-ai/prompts.git"
CLONE="$HOME/.llm-prompts/llm-prompts"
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

if command -v llm-prompts >/dev/null 2>&1 && ! starts \
    && command -v llm-prompts-recover >/dev/null 2>&1; then
    echo "llm-prompts cannot start, restoring the copy saved before the last update..."
    llm-prompts-recover </dev/null && starts && RECOVERED=1
fi

if [ -n "$RECOVERED" ]; then
    echo "Restored llm-prompts."
elif [ -f "$CLONE/pyproject.toml" ]; then
    echo "Installing llm-prompts from $CLONE..."
    uv tool install "$CLONE" --reinstall --force </dev/null
else
    echo "Installing llm-prompts..."
    uv tool install "$REPO" --reinstall --force </dev/null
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
