/* Standard SKILL.md packages, shared library and explicit per-bot assignments. */
function renderInstalledSkills(){
  const root=$('#apps-view');
  root.insertAdjacentHTML('beforeend',`<h2>Skills</h2><p>Reusable instructions and supporting files. Choose the skills each bot can use.</p><div class="zapier-connections">${(state.skills||[]).map(s=>`<article class="card"><h3>${esc(s.name)}</h3><p>${esc(s.description)}</p><p>${s.enabled?'Available':'Removed · files kept for recovery'}</p><div class="row"><button data-skill-assign="${s.id}">Choose bots</button><button data-skill-update="${s.id}">Update</button><button data-skill-toggle="${s.id}">${s.enabled?'Remove':'Restore'}</button><button data-skill-delete="${esc(s.id)}">Delete…</button></div><details><summary>Source & version</summary><p>${esc(s.source.local||s.source.repo+'/'+s.source.path)}</p><p>${esc(s.revision||'Local copy')}</p><p>${esc(s.compatibility||'')}</p></details></article>`).join('')||'<div class="card"><p>No skills installed. Open Skills library to choose one.</p></div>'}</div>`);
  root.querySelectorAll('[data-skill-assign]').forEach(b=>b.onclick=()=>assignSkill((state.skills||[]).find(s=>s.id===b.dataset.skillAssign)));
  root.querySelectorAll('[data-skill-update]').forEach(b=>b.onclick=safe(async()=>{b.disabled=true;b.textContent='Updating…';try{await api('skill-install',{id:b.dataset.skillUpdate});await refresh();renderConnectedApps();toast('Skill updated. Bot choices kept.');}finally{b.disabled=false;b.textContent='Update';}}));
  root.querySelectorAll('[data-skill-toggle]').forEach(b=>b.onclick=safe(async()=>{const s=state.skills.find(s=>s.id===b.dataset.skillToggle);await api('skill-toggle',{id:s.id,enabled:!s.enabled});await refresh();renderConnectedApps();}));
  root.querySelectorAll('[data-skill-delete]').forEach(b=>b.onclick=()=>deleteSkill(state.skills.find(s=>s.id===b.dataset.skillDelete)));
}

function deleteSkill(skill){
  dialog(`<h2>Delete ${esc(skill.name)}?</h2><p>This permanently removes the skill, its installed files, and its choices from every bot. To keep the files for recovery, use Remove instead. This cannot be undone.</p>`,async()=>{
    await api('skill-delete',{id:skill.id,confirm:true});
    await refresh();renderConnectedApps();toast('Skill deleted.');
  });
  $('#editor-form [type=submit]').textContent='Delete skill';
  $('#editor-form [type=submit]').classList.add('danger-fill');
}

function assignSkill(skill){
  dialog(`<h2>Bots using ${esc(skill.name)}</h2><p>Each selected bot sees the description and reads the full skill when useful.</p>${state.bots.map(b=>`<label class="login-choice"><input type="checkbox" name="bot" value="${b.id}" ${(b.skill_ids||[]).includes(skill.id)?'checked':''}> ${esc(b.name)}</label>`).join('')}`,async()=>{
    const selected=[...$('#editor-form').querySelectorAll('[name=bot]:checked')].map(b=>b.value);
    for(const b of state.bots){const before=b.skill_ids||[],after=before.filter(id=>id!==skill.id);if(selected.includes(b.id))after.push(skill.id);if(JSON.stringify(before)!==JSON.stringify(after))await api('bots',{id:b.id,skill_ids:after});}
    toast('Skill choices saved.');
  });
  $('#editor-form [type=submit]').textContent='Save bot choices';
}

function browseSkills(bot){
  dialog(`<h2>Skills library</h2><p>Install standard Agent Skills from their publisher, or copy a skill from your Mac.</p><label class="field">Public library<select id="skill-library"><option value="anthropics/skills|skills">Anthropic skills</option><option value="openai/skills|skills/.curated">OpenAI skills</option></select></label><label class="field">Find a skill<input id="skill-search" placeholder="Documents, design, spreadsheets…"></label><button type="button" id="skill-local">Choose a skill folder on this Mac</button><details><summary>Another GitHub skill</summary>${field('GitHub owner/repository','repo','')}${field('Folder containing SKILL.md','path','')}<button type="button" id="skill-repo-install">Install from GitHub</button></details><p id="skill-status" role="status"></p><div id="skill-results"></div>`,async()=>{});
  $('#editor-form [type=submit]').hidden=true;
  let entries=[],repo='anthropics/skills',folder='skills';
  const install=async(source,button)=>{if(button)button.disabled=true;$('#skill-status').textContent='Installing skill and supporting files…';try{const skill=await api('skill-install',{source});if(bot)await api('bots',{id:bot.id,skill_ids:[...new Set([...(bot.skill_ids||[]),skill.id])]});await refresh();$('#editor').close();view(currentView);toast(skill.name+(bot?' installed for '+shortName(bot)+'.':' installed. Choose bots to use it.'));if(!bot)assignSkill(skill);}finally{if(button)button.disabled=false;}};
  const draw=()=>{const q=$('#skill-search').value.toLowerCase();$('#skill-results').innerHTML=entries.filter(s=>s.name.toLowerCase().includes(q)).map(s=>`<article class="card"><h3>${esc(s.name)}</h3><a target="_blank" rel="noopener noreferrer" href="${esc(s.url)}">Read publisher’s instructions ↗</a><button type="button" data-install-skill="${esc(s.path)}">Install${bot?' for '+esc(shortName(bot)):''}</button></article>`).join('')||'<p>No matching skills.</p>';$('#skill-results').querySelectorAll('[data-install-skill]').forEach(b=>b.onclick=safe(()=>install({repo,path:b.dataset.installSkill},b)));};
  const load=safe(async()=>{[repo,folder]=$('#skill-library').value.split('|');$('#skill-status').textContent='Loading public library…';const data=await api('skill-catalog?repo='+encodeURIComponent(repo)+'&folder='+encodeURIComponent(folder));entries=data.skills;$('#skill-status').textContent=entries.length+' skills available';draw();});
  $('#skill-library').onchange=load;$('#skill-search').oninput=draw;
  $('#skill-local').onclick=safe(()=>pickMacPath({title:'Choose a folder containing SKILL.md',kind:'folder',onChoose:path=>install({local:path})}));
  $('#skill-repo-install').onclick=safe(()=>{const form=$('#editor-form');return install({repo:form.elements.repo.value,path:form.elements.path.value},$('#skill-repo-install'));});
  load();
}
