// Draws a widget of a header over labelled rows, with each row's text wrapped under itself, for the asks and work widgets.
import type { Theme } from "@earendil-works/pi-coding-agent";
import { truncateToWidth, visibleWidth, wrapTextWithAnsi } from "@earendil-works/pi-tui";

/** One panel row: a short label, such as an id or status, and its text. */
export type PanelRow = { label: string; text: string };

/** Pi caps a string-array widget at this many lines. */
const MAX_PANEL_LINES = 10;

export const DOT = " \u00b7 ";

/**
 * A widget with a header line over rows whose labels share one column, each row's text wrapped under itself at the render width.
 * `paint` builds the header and rows from the theme, so a theme change repaints them.
 */
export const panel =
	(paint: (theme: Theme) => { header: string; rows: PanelRow[] }) =>
	(_tui: unknown, theme: Theme) => ({
		render(width: number): string[] {
			const { header, rows } = paint(theme);
			const column = Math.max(0, ...rows.map((row) => visibleWidth(row.label)));
			const indent = " ".repeat(column + 3);
			const textWidth = Math.max(1, width - indent.length);
			const lines = [
				truncateToWidth(header, width),
				...rows.flatMap(({ label, text }) =>
					wrapTextWithAnsi(text, textWidth).map((line, index) => (index ? indent : ` ${label}${" ".repeat(column - visibleWidth(label))}  `) + line),
				),
			];
			if (lines.length <= MAX_PANEL_LINES) return lines;
			return [...lines.slice(0, MAX_PANEL_LINES - 1), theme.fg("muted", `... (${lines.length - MAX_PANEL_LINES + 1} more)`)];
		},
		invalidate() {},
	});
