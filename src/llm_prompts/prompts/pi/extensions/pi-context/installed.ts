import fs from "node:fs";
import path from "node:path";
import { getAgentDir } from "@earendil-works/pi-coding-agent";

/** One value of the installed `pi-context/forks.json`, or undefined when the file or key is missing. */
export function installedValue(key: string, agentDir = getAgentDir()): unknown {
	try {
		return JSON.parse(fs.readFileSync(path.join(agentDir, "pi-context", "forks.json"), "utf8"))[key];
	} catch {
		return undefined;
	}
}

/** Whether maintenance mode is on: `maintenance` of the installed `forks.json` is true. */
export const maintenanceOn = (agentDir = getAgentDir()) => installedValue("maintenance", agentDir) === true;
