// Keeps pi's mouse tracking to button motion under Herdr, as pi does under tmux, zellij and screen, so a pointer move sends pi no input.
// Env: HERDR_ENV (1 when running inside Herdr)
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const WIDGET_KEY = "herdr-mouse";
const ALL_MOTION_ON = "\x1b[?1003h";
const BUTTON_MOTION_ON = "\x1b[?1003l\x1b[?1002h";
const WRAPPED = Symbol.for("llm-prompts.herdr-mouse");

type Terminal = { write(data: string): void; [WRAPPED]?: true };

function buttonMotionOnly(terminal: Terminal, fullscreen: boolean) {
	if (terminal[WRAPPED]) return;
	terminal[WRAPPED] = true;
	const write = terminal.write.bind(terminal);
	terminal.write = (data) => write(data.replaceAll(ALL_MOTION_ON, ""));
	if (fullscreen) write(BUTTON_MOTION_ON);
}

export default function (pi: ExtensionAPI) {
	if (process.env.HERDR_ENV !== "1") return;
	pi.on("session_start", (_event, ctx) => {
		if (ctx.mode !== "tui") return;
		ctx.ui.setWidget(WIDGET_KEY, (tui) => {
			buttonMotionOnly(tui.terminal as Terminal, tui.mode === "fullscreen");
			return { render: () => [], invalidate: () => {} };
		});
		ctx.ui.setWidget(WIDGET_KEY, undefined);
	});
}
