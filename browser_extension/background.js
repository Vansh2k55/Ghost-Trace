// Reports the active tab to the GhostTrace app on this computer, and nowhere else.
// Private tabs are reported without their address so that the app can skip them.

const DEFAULT_PORT = 47615;

async function report(tab) {
  if (!tab || !tab.active || !tab.title) return;
  const { token, port = DEFAULT_PORT } = await chrome.storage.local.get(["token", "port"]);
  if (!token) return;
  const body = { title: tab.title, private: tab.incognito };
  if (!tab.incognito) body.url = tab.url || "";
  try {
    const response = await fetch(`http://127.0.0.1:${port}/tab`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
    });
    await chrome.storage.local.set({
      lastResult: response.ok ? "Connected" : `GhostTrace refused the report (${response.status})`,
    });
  } catch (error) {
    // Normal when GhostTrace is closed or the link is switched off.
    await chrome.storage.local.set({ lastResult: "GhostTrace is not reachable" });
  }
}

async function reportActiveTab() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  await report(tab);
}

chrome.tabs.onActivated.addListener(({ tabId }) => chrome.tabs.get(tabId).then(report));
chrome.tabs.onUpdated.addListener((tabId, change, tab) => {
  if (change.title || change.url || change.status === "complete") report(tab);
});
chrome.windows.onFocusChanged.addListener((windowId) => {
  if (windowId !== chrome.windows.WINDOW_ID_NONE) reportActiveTab();
});
chrome.action.onClicked.addListener(() => chrome.runtime.openOptionsPage());
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (message === "test") {
    reportActiveTab().then(() => reply());
    return true; // the reply is sent asynchronously
  }
  return false;
});
