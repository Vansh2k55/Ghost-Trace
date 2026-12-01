const token = document.getElementById("token");
const port = document.getElementById("port");
const status = document.getElementById("status");

chrome.storage.local.get(["token", "port", "lastResult"]).then((saved) => {
  token.value = saved.token || "";
  port.value = saved.port || 47615;
  status.textContent = saved.lastResult || "";
});

document.getElementById("save").addEventListener("click", async () => {
  await chrome.storage.local.set({ token: token.value.trim(), port: Number(port.value) || 47615 });
  status.textContent = "Testing…";
  await chrome.runtime.sendMessage("test");
  const { lastResult } = await chrome.storage.local.get("lastResult");
  status.textContent = lastResult || "Saved";
});
