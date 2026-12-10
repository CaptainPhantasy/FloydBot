/* Sharing model connections between the people who use this instance.
   The owner of a connection can share it with chosen users, or share all of theirs including ones added later.
   People it is shared with can use it but never change it, and never see its key. */
let sharingState = null;
async function loadSharing() { sharingState = await api('instance/sharing'); return sharingState; }
const sharingUsers = () => sharingState?.users || [];
const sharedNames = p => (p.shared_with || []).map(id => sharingUsers().find(u => u.id === id)?.name).filter(Boolean);
function shareControls(p) {
  if (!sharingState) return {line: '', badge: '', button: ''};
  if (p.mine === false) return {line: '', badge: `<span class="badge share-badge">Shared by ${esc(p.owner_name)}</span>`, button: ''};
  if (!sharingUsers().length) return {line: '', badge: '', button: ''};
  const names = sharedNames(p);
  const line = sharingState.share_all ? 'Shared with everyone here, because you share all your connections.' : names.length ? 'Shared with ' + names.join(', ') + '.' : 'Private to you.';
  return {line: `<p class="share-line subtle">${esc(line)}</p>`, badge: '', button: `<button data-share-provider="${esc(p.id)}" aria-label="Share ${esc(p.name)}">Share</button>`};
}
function sharingPanelHTML() {
  if (!sharingState) return '';
  if (!sharingUsers().length) return '<div class="card share-panel"><h2>Sharing</h2><p>You are the only user here. Add another user from the account menu and you can share your connections with them.</p></div>';
  return `<div class="card share-panel"><div class="share-switch-row"><div><h2>Share my connections</h2><p>Other users here can use a shared connection for their own bots. They never see its key and cannot change or delete it.</p></div>
    <label class="switch"><input type="checkbox" role="switch" id="share-all" ${sharingState.share_all ? 'checked' : ''}><span class="switch-track" aria-hidden="true"></span><span class="switch-text">Share all my connections, including ones I add later</span></label></div></div>`;
}
function bindSharingPanel(redraw) {
  const toggle = $('#share-all');
  if (!toggle) return;
  toggle.onchange = safe(async () => {
    toggle.disabled = true;
    try { sharingState = await api('instance/sharing', {share_all: toggle.checked}); await refresh(); redraw(); toast(toggle.checked ? 'All your connections are shared.' : 'Sharing is back to the connections you chose.'); }
    catch (e) { toggle.checked = !toggle.checked; throw e; }
    finally { toggle.disabled = false; }
  });
}
function shareConnection(p) {
  const chosen = new Set(p.shared_with || []), all = sharingState.share_all;
  dialog(`<h2>Share ${esc(p.name)}</h2><p>People you choose can use this connection for their own bots. They cannot see its key or change it. You can stop sharing at any time.</p>${all ? '<p class="subtle">You share all your connections, so everyone here can already use this one. Turn that off in Models to choose people one by one.</p>' : ''}<fieldset class="share-people"><legend>Share with</legend>${sharingUsers().map(u => `<label class="login-choice"><input name="user" type="checkbox" value="${esc(u.id)}" ${chosen.has(u.id) || all ? 'checked' : ''} ${all ? 'disabled' : ''}> ${esc(u.name)}</label>`).join('')}</fieldset>`, async () => {
    if (all) return;
    const picked = [...$('#editor-form').querySelectorAll('[name=user]:checked')].map(b => b.value);
    sharingState = await api('instance/sharing', {connection_id: p.id, shared_with: picked});
    toast(picked.length ? 'Shared with ' + picked.length + (picked.length === 1 ? ' person.' : ' people.') : 'No longer shared.');
  });
  $('#editor-form [type=submit]').textContent = all ? 'Close' : 'Save sharing';
}
