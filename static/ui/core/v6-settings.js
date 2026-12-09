/* GUI v6 settings domain adapter. */
export * from "../views/settings-entry.js";
export { applySettingsData, browseLocalFolderPath, browsePlayerPath, detectPlayersInSettings, ensureSettings, keyFieldStatus, keyStoredIsOdd, refreshSettings, renderSettings, restoreBackupFile, runSettingsDbAction, secretRow, settingsBadge, settingsDbPanel, settingsEnvPanel, settingsKeysPanel, settingsKv, settingsPanel, settingsPlayerSection, settingsRow, settingsScanPanel, settingsSubtitlePanel, tmdbKeyRow } from "../views/settings.js";
export const V6_SETTINGS_DOMAIN = Object.freeze({ name: "settings", status: "adapter", source: "views/settings-entry.js" });
