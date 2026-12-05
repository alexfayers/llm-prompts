// Lets a click toggle a collapsed custom message to its full text.
import { CustomMessageComponent } from "@earendil-works/pi-coding-agent";
import { MouseRegion, type Component } from "@earendil-works/pi-tui";

/** Custom messages a click opened while ctrl+o keeps them collapsed. pi keeps the message object across rebuilds, so it keys the state. */
const clickOpened = new WeakSet<object>();

/**
 * Wraps a collapsed custom message view so a left click toggles it to pi's own full-text render, as pi and pi-compact-tools do for tool rows.
 * shortcut: a click-opened message skips pi's Markdown transformers, because a message renderer cannot reach them. Upgrade when pi passes them in.
 */
export function clickToOpen(message: object, collapsed: Component, outputPad: number): Component {
	// pi's own default render, built on first click. Its leading spacer is dropped because pi already draws one above this renderer's component.
	let full: CustomMessageComponent | undefined;
	const renderFull = (width: number) => (full ??= new CustomMessageComponent(message as never, undefined, undefined, outputPad)).render(width).slice(1);
	const shown = { render: (width: number) => (clickOpened.has(message) ? renderFull(width) : collapsed.render(width)), invalidate: () => (collapsed.invalidate(), full?.invalidate()) };
	return new MouseRegion(shown, (event) => {
		if (event.type !== "click" || event.button !== "left") return undefined;
		if (!clickOpened.delete(message)) clickOpened.add(message);
		return { handled: true };
	});
}

export const forgetClick = (message: object): boolean => clickOpened.delete(message);
