'use strict';
(async function boot() {
  applyTheme(store.get('theme', 'dark')); S.sound = store.get('sound', false); $('#snd').textContent = S.sound ? '🔊' : '🔇';
  try { S.cfg = await api('/v1/config', { quiet: true }); } catch (e) { }
  try { S.mode = await api('/v1/mode', { quiet: true }); } catch (e) { }
  connectWS(); renderBell(); await route(); refreshSys(); setInterval(refreshSys, 8000);
  if (!store.get('toured', false)) { store.set('toured', true); setTimeout(() => toast('New here? Press 🎬 for a 60-second guided tour, or Ctrl+K to jump anywhere.', 'ok'), 1800); }
})();
