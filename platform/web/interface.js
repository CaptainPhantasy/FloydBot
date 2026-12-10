/* Two presentations of the same DOM: changing view never rebuilds forms or chats. */
function setInterface(mode) {
  const value = mode === 'text' ? 'text' : 'visual';
  document.documentElement.dataset.interface = value;
  try { localStorage.setItem('floydbot-interface', value); } catch { /* The choice still works for this tab. */ }
  document.querySelectorAll('button[data-interface]').forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.interface === value));
  });
  if (state) applyAppearance();
}
document.querySelectorAll('button[data-interface]').forEach(button => {
  button.onclick = () => setInterface(button.dataset.interface);
});
setInterface(document.documentElement.dataset.interface);

const featureGuide = [
  ['models', 'Models & costs', 'Add providers and models. Set caching, prices, and your spending cap.'],
  ['bots', 'My bots', 'Create bots. Set their model, personality, memory, skills, team, and recurring work.'],
  ['prompts', 'Prompt files', 'Edit each bot’s Markdown instructions, soul, memory, startup, and check-in files. Shared files apply to all bots.'],
  ['chat', 'Conversations', 'Give a bot a task. Attach text files, use tools, or run your chosen coding app.'],
  ['files', 'Files & drives', 'Browse, edit, create, upload, and download files on your Mac and drives.'],
  ['apps', 'Connected apps', 'Browse plugins, connect apps or local tools, and choose which bots use them.'],
  ['logins', 'Browser logins', 'Choose the website logins your bots can use in their separate Safari session.'],
  ['schedules', 'Scheduled tasks', 'Run a task once or repeatedly. Your Mac must be awake and FloydBot running.'],
  ['activity', 'Activity', 'See progress, results, errors, and usage. Open any run’s conversation.'],
  ['settings', 'Settings', 'Choose your coding app and working folder. Check Safari or change appearance.']
];
$('#feature-guide').innerHTML = featureGuide.map(([target, label, hint]) =>
  `<button data-guide-view="${target}"><strong>${label} <span>↗</span></strong><small>${hint}</small></button>`
).join('');
$('#quick-help-button').onclick = () => $('#quick-help').showModal();
$('#close-help').onclick = () => $('#quick-help').close();
document.querySelectorAll('[data-guide-view]').forEach(button => button.onclick = () => {
  $('#quick-help').close();
  view(button.dataset.guideView);
});
