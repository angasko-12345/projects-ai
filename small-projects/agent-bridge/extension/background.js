"use strict";

if (chrome.sidePanel && chrome.sidePanel.setPanelBehavior) {
  Promise.resolve(chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true })).catch(function () {});
}
