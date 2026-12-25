// Mixer Mute Service UI (main.js): Start: first loads and the polls.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

loadCompanionButtons();
// Desktop keys name their PC once the list is in.
loadTargetPcs().then(() => { DESKTOP_PROFILES_SIGNATURE = ""; });
initSections();
initSectionOrder();
initStage();
initCompanionEditing();
applyBuildMigrations();
loadProgramItems();
loadProgramObsScenes();
poll(refreshProgramState, 5000);
startProgramQuickStatus();   // js/program-live.js: another device moved the run
startMediaDock();
loadSongs().then(() => poll(refreshSongLive, 1500));
loadFileBrowseAvailable();
setInterval(updateProgramCue, 1000);
showBuildId();
normalizeCollapsedGroups();
migrateFaderPresets();
poll(() => refresh({ light: true }), 1000);
poll(pullGroupsFromBackend, 5000);
poll(refreshObsStatus, 1500);
poll(refreshUpdateButton, 30000);
poll(() => (sectionShown("channels") ? loadChannelColors() : null), 5000);
initBible();
initChannelViews();
poll(() => (sectionShown("channels") ? loadChannelViews() : null), 10000);
loadLights().then(() => poll(refreshLights, LIGHT_POLL_MS));
