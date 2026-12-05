// Runs delegated pi sessions as cache-sharing forks and workers, shows their results collapsed in the chat, restricts a delegate to its role and the top-level session to orchestration under --orchestrate, gives a cold worker AGENTS.reader.md (a team AGENTS.delegate.md) in place of AGENTS.md, resumes its lost forks by itself after a reload, restart or crash of the same session, and records and replays ghosts.
// Commands: /ghost save <name> [param=value ...], /ghost list, ctrl+shift+b (collapse or expand the background fork list), /forks or ctrl+shift+o (pick a background fork, view its transcript and steer it)
// Config: llmPrompts.orchestrate.mcp in pi settings (array of MCP tool names or globs the top-level session may call under --orchestrate, besides mcp__memory__*)
// Config: llmPrompts.inlineGuard in pi settings ({limit, commands, mcp}: the top-level session's work calls allowed since the last fork, ask_user or checkpoint rewind, default 3, the shell command prefixes and MCP tool globs it does not count, default git push, gh pr, llm-prompts contribute and mcp__memory__*)
// Env: PI_CONTEXT_CHILD (path of the handshake JSON `{role, worktree?, bridge?}`; set only in a delegated session), PI_CONTEXT_ROLE (`team` in a coordinator, the only delegate that forks)
import { getAgentDir, type ExtensionAPI, type ExtensionContext } from "@earendil-works/pi-coding-agent";
import { registerAfkState } from "./afk-state.ts";
import { afkOn, Background, registerBackgroundHooks, renderResults, RESULTS_TYPE } from "./background.ts";
import { readBridgeConfig, registerChildBridge, trackPrefix, useCacheKey, useLeadPrefix, useServersSection, useStubPrefix } from "./bridge.ts";
import { maxLive, registerFork, sweepFinished } from "./fork.ts";
import { registerGhostCommand } from "./ghost/command.ts";
import { Recorder, registerRecorder } from "./ghost/recorder.ts";
import { registerGhostRun } from "./ghost/run.ts";
import { LiveView, registerLiveView } from "./live-view.ts";
import { registerReply } from "./reply.ts";
import { registerForkPicker } from "./transcript-view.ts";
import { pruneKept } from "./usage-sessions.ts";
import { childGuard, isTeam, readHandshake, registerDelegateRules, registerInlineGuard, registerOrchestrator } from "./roles.ts";
import { workFull, workNote } from "../work.ts";
import { branchOf } from "./branch.ts";

export default function (pi: ExtensionAPI) {
	const background = new Background(pi);
	background.view = new LiveView(undefined, (run) => background.received(run));
	const handshake = process.env.PI_CONTEXT_CHILD;
	pi.registerMessageRenderer(RESULTS_TYPE, renderResults);
	pi.registerFlag("orchestrate", { description: "Limit this session to delegating and coordinating work", type: "boolean", default: false });
	if (handshake) {
		pi.on("tool_call", childGuard(handshake));
		const { role, inherited, cacheKey, section } = readHandshake(handshake) ?? {};
		registerReply(pi, Boolean(role));
		if (!inherited) {
			registerDelegateRules(pi, role?.name ?? "writer");
			useStubPrefix(pi, handshake);
		} else useLeadPrefix(pi, handshake);
		if (cacheKey) useCacheKey(pi, cacheKey);
		if (isTeam()) registerBackgroundHooks(pi, background);
		const bridge = readBridgeConfig(handshake);
		if (bridge) registerChildBridge(pi, bridge);
		if (section !== undefined) useServersSection(pi, section);
	} else {
		registerReply(pi, false);
		const recorder = new Recorder();
		registerRecorder(pi, recorder);
		registerGhostCommand(pi, recorder);
		trackPrefix(pi);
		registerBackgroundHooks(pi, background);
		let session: ExtensionContext | undefined;
		const afk = registerAfkState(pi, getAgentDir(), (ctx) => afkOn(branchOf(ctx.sessionManager)));
		background.capacity = { limit: () => maxLive(), workNote: () => (session ? workNote(session) : ""), afk: () => afk(), workFull: () => (session ? workFull(session) : false) };
		registerOrchestrator(pi);
		registerInlineGuard(pi);
		pi.on("session_start", (_event, ctx) => {
			session = ctx;
			sweepFinished();
			pruneKept(getAgentDir());
		});
	}
	registerGhostRun(pi);
	const forks = registerFork(pi, undefined, background);
	if (!handshake) registerForkPicker(pi, forks.steer, undefined, background.view);
	registerLiveView(pi, background.view);
}
