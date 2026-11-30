// Shows the tower-do widget above the editor by default and toggles it per session. Shows "No tasks" when the board has no widget to restore.
// Commands: /tower-widget
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

const WIDGET_KEY = "pi-tower-do-widget";
const EMPTY_BOARD_LINE = "No tasks";
const STATE_KEY = Symbol.for("llm-prompts.tower-widget");

type Ui = ExtensionContext["ui"];
type SetWidgetArgs = Parameters<Ui["setWidget"]>;
type WidgetState = { hidden: boolean; latest?: SetWidgetArgs; setWidget: Ui["setWidget"] };

const stateOf = (ui: Ui) => (ui as unknown as Record<symbol, WidgetState | undefined>)[STATE_KEY];

/** Starts recording the tower-do widget on `ui`. Safe to call repeatedly, and must run before tower-do registers its widget. */
export function trackTowerWidget(ui: Ui): WidgetState {
	const known = stateOf(ui);
	if (known) return known;
	const state: WidgetState = { hidden: false, setWidget: ui.setWidget.bind(ui) as Ui["setWidget"] };
	(ui as unknown as Record<symbol, WidgetState>)[STATE_KEY] = state;
	ui.setWidget = ((...args: SetWidgetArgs) => {
		if (args[0] !== WIDGET_KEY) return state.setWidget(...args);
		state.latest = args[1] === undefined ? undefined : args;
		if (!state.hidden) return state.setWidget(...args);
		state.setWidget(WIDGET_KEY, undefined);
	}) as Ui["setWidget"];
	return state;
}

export default function (pi: ExtensionAPI) {
	pi.on("session_start", (_event, ctx) => {
		if (ctx.hasUI) trackTowerWidget(ctx.ui);
	});

	pi.registerCommand("tower-widget", {
		description: "Show or hide the tower-do widget above the editor",
		handler: async (_args, ctx) => {
			if (!ctx.hasUI) return;
			const state = trackTowerWidget(ctx.ui);
			state.hidden = !state.hidden;
			if (state.hidden) state.setWidget(WIDGET_KEY, undefined);
			else if (state.latest) state.setWidget(...state.latest);
			else state.setWidget(WIDGET_KEY, [EMPTY_BOARD_LINE]);
			ctx.ui.notify(`tower-do widget ${state.hidden ? "hidden" : "shown"}`, "info");
		},
	});
}
