// Saves a run whole once and then only its changed fields, and merges those records back into the runs on restore.
import { isOwnRun, type Run } from "./registry.ts";

export class RunSaves {
	private saved = new Map<string, Record<string, string>>();

	/** Appends the run whole the first time and only its changed fields after, a cleared field as null, and nothing where none changed. */
	save(run: Run, append: (data: Partial<Run>) => void) {
		const current = Object.fromEntries(Object.entries(run).map(([key, value]) => [key, JSON.stringify(value)]));
		const previous = this.saved.get(run.id);
		const changed = [...new Set([...Object.keys(current), ...Object.keys(previous ?? {})])].filter((key) => current[key] !== previous?.[key]);
		if (previous && !changed.length) return;
		append(previous ? { id: run.id, ...Object.fromEntries(changed.map((key) => [key, run[key as keyof Run] ?? null])) } : { ...run });
		this.saved.set(run.id, current);
	}

	clear() {
		this.saved.clear();
	}
}

/** The latest state of each own run, where a record holding only changed fields merges into the one before it. */
export function savedRuns(entries: { type: string; customType?: string; data?: unknown }[], type: string, saves: RunSaves): Map<string, Run> {
	saves.clear();
	const latest = new Map<string, Run>();
	for (const entry of entries) {
		if (entry.type !== "custom" || entry.customType !== type) continue;
		const data = entry.data as Run;
		const merged = { ...latest.get(data.id), ...Object.fromEntries(Object.entries(data).map(([key, value]) => [key, value ?? undefined])) } as Run;
		if (isOwnRun(merged)) latest.set(data.id, merged);
	}
	return latest;
}
