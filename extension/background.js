/**
 * Watermark AI — MV3 service worker.
 * The toolbar action opens the extension's own app page in a new tab.
 * No content scripts, no web requests from the service worker, no analytics.
 */
chrome.action.onClicked.addListener(() => {
  chrome.tabs.create({ url: chrome.runtime.getURL('app.html') });
});
