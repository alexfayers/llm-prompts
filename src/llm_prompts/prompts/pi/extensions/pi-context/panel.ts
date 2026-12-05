// Draws a widget of a header over labelled rows, for the asks and work widgets.
import type { Theme } from "@earendil-works/pi-coding-agent";
import { truncateToWidth, visibleWidth } from "@earendil-works/pi-tui";

/** One panel row: a short label, such as an id or status, and its one-line text, or a list of items that wrap only between items. */
export type PanelRow = { label: string; text: string | string[] };

/** Pi caps a string-array widget at this many lines. */
const MAX_PANEL_LINES = 10;

/** Below this many columns for the text, rows drop the shared label column, and a list row puts its label on its own line. */
const MIN_TEXT_WIDTH = 12;

export const DOT = " \u00b7 ";

/**
 * A widget with a dim header line, the title and its meta joined by a dot, over rows whose labels share one column.
 * A string row stays on one line, cut with an ellipsis. Every line is cut to the render width.
 * `paint` builds the header and rows from the theme, so a theme change repaints them.
 */
export const panel =
	(paint: (theme: Theme) => { title: string; meta: string; rows: PanelRow[] }) =>
	(_tui: unknown, theme: Theme) => ({
		render(width: number): string[] {
			const { title, meta, rows } = paint(theme);
			const column = Math.max(0, ...rows.map((row) => visibleWidth(row.label)));
			const aligned = width - column - 3 >= MIN_TEXT_WIDTH;
			const indent = " ".repeat(aligned ? column + 3 : 3);
			const textWidth = Math.max(1, width - indent.length);
			const lines = [
				theme.fg("dim", title + DOT + meta),
				...rows.flatMap(({ label, text }) => {
					const head = ` ${label}${aligned ? " ".repeat(column - visibleWidth(label)) : ""}  `;
					if (typeof text === "string") return [head + text.replace(/\s+/g, " ").trim()];
					const items = packItems(text, textWidth, theme.fg("dim", DOT));
					return aligned ? items.map((line, index) => (index ? indent : head) + line) : [` ${label}`, ...items.map((line) => indent + line)];
				}),
			];
			const shown = lines.length <= MAX_PANEL_LINES ? lines : [...lines.slice(0, MAX_PANEL_LINES - 1), theme.fg("dim", `... (${lines.length - MAX_PANEL_LINES + 1} more)`)];
			return shown.map((line) => truncateToWidth(line, width));
		},
		invalidate() {},
	});

/** Lays items out on lines of `width`, joined by `separator`, breaking a line only between items and cutting an item longer than a line. */
function packItems(items: string[], width: number, separator: string): string[] {
	const lines: string[] = [];
	for (const item of items) {
		const last = lines.at(-1);
		if (last !== undefined && visibleWidth(last) + visibleWidth(separator) + visibleWidth(item) <= width) lines[lines.length - 1] = last + separator + item;
		else lines.push(truncateToWidth(item, width));
	}
	return lines;
}
