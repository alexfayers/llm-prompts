// Keeps pi's cache warming decision mid-run. When idle, keeps the prompt cache warm while a fork run is live, for up to 2 hours after the last request.
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { forkRegistry } from "./pi-context/registry.ts";

const MAX_IDLE_MS = 2 * 60 * 60 * 1000;
const liveForkCount = (): number => forkRegistry()?.live().length ?? 0;

export default function (pi: ExtensionAPI) {
	let lastRequestAt = Date.now();
	const markRequest = () => {
		lastRequestAt = Date.now();
	};
	pi.on("session_start", markRequest);
	pi.on("turn_end", markRequest);

	pi.on("cache_warming_decision", (_event, ctx) => {
		if (!ctx.isIdle()) return undefined;
		return { action: liveForkCount() && Date.now() - lastRequestAt < MAX_IDLE_MS ? "warm" : "stop" };
	});
}
