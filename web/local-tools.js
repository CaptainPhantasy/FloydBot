/* Browse the server Mac and its drives, including when the owner uses a phone. */
async function pickMacPath({title='Choose a file',kind='file',start='',onChoose}) {
  let picker=document.getElementById('mac-path-picker');
  if(!picker){picker=document.createElement('dialog');picker.id='mac-path-picker';document.body.append(picker);}
  let current=start||state.settings.workspace;
  const draw=async path=>{
    const d=await api('files?path='+encodeURIComponent(path));current=d.path;
    picker.innerHTML=`<div class="mac-picker"><div class="row end"><h2>${esc(title)}</h2><button type="button" id="close-path-picker" aria-label="Close file browser">×</button></div><p>Files on your Mac and connected drives.</p><div class="drive-shortcuts"><button data-pick-folder="${esc(d.home)}">Home</button><button data-pick-folder="/Applications">Applications</button><button data-pick-folder="/Volumes">All drives</button>${d.drives.map(x=>`<button data-pick-folder="${esc(x.path)}">${esc(x.name)}</button>`).join('')}</div><form id="picker-path" class="path-form"><button type="button" id="picker-up" aria-label="Parent folder">↑</button><input name="path" aria-label="Folder on your Mac" value="${esc(d.path)}"><button>Open</button></form>${kind==='folder'||kind==='model'?`<button id="pick-this-folder" class="primary">${kind==='model'?'Use this model folder':'Choose this folder'}</button>`:''}<div class="file-list">${d.entries.filter(x=>x.directory||kind!=='folder'&&(kind!=='executable'||x.executable)&&(kind!=='model'||x.name.toLowerCase().endsWith('.gguf'))).map(x=>`<button class="file-row" data-pick-path="${esc(x.path)}" data-directory="${x.directory}"><span>${x.directory?'▤':'◇'} ${esc(x.name)}</span><small>${x.directory?'Open folder':kind==='executable'?'Choose program':'Choose file'}</small></button>`).join('')||'<p>No matching files here.</p>'}</div></div>`;
    $('#close-path-picker').onclick=()=>picker.close();
    const choose=async path=>{await onChoose(path);picker.close();};
    picker.querySelectorAll('[data-pick-folder]').forEach(b=>b.onclick=safe(()=>draw(b.dataset.pickFolder)));
    picker.querySelectorAll('[data-pick-path]').forEach(b=>b.onclick=safe(()=>b.dataset.directory==='true'?draw(b.dataset.pickPath):choose(b.dataset.pickPath)));
    $('#picker-up').onclick=safe(()=>draw(d.parent));
    $('#picker-path').onsubmit=safe(e=>{e.preventDefault();return draw(new FormData(e.target).get('path'));});
    if($('#pick-this-folder'))$('#pick-this-folder').onclick=safe(()=>choose(current));
  };
  await draw(current);if(!picker.open)picker.showModal();
}

let catalogSync;
async function syncModelLibrary(force=false,id='') {
  if(catalogSync)return catalogSync;
  catalogSync=api('provider-sync',{force,id}).then(async result=>{await refresh();return result;}).finally(()=>catalogSync=null);
  return catalogSync;
}

async function showModelImport(job) {
  dialog(`<h2>Model import · ${esc(job.name)}</h2><p>${esc(job.path)}</p><p id="saved-import-status" role="status"></p><pre id="saved-import-output"></pre><button type="button" id="cancel-saved-import">Stop import</button>`,async()=>{});
  $('#editor-form button[type=submit]').hidden=true;
  $('#editor').addEventListener('close',()=>{$('#editor-form button[type=submit]').hidden=false;},{once:true});
  $('#cancel-saved-import').onclick=safe(()=>api('model-import-stop',{id:job.id}));
  while($('#saved-import-status')&&$('#editor').open){
    $('#saved-import-status').textContent=job.error||job.status;
    $('#saved-import-output').textContent=job.output||'';
    $('#cancel-saved-import').hidden=job.status!=='running';
    if(job.status!=='running')break;
    await new Promise(r=>setTimeout(r,600));job=await api('model-import?id='+encodeURIComponent(job.id));
  }
}

