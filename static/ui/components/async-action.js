/* Shared async button lifecycle for GUI v6 actions. */

export function operationStateForError(error) {
  return error && (error.cancelled || error.code === "cancelled" || error.name === "AbortError")
    ? "cancelled"
    : "failed";
}

export async function runAsyncAction(button, operation, options = {}) {
  const node = button;
  const originalChildren = node
    ? Array.from(node.childNodes).map((child) => child.cloneNode(true))
    : [];
  const busyText = options.busyText || "";
  const onState = typeof options.onState === "function" ? options.onState : null;
  const publish = (state) => {
    if (node) node.dataset.operationState = state;
    if (onState) onState(state);
  };
  publish("queued");

  if (node) {
    node.disabled = true;
    node.classList.add("is-busy");
    node.setAttribute("aria-busy", "true");
    if (busyText) node.textContent = busyText;
  }
  publish("running");

  try {
    const result = await operation();
    publish("completed");
    return result;
  } catch (error) {
    publish(operationStateForError(error));
    throw error;
  } finally {
    if (node) {
      node.disabled = false;
      node.classList.remove("is-busy");
      node.removeAttribute("aria-busy");
      if (busyText) node.replaceChildren(...originalChildren.map((child) => child.cloneNode(true)));
    }
  }
}
