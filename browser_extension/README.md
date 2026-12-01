# GhostTrace Link (optional browser extension)

Lets GhostTrace keep the address of a web page with each memory, so you can reopen it with
**Open link**. It also tells GhostTrace which tabs are private, so they are skipped.

Written for Chromium browsers: Chrome, Edge and Brave. Firefox is not supported.

## Install
1. In GhostTrace, open **Settings → Browser extension**, tick the box and press **Save**.
2. Press **Copy pairing code**.
3. In your browser, open `chrome://extensions` (or `edge://extensions`, `brave://extensions`).
4. Turn on **Developer mode**, choose **Load unpacked** and select this folder.
5. Open the extension's options (click its toolbar icon), paste the code and press
   **Save and test**. It should say **Connected**.

To have private tabs skipped, open the extension's details and enable **Allow in Incognito**
(or **Allow in InPrivate**).

## What is sent
The title and address of the active tab, to `127.0.0.1` on your own computer. For private tabs
only the title is sent. Page contents, history and form data are never read.

GhostTrace removes user names, fragments and query parameters that look like credentials before
storing an address. This is best-effort: an address that itself identifies something private is
stored as it is.

## Limits
- A link is attached only when the window title matches the reported tab title.
- Private tabs are skipped only if the extension is allowed in private windows and its report
  arrives before the capture. Pause recording before viewing anything sensitive.
- Anyone who has the pairing code and runs a program on your computer could send false reports.
  They cannot read anything from GhostTrace this way.