async function showLocalModels() {
  dialog('<h2>Find local models</h2><p>Find running model servers, or browse weights on your Mac and drives.</p><div id="local-model-results" role="status">Looking for local servers…</div><button type="button" id="browse-model-folder">Browse model files…</button><div id="model-file-results"></div>',async()=>{});
  $('#editor-form button[type=submit]').hidden=true;
  $('#editor').addEventListener('close',()=>{$('#editor-form button[type=submit]').hidden=false;},{once:true});
  const selectFile=path=>{
    const connections=state.providers.filter(p=>p.kind==='ollama'&&new URL(p.base_url).hostname!=='ollama.com');
    $('#model-file-results').innerHTML=`<div class="card"><h3>Import model</h3><p>${esc(path)}</p><label class="field">Ollama connection<select id="import-provider"><option value="">Choose a connection…</option>${connections.map(p=>`<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('')}</select></label>${field('Save model as','import_name',path.split('/').pop().replace(/\.gguf$/i,'').toLowerCase().replace(/[^a-z0-9._-]/g,'-'))}<button type="button" id="start-model-import">Import into Ollama</button><p id="model-import-status" role="status"></p><pre id="model-import-output"></pre><button type="button" id="stop-model-import" hidden>Stop import</button></div>`;
    if(connections.length===1)$('#import-provider').value=connections[0].id;
    $('#start-model-import').onclick=safe(async()=>{
      const button=$('#start-model-import');button.disabled=true;
      try{
        let job=await api('model-import',{path,name:$('#editor [name=import_name]').value,provider_id:$('#import-provider').value});
        $('#stop-model-import').hidden=false;$('#stop-model-import').onclick=safe(()=>api('model-import-stop',{id:job.id}));
        while($('#model-import-status')&&$('#editor').open){
          $('#model-import-status').textContent=job.status==='complete'?'Imported. Choose this model in a bot’s settings.':job.error||('Import '+job.status+'…');
          $('#model-import-output').textContent=job.output||'';
          if(job.status!=='running')break;
          await new Promise(r=>setTimeout(r,600));job=await api('model-import?id='+encodeURIComponent(job.id));
        }
        await refresh();if($('#stop-model-import'))$('#stop-model-import').hidden=true;
      }finally{button.disabled=false;}
    });
  };
  const scan=async path=>{
    $('#model-file-results').textContent='Searching '+path+'…';
    const result=await api('local-models?path='+encodeURIComponent(path));
    $('#model-file-results').innerHTML=`<h3>Models in ${esc(path)}</h3>${result.files.map((f,i)=>`<button type="button" data-model-file="${i}">${esc(f.name)} · ${esc(f.format)}</button>`).join('')||'<p>No GGUF files or Safetensors model folders found. Choose another folder.</p>'}${result.errors.map(e=>`<p>${esc(e)}</p>`).join('')}`;
    document.querySelectorAll('[data-model-file]').forEach(b=>b.onclick=()=>selectFile(result.files[+b.dataset.modelFile].path));
  };
  $('#browse-model-folder').onclick=safe(()=>pickMacPath({title:'Choose model weights',kind:'model',onChoose:selectFile}));
  const d=await api('local-models');
  if(!$('#local-model-results'))return;
  $('#local-model-results').innerHTML=d.services.map((s,i)=>`<div class="card"><h3>${esc(s.name)}</h3><p>${esc(s.base_url)} · ${s.models.length} installed model${s.models.length===1?'':'s'}</p><p>${s.models.map(m=>esc(m.id)+(m.remote?' · cloud':' · local')).join('<br>')||'No models loaded in this server.'}</p><button type="button" data-connect-local="${i}">Add to provider library</button></div>`).join('')||'<p>No local model servers responded. Start Ollama, LM Studio, or your local OpenAI-compatible server, then reopen the finder.</p>';
  $('#local-model-results').insertAdjacentHTML('beforeend',d.folders.map(p=>`<button type="button" data-scan-models="${esc(p)}">Search ${esc(p)}</button>`).join(''));
  document.querySelectorAll('[data-scan-models]').forEach(b=>b.onclick=safe(()=>scan(b.dataset.scanModels)));
  document.querySelectorAll('[data-connect-local]').forEach(b=>b.onclick=safe(async()=>{
    const s=d.services[+b.dataset.connectLocal],existing=state.providers.find(p=>p.kind===s.kind&&p.base_url.replace(/\/$/,'')===s.base_url);
    const p=existing||await api('providers',{name:s.name,kind:s.kind,base_url:s.base_url,models:[]});
    await syncModelLibrary(true,p.id);$('#editor').close();view('models');toast('Local connection saved. Choose a model for your bots.');
  }));
}
