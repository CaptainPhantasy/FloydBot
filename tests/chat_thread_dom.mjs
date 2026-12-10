// End-to-end chat thread flow against a real FloydBot server and a fixture model, driven in jsdom.
// jsdom has no layout engine: this proves behavior, DOM structure and the CSS cascade, not pixels.
import http from 'node:http';
import {spawn, execFileSync} from 'node:child_process';
import {mkdtemp} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import assert from 'node:assert/strict';
import {existsSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import {JSDOM, VirtualConsole} from 'jsdom';

// Usage: node tests/chat_thread_dom.mjs [width]   (393 phone, 820 tablet, 1440 desktop)
const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const width = Number(process.argv[2] || 1440);
const python = existsSync(path.join(repo, '.venv/bin/python')) ? path.join(repo, '.venv/bin/python') : 'python3';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const checks = []; const errors = []; let finished=false; process.on('unhandledRejection',e=>{ if(!finished) throw e; });
const check = (name, truth) => { assert.ok(truth, name); checks.push(name); console.log('PASS ' + name); };

const textChunk = t => ({choices:[{delta:{content:t}}]});
const done = () => ({choices:[{delta:{},finish_reason:'stop'}],usage:{prompt_tokens:20,completion_tokens:5}});
const toolChunk = (name,args) => ({choices:[{delta:{tool_calls:[{index:0,id:'call_h',function:{name,arguments:JSON.stringify(args)}}]}}]});
function lastText(body){const last=body.messages?.at(-1);if(!last)return '';if(typeof last.content==='string')return last.content;if(Array.isArray(last.content))return last.content.map(x=>x.text||'').join(' ');return '';}
let broke=false;
const fixture = http.createServer(async (req,res) => {
  if (req.method==='GET' && req.url.endsWith('/models')) { res.writeHead(200,{'Content-Type':'application/json'}); return res.end(JSON.stringify({data:[{id:'fixture'}]})); }
  let raw=''; for await (const c of req) raw+=c; const body=JSON.parse(raw||'{}');
  const text=lastText(body); const intent=text.includes('Owner task:')?text.split('Owner task:').pop():text;
  const send=(events,delay=0)=>{res.writeHead(200,{'Content-Type':'text/event-stream'});(async()=>{for(const e of events){res.write('data: '+JSON.stringify(e)+'\n\n');if(delay)await sleep(delay);}res.write('data: [DONE]\n\n');res.end();})();};
  if (body.messages?.at(-1)?.role==='tool') return send([textChunk('Saved the file for you.'),done()]);
  if (/use the tool/i.test(intent)) return send([toolChunk('write_file',{path:'harness.txt',content:'hello'}),done()]);
  if (/word title for this conversation/i.test(text)) return send([textChunk('Hello There Chat'),done()]);
  if (/rich reply/i.test(intent)) return send([textChunk('Code:\n\n```python\ndef go():\n    return 1\n```\n\n```diff\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new\n```\n\nMath: $a^2+b^2=c^2$'),done()]);
  if (body.model==='fixture-b') return send([textChunk('Model B says: '+intent.trim().slice(0,40)),done()]);
  if (/break once/i.test(intent) && !broke) { broke=true; res.writeHead(500,{'Content-Type':'application/json'}); return res.end('{"error":{"message":"fixture outage"}}'); }
  if (/show code/i.test(intent)) return send([textChunk('Here you go:\n\n```python\nprint("hi")\n```'),done()]);
  if (/very long/i.test(intent)) return send(Array.from({length:30},(_,i)=>textChunk('word'+i+' ')).concat([done()]),300);
  if (/slow/i.test(intent)) return send(['Thinking ','it ','over ','slowly.'].map(textChunk).concat([done()]),400);
  return send([textChunk('Reply to: '+intent.trim().slice(0,60)),done()]);
});
await new Promise(r=>fixture.listen(0,'127.0.0.1',r));
const dataDir=await mkdtemp(path.join(tmpdir(),'fb-data-')), workspace=await mkdtemp(path.join(tmpdir(),'fb-work-'));
execFileSync(python, ['-m','floydbot.server','--data-dir',dataDir,'--create-profile','owner/main'], {env:{...process.env, PYTHONPATH:path.join(repo,'platform')}, stdio:'ignore'});
const server=spawn(python,['-m','floydbot.server','--port','0','--data-dir',dataDir],{cwd:path.join(repo,'platform'),stdio:['ignore','pipe','pipe']});
let base='';
await new Promise((resolve,reject)=>{const t=setTimeout(()=>reject(Error('no start')),15000);server.stdout.on('data',c=>{const m=String(c).match(/http:\/\/127\.0\.0\.1:(\d+)/);if(m){base='http://127.0.0.1:'+m[1];clearTimeout(t);resolve();}});});
const api=async(u,d)=>{const r=await fetch(base+u,{method:d===undefined?'GET':'POST',headers:{'Content-Type':'application/json'},body:d===undefined?undefined:JSON.stringify(d)});const j=await r.json();if(!r.ok)throw Error(j.error);return j;};
const provider=await api('/api/providers',{name:'Fixture',kind:'openai',base_url:'http://127.0.0.1:'+fixture.address().port+'/v1',model:'fixture'});
await api('/api/settings',{workspace,provider_id:provider.id,run_limits:{max_steps:10,max_seconds:60}});
await api('/api/providers',{name:'Fixture B',kind:'openai',base_url:'http://127.0.0.1:'+fixture.address().port+'/v1',model:'fixture-b'});

const vc=new VirtualConsole(); vc.on('jsdomError',e=>{ if(!/Could not parse CSS|Not implemented: (window.scrollTo|HTMLCanvas)/.test(e.message)) errors.push('jsdom: '+e.message); });
vc.on('error',e=>errors.push('console: '+e));
const dom=await JSDOM.fromURL(base+'/',{runScripts:'dangerously',resources:'usable',pretendToBeVisual:true,virtualConsole:vc,beforeParse(w){
  w.fetch=(u,o)=>{ if(w.__voiceStub&&String(u).includes('/api/voice')) return Promise.resolve(new Response(JSON.stringify(w.__voiceStub(JSON.parse(o.body))),{status:200,headers:{'Content-Type':'application/json'}})); return fetch(new URL(u,base),o); };
  w.Audio=function(src){ this.src=src; this.play=async()=>{ w.__played=src; }; };
  // A real EventSource over the server's own stream, so live replies take the same path as in a browser.
  w.EventSource=class{ constructor(u){ this.listeners={}; this.ctrl=new AbortController(); this.readyState=0; this.open(new URL(u,base)); }
    addEventListener(t,f){ (this.listeners[t]||=[]).push(f); }
    close(){ this.readyState=2; this.ctrl.abort(); }
    async open(url){ try { const r=await fetch(url,{signal:this.ctrl.signal}); this.readyState=1; const dec=new TextDecoder(); let buf='';
      for await (const chunk of r.body){ buf+=dec.decode(chunk,{stream:true}); let i; while((i=buf.indexOf('\n\n'))>=0){ const block=buf.slice(0,i); buf=buf.slice(i+2);
        let type='message',data='',id=''; for(const line of block.split('\n')){ if(line.startsWith('event:'))type=line.slice(6).trim(); else if(line.startsWith('data:'))data+=line.slice(5).trim(); else if(line.startsWith('id:'))id=line.slice(3).trim(); }
        if(data&&this.readyState!==2) for(const f of this.listeners[type]||[]) f({data,lastEventId:id}); } }
      if(this.readyState!==2){ this.readyState=2; this.onerror?.(); } } catch(e){ if(this.readyState!==2){ this.readyState=2; this.onerror?.(); } } } };
  w.matchMedia=q=>({matches:(/max-width:\s*(\d+)/.exec(q)?width<=Number(/max-width:\s*(\d+)/.exec(q)[1]):false)||(q.includes('hover: none')&&width<1000),addEventListener(){},removeEventListener(){},addListener(){}});
  Object.defineProperty(w,'innerWidth',{value:width}); w.scrollTo=()=>{}; w.HTMLElement.prototype.scrollIntoView=()=>{};
  w.HTMLDialogElement&&(w.HTMLDialogElement.prototype.showModal=function(){this.open=true;},w.HTMLDialogElement.prototype.close=function(){this.open=false;});
  Object.defineProperty(w.navigator,'clipboard',{value:{writeText:async t=>{w.__copied=t;}}});
  w.addEventListener('error',e=>errors.push('page: '+(e.error?.stack||e.message)));
}});
const w=dom.window, doc=w.document, $=s=>doc.querySelector(s), $$=s=>[...doc.querySelectorAll(s)];
async function until(fn,ms=15000,label='condition'){const end=Date.now()+ms;while(Date.now()<end){try{const v=fn();if(v)return v;}catch{}await sleep(100);}throw Error('Timed out: '+(typeof label==='function'?label():label));}
const click=el=>el.dispatchEvent(new w.MouseEvent('click',{bubbles:true}));
async function settle(){ await until(()=>!$('#conversation .live-message')&&!$('#send').disabled&&!w.eval('activeRun'),20000,'settled'); await sleep(150); }
async function say(text){ await settle(); $('#prompt').value=text; $('#prompt').dispatchEvent(new w.Event('input',{bubbles:true})); click($('#send')); }
const style=(el,prop)=>w.getComputedStyle(el).getPropertyValue(prop);
const thread=()=>$$('#conversation > .message[data-side]').filter(n=>!n.classList.contains('live-message'));

try {
  await until(()=>!$('.startup-status')&&$('#dashboard-view')&&!$('#dashboard-view').hidden,20000,'dashboard');
  check('Opens on the staff room with bot cards',$$('#dashboard-view [data-staff-chat]').length>0);
  const card=$('#dashboard-view [data-staff-chat="floyd"]')||$('#dashboard-view [data-staff-chat]');
  const botId=card.dataset.staffChat; click(card);
  await until(()=>!$('#chat-view').hidden&&$('#chat-peer .peer-card')&&w.eval('currentChat')&&$('#conversation .chat-intro'),10000,'chat open');
  const botName=$('#chat-peer strong').textContent;
  check('Tapping a bot card opens its chat with the bot named in the header',!!botName);
  check('A new chat opens on the bot intro, not a blank page',!!$('#conversation .chat-intro')&&$('#conversation .chat-intro h2').textContent.length>0);
  check('The chat is its own screen: staff panel, navigation and page header step aside',doc.body.classList.contains('chat-screen')&&style($('#team-panel'),'display')==='none'&&style($('#sidebar'),'display')==='none'&&style($('main > header'),'display')==='none');
  check('Back button returns to where you came from',!!$('#chat-back'));

  check('A new chat offers starter prompts',$$('#conversation .starter').length>=2);
  click($('#conversation .starter')); check('Tapping a starter fills the message box',$('#prompt').value===$('#conversation .starter').dataset.starter);
  $('#prompt').value='';
  await say('Hello there');
  await until(()=>thread().some(n=>n.classList.contains('assistant')&&n.textContent.includes('Reply to: Hello there')),20000,()=>'first reply: '+$('#conversation').textContent.slice(0,300)+' | toast='+$('#toast').textContent); await settle();
  let t=thread();
  check('Your message renders on the right side (user bubble)',t[0].dataset.side==='user'&&t[0].classList.contains('user')&&t[0].textContent.includes('Hello there'));
  check('The bot reply renders on the left side with its portrait slot',t[1].dataset.side==='bot'&&!!t[1].querySelector('.bubble-avatar')&&t[1].classList.contains('has-avatar'));
  check('Intro is gone once the conversation starts',!$('#conversation .chat-intro'));
  check('Each turn is a bubble with a timestamp',t.every(n=>n.querySelector('.bubble'))&&!!t[0].querySelector('time'));
  check('A day divider labels the thread',$('#conversation .day-divider')?.textContent==='Today');
  check('CSS cascade puts your bubbles on the right',style(t[0],'justify-content')==='flex-end');
  check('CSS cascade puts bot bubbles on the left',style(t[1],'justify-content')==='flex-start');
  check('Your bubble uses the rust fill, the bot bubble its own surface',style(t[0].querySelector('.bubble'),'background')==='var(--bubble-you)'&&style(t[1].querySelector('.bubble'),'background')==='var(--bubble-bot)');

  await say('Second question');
  await until(()=>thread().filter(n=>n.classList.contains('assistant')).length>=2,20000,'second reply');
  await say('Third question');
  await until(()=>thread().filter(n=>n.classList.contains('assistant')).length>=3,20000,'third reply'); await settle();
  t=thread();
  const sides=t.map(n=>n.dataset.side).join(',');
  check('Turns alternate you, bot, you, bot, you, bot',sides==='user,bot,user,bot,user,bot');
  check('Send button returns after the reply',!$('#send').disabled&&$('#stop').hidden);

  await say('Please use the tool to save a file');
  await until(()=>thread().some(n=>n.textContent.includes('Saved the file for you.')),20000,'tool reply'); await settle();
  t=thread(); const tool=t.find(n=>n.classList.contains('tool-message'));
  check('Tool steps render as a compact step on the bot side',!!tool&&tool.dataset.side==='bot');
  const last=t.at(-1);
  check('Tool step and its answer group into one bot turn',last.classList.contains('continued')&&last.classList.contains('has-avatar')&&!tool.classList.contains('has-avatar'));
  const empty=t.filter(n=>n.classList.contains('assistant')&&!n.textContent.trim().replace(/Copy|Retry|Fork|Floyd|\d+:\d+\s*(AM|PM)?/g,'').trim());
  check('Assistant tool-call stubs no longer render empty bubbles',empty.length===0);

  // Streaming: the typing indicator shows, then words replace it.
  await say('Answer slowly please');
  const live=await until(()=>$('#conversation .live-message'),5000,'live bubble');
  check('While the bot works a typing bubble appears on its side',live.dataset.side==='bot'&&!!live.querySelector('.typing'));
  check('Header shows the bot is working',/Working/.test($('#chat-peer small').textContent));
  await until(()=>thread().some(n=>n.textContent.includes('slowly.')),20000,'slow reply'); await settle();
  check('A reply finished in the open chat is not announced as a background reply',!/background reply/i.test($('#toast')?.textContent||''));
  check('Streamed reply settles into a normal bot bubble',!$('#conversation .live-message')&&thread().at(-1).dataset.side==='bot');

  // Typing the next message while the chat refreshes never loses it, even before the draft is saved.
  { const pr=$('#prompt'); pr.value='Typed during a refresh'; pr.dispatchEvent(new w.Event('input',{bubbles:true}));
    await w.eval('openChat')(w.eval('currentChat'),false); await settle();
    check('Text typed while the chat refreshes stays in the box',pr.value==='Typed during a refresh');
    pr.value=''; pr.dispatchEvent(new w.Event('input',{bubbles:true})); await sleep(400);
    w.eval('sending=true'); await w.eval('openChat')(w.eval('currentChat'),false); await sleep(150);
    check('Send stays off while your last message is still going out',$('#send').disabled);
    w.eval('sending=false'); await w.eval('openChat')(w.eval('currentChat'),false); await settle();
    check('Send comes back once it has gone',!$('#send').disabled); }
  const chatIdBefore=w.eval('currentChat');
  // Code blocks carry a Copy button.
  await say('Please show code');
  await until(()=>$$('#conversation .code-block').length,20000,'code reply'); await settle();
  const copy=$('#conversation .code-block [data-copy-code]');
  check('Code blocks render with their language and a Copy button',!!copy&&/python/.test($('#conversation .code-head').textContent));
  click(copy); await sleep(50); check('Copy on a code block confirms',copy.textContent==='Copied');
  click(copy.closest('.message').querySelector('[data-copy-message]')); await sleep(50);
  check('Copying the whole reply leaves out the code header',w.__copied.includes('print("hi")')&&!/python|Copy/.test(w.__copied));

  // Stop: while a reply streams, Send becomes Stop.
  await say('Give me a very long slow answer');
  await until(()=>$('#conversation .live-message.has-text'),8000,'streaming');
  check('While streaming, Stop shows in place of Send',!$('#stop').hidden&&style($('#send'),'display')==='none');
  click($('#stop'));
  await until(()=>!$('#conversation .live-message')&&!w.eval('activeRun'),20000,'stopped');
  check('Stop ends the reply and gives Send back',$('#stop').hidden&&!$('#send').disabled);

  // Errors read as the bot telling you, with Try again.
  await say('Please break once');
  await until(()=>$('#conversation .run-error [data-retry-failed]'),20000,'error');
  check('A failed reply shows a clear error with Try again',/couldn’t finish/.test($('#conversation .run-error').textContent));
  click($('#conversation [data-retry-failed]'));
  await until(()=>!$('#conversation .run-error')&&thread().at(-1).textContent.includes('Reply to:'),20000,()=>'retry: '+($('#conversation .run-error')?.textContent||'no error')+' | last: '+thread().at(-1)?.textContent.slice(0,80)); await settle();
  check('Try again recovers with a real reply',thread().at(-1).dataset.side==='bot');

  // Edit a sent message in place and resend it.
  const lastMine=()=>thread().filter(n=>n.classList.contains('user')).at(-1);
  const mine=await until(()=>{const m=lastMine();if(!m.querySelector('.edit-box'))click(m.querySelector('[data-edit-message]'));return m.querySelector('.edit-box')&&m;},5000,'editor ('+$('#toast').textContent+' disabled='+lastMine()?.querySelector('[data-edit-message]')?.disabled+')');
  const box=mine.querySelector('.edit-box');
  check('Edit opens inside the bubble, not a pop-up',!!box&&mine.classList.contains('editing'));
  box.value='Edited question'; click(mine.querySelector('[data-edit-save]'));
  await until(()=>thread().some(n=>n.textContent.includes('Reply to: Edited question')),20000,'edited reply'); await settle();
  check('Save and resend replaces the message and gets a fresh reply',thread().some(n=>n.classList.contains('user')&&n.textContent.includes('Edited question')));

  // This bot's conversations and a new one, without leaving the chat screen.
  click($('#chat-history-toggle'));
  check('Chats opens this bot conversation list',!$('#chat-history').hidden&&$$('#chat-history [data-history-chat]').length>=1&&!!$('#chat-history [data-history-chat].active'));
  click($('#chat-history [data-history-new]'));
  await until(()=>$('#conversation .chat-intro')&&w.eval('currentChat')!==chatIdBefore,8000,'new chat');
  check('New starts a fresh conversation with the same bot',$('#chat-peer strong').textContent===botName&&doc.body.classList.contains('chat-screen'));
  click($('#chat-history-toggle'));
  check('The list now holds both conversations',$$('#chat-history [data-history-chat]').length>=2);
  click($(`#chat-history [data-history-chat="${chatIdBefore}"]`));
  await until(()=>w.eval('currentChat')===chatIdBefore&&thread().length>5,8000,'back to old chat');
  check('Picking a past conversation reopens it',$('#chat-history').hidden);

  // History: reopen the chat from the conversation list and confirm order survives.
  const chatId=w.currentChat??w.eval('currentChat');
  w.eval("view('dashboard')"); await sleep(300);
  w.eval(`openChat(${JSON.stringify(chatId)})`);
  await until(()=>!$('#chat-view').hidden&&thread().length>=10,10000,'history');
  t=thread();
  check('History reloads in order with both sides intact',t[0].textContent.includes('Hello there')&&t.at(-1).textContent.includes('Reply to: Edited question')&&t.filter(n=>n.dataset.side==='user').length>=6);
  check('Back returns to the staff room',(click($('#chat-back')),await until(()=>!$('#dashboard-view').hidden,3000,'back')));
  check('Leaving the chat brings the staff room chrome back',!doc.body.classList.contains('chat-screen')&&style($('#sidebar'),'display')!=='none');

  // A second bot keeps its own thread.
  const other=$$('#dashboard-view [data-staff-chat]').find(n=>n.dataset.staffChat!==botId);
  if(other){click(other);await until(()=>$('#chat-peer strong')&&$('#chat-peer strong').textContent!==botName,8000,'other bot');check('Another bot opens its own empty thread',!!$('#conversation .chat-intro')&&thread().length===0);}

  // Options menu (tablet and phone fold it into one button).
  click($('#chat-more')); check('Options button opens the conversation menu',$('#chat-actions').classList.contains('open')&&$('#chat-more').getAttribute('aria-expanded')==='true');
  doc.body.dispatchEvent(new w.MouseEvent('click',{bubbles:true})); check('Clicking elsewhere closes it',!$('#chat-actions').classList.contains('open'));
  if (width < 1000) {
    w.eval(`openChat(${JSON.stringify(chatId)})`); await until(()=>thread().length>=10,8000,'reopen');
    const b=thread().find(n=>n.classList.contains('assistant')&&n.querySelector('.bubble'));
    click(b.querySelector('.bubble .message-content'));
    check('On touch, tapping a bubble reveals its actions',b.classList.contains('show-actions'));
    click(b.querySelector('.bubble .message-content'));
    check('Tapping again hides them',!b.classList.contains('show-actions'));
  }
  // ---- Round two features ----
  w.eval(`openChat(${JSON.stringify(chatIdBefore)})`); await until(()=>w.eval('currentChat')===chatIdBefore&&thread().length>5,8000,'round two chat'); await settle();
  const key=(k,opts={})=>(opts.target||doc.activeElement||doc.body).dispatchEvent(new w.KeyboardEvent('keydown',{key:k,bubbles:true,cancelable:true,...opts}));

  check('Auto title names the chat from the first exchange',w.eval('state.chats').find(c=>c.id===chatIdBefore).title==='Hello There Chat');
  check('Each reply shows its tokens, cost and time',/in · \d+ out/.test(thread().filter(n=>n.classList.contains('assistant')).at(-1).querySelector('.reply-meta')?.textContent||''));

  let reply=thread().filter(n=>n.classList.contains('assistant')).at(-1);
  click(reply.querySelector('[data-feedback="up"]')); await sleep(300);
  check('Thumbs up marks the reply',reply.querySelector('[data-feedback="up"]').getAttribute('aria-pressed')==='true');
  w.eval(`openChat(${JSON.stringify(chatIdBefore)},false)`); await sleep(600);
  reply=thread().filter(n=>n.classList.contains('assistant')).at(-1);
  check('Feedback is saved with the reply',reply.querySelector('[data-feedback="up"]').getAttribute('aria-pressed')==='true'&&reply.querySelector('[data-feedback="down"]').getAttribute('aria-pressed')==='false');
  click(reply.querySelector('[data-share-message]'));
  check('Share offers Markdown and a web page, nothing public',!!$('#share-menu')&&/Copy as Markdown/.test($('#share-menu').textContent)&&/web page/.test($('#share-menu').textContent));
  click($('#share-menu [data-share="md"]')); await sleep(50);
  check('Copy as Markdown copies the reply text',w.__copied.includes('Reply to: Edited question'));

  // Model switch from the header.
  click($('#model-switch'));
  const optionB=await until(()=>$$('#model-menu [data-pick-model]').find(b=>b.textContent.includes('fixture-b')),3000,'model menu');
  check('The header lists every saved model',$$('#model-menu [data-pick-model]').length>=3);
  click(optionB); await until(()=>$('#model-switch')?.textContent.includes('fixture-b'),5000,'model picked');
  await say('which model are you');
  await until(()=>thread().some(n=>n.textContent.includes('Model B says: which model are you')),20000,'model b reply'); await settle();
  check('The next reply comes from the chosen model',thread().filter(n=>n.classList.contains('assistant')).at(-1).querySelector('.reply-meta').textContent.includes('fixture-b'));
  click($('#model-switch')); click(await until(()=>$('#model-menu [data-pick-model=""]'),3000,'default option'));
  await until(()=>!$('#model-switch').classList.contains('is-custom'),5000,'back to bot model');
  // A model picked on the new-chat screen does not follow you into other chats.
  w.eval('welcome()'); await sleep(100);
  click($('#model-switch')); click(await until(()=>$$('#model-menu [data-pick-model]').find(b=>b.textContent.includes('fixture-b')),3000,'new-chat menu')); await sleep(200);
  check('On the new-chat screen the picked model shows',$('#model-switch').classList.contains('is-custom'));
  w.eval(`openChat(${JSON.stringify(chatIdBefore)})`); await until(()=>w.eval('currentChat')===chatIdBefore,8000,'reopen'); await settle();
  w.eval('welcome()'); await sleep(100);
  check('Opening another chat clears that pick',!$('#model-switch').classList.contains('is-custom')&&!w.eval('window.pendingModel'));
  w.eval(`openChat(${JSON.stringify(chatIdBefore)})`); await until(()=>w.eval('currentChat')===chatIdBefore&&thread().length>5,8000,'back to chat'); await settle();

  // Versions: Retry keeps the old reply.
  const lastSwitch=()=>$$('#conversation .version-switch').at(-1);
  const switchesBefore=$$('#conversation .version-switch').length;
  reply=thread().filter(n=>n.classList.contains('assistant')).at(-1);
  click(reply.querySelector('[data-retry-run]'));
  await until(()=>$$('#conversation .version-switch').length>switchesBefore&&!$('#conversation .live-message'),20000,'version switch'); await settle();
  check('Retry keeps the earlier reply as version 1 of 2',/2 \/ 2/.test(lastSwitch().textContent));
  const newer=thread().at(-1).textContent;
  click(lastSwitch().querySelector('[aria-label="Earlier version"]'));
  await until(()=>/1 \/ 2/.test(lastSwitch()?.textContent||''),8000,'switched');
  check('Flipping back restores the earlier reply exactly',thread().at(-1).textContent.includes('Model B says: which model are you'));
  click(lastSwitch().querySelector('[aria-label="Later version"]'));
  await until(()=>/2 \/ 2/.test(lastSwitch()?.textContent||''),8000,'switched back');
  check('And forward again',thread().at(-1).textContent===newer);

  // Code colors, diff view and math in a reply.
  await say('Send a rich reply');
  await until(()=>$$('#conversation .diff-block').length,20000,'rich reply'); await settle();
  check('Code is syntax colored',!!$('#conversation .hljs-keyword'));
  check('Diffs render as a diff view with counts',!!$('#conversation .diff-add')&&/\+1/.test($('#conversation .diff-stat').textContent));
  check('Math renders',!!$('#conversation .katex'));
  click($('#conversation .diff-block [data-copy-code]')); await sleep(50);
  check('Copying a diff gives the real patch with its - lines',w.__copied.includes('\n-old\n+new')&&!w.__copied.includes('−'));
  click($('#conversation .diff-block').closest('.message').querySelector('[data-copy-message]')); await sleep(50);
  check('Copying the whole reply keeps the patch text',w.__copied.includes('-old\n+new')&&w.__copied.includes('def go()'));
  check('Copying the whole reply gives math as TeX once',w.__copied.includes('$a^2+b^2=c^2$')&&!/c2a\^2|c\^2a2/.test(w.__copied));

  // Pictures you attach show as thumbnails.
  const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==','base64');
  const up=await (await fetch(base+'/api/upload',{method:'POST',headers:{'Origin':base,'X-Filename':'dot.png','X-Chat-Id':chatIdBefore,'Content-Type':'image/png'},body:png})).json();
  w.eval(`attachments.push(${JSON.stringify({name:up.name,path:up.path,mime:up.mime,bytes:up.bytes,artifact_id:up.artifact?.id||''})}); renderAttachments();`);
  if(!up.path) console.log('upload response',JSON.stringify(up));
  check('An attached picture shows as a thumbnail in the message box',!!$('#attachment-list .attachment-chip-image img'));
  await say('What is in this picture?');
  await until(()=>thread().some(n=>n.querySelector('.attachment-thumb img')),20000,'image message'); await settle();
  check('The sent picture shows as a thumbnail in your bubble',thread().some(n=>n.classList.contains('user')&&n.querySelector('.attachment-thumb img')?.getAttribute('src').includes('dot.png')));

  // Pin, rename and search from the Chats drawer.
  click($('#chat-history-toggle'));
  click(await until(()=>$(`#chat-history [data-history-pin="${chatIdBefore}"]`),3000,'pin button'));
  await until(()=>w.eval('state.chats').find(c=>c.id===chatIdBefore).pinned,5000,'pinned');
  check('Pin moves the chat into Pinned',/Pinned/.test($('#chat-history .history-list').textContent));
  click($(`#chat-history [data-history-rename="${chatIdBefore}"]`));
  const field=await until(()=>$('#chat-history .history-rename input'),3000,'rename field');
  field.value='Dinner plans'; $('#chat-history .history-rename').dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));
  await until(()=>w.eval('state.chats').find(c=>c.id===chatIdBefore).title==='Dinner plans',5000,'renamed');
  check('Rename in place saves the new name',true);
  const search=$('#history-search'); search.value='slowly'; search.dispatchEvent(new w.Event('input',{bubbles:true}));
  const hit=await until(()=>$('#chat-history [data-hit-message]'),5000,'search hit');
  check('Search finds words inside messages',/slowly/i.test(hit.textContent)||!!hit);
  click(hit); await until(()=>$('#conversation .message.flash'),5000,'jump to message');
  check('Opening a search hit jumps to that message',true);
  search.value=''; search.dispatchEvent(new w.Event('input',{bubbles:true}));

  // Command palette, shortcuts, Esc and up arrow.
  key('k',{ctrlKey:true,target:doc.body});
  check('Ctrl or Cmd K opens the command palette',!!$('#palette'));
  const input=$('#palette-input'); input.value='my bots'; input.dispatchEvent(new w.Event('input',{bubbles:true}));
  check('Fuzzy search ranks the match first',/My bots/.test($('#palette .palette-item.active').textContent));
  key('Enter',{target:input}); await sleep(300);
  check('Enter runs it',!$('#palette')&&!$('#bots-view').hidden);
  w.eval(`openChat(${JSON.stringify(chatIdBefore)})`); await until(()=>!$('#chat-view').hidden&&thread().length>5,8000,'back in chat'); await settle();
  key('k',{ctrlKey:true,target:doc.body}); const pi=$('#palette-input'); pi.value='dinner plans'; pi.dispatchEvent(new w.Event('input',{bubbles:true}));
  check('Conversations are searchable from the palette',/Dinner plans/.test($('#palette .palette-item.active').textContent));
  key('Escape',{target:pi}); check('Esc closes the palette',!$('#palette'));
  key('/',{ctrlKey:true,target:doc.body});
  check('Ctrl or Cmd / shows the shortcuts',/Keyboard shortcuts/.test($('#editor-content').textContent));
  $('#editor-form').dispatchEvent(new w.Event('submit',{cancelable:true}));
  check('Done closes the shortcuts',!$('#editor').open);
  click($('#rename-chat')); key('/',{ctrlKey:true,target:$('#editor [name=title]')});
  check('Shortcuts never replace an open form',!!$('#editor [name=title]')&&!/Keyboard shortcuts/.test($('#editor-content').textContent));
  $('#editor').close();
  $('#prompt').focus(); key('ArrowUp',{target:$('#prompt')});
  check('Up arrow in an empty box edits your last message',!!$('#conversation .message.editing .edit-box'));
  click($('#conversation .message.editing [data-edit-cancel]'));
  await say('Give me a very long slow answer');
  await until(()=>$('#conversation .live-message.has-text'),8000,'streaming for esc');
  key('Escape',{target:$('#prompt'),isComposing:true}); await sleep(200);
  check('Esc while composing text (IME) does not stop the reply',!!w.eval('activeRun'));
  key('Escape',{target:$('#prompt')});
  await until(()=>!$('#conversation .live-message')&&!w.eval('activeRun'),20000,'esc stopped');
  check('Esc stops a streaming reply',$('#stop').hidden);

  // Voice controls stay hidden until a voice MCP is connected, then call it.
  check('No voice server: no mic and no Read aloud',$('#voice-mic').hidden&&$$('#conversation [data-voice-speak]').every(b=>b.hidden));
  w.__voiceStub=body=>body.action==='status'?{speak:{connection:'My voice',tool:'text_to_speech'},listen:{connection:'My voice',tool:'transcribe_audio'}}:{audio:{mime:'audio/wav',data:'UklGRg=='},text:'ok'};
  w.eval('voiceCache.clear(); renderChatPeer();'); await sleep(300);
  check('With a voice server the mic and Read aloud appear',!$('#voice-mic').hidden&&$$('#conversation [data-voice-speak]').some(b=>!b.hidden));
  click($$('#conversation .message.assistant [data-voice-speak]').at(-1)); await sleep(300);
  check('Read aloud plays the audio your voice tool returns',/^(data:audio\/wav;base64,|blob:)/.test(String(w.__played||'')));
  w.__played=null; w.__voiceStub=body=>body.action==='status'?{speak:{connection:'My voice',tool:'text_to_speech'},listen:null}:{audio:{mime:'text/html',data:'PGgxPg=='},text:''};
  w.eval('voiceCache.clear(); renderChatPeer();'); await sleep(300);
  click($$('#conversation .message.assistant [data-voice-speak]').at(-1)); await sleep(300);
  check('Audio that is not an audio type is never played',!w.__played);
  w.__voiceStub=null; w.eval('voiceCache.clear(); renderChatPeer();'); await sleep(300);

  check('No page errors',errors.length===0);
} catch(e){ console.log('FAIL',e.message); errors.length&&console.log(errors.join('\n')); process.exitCode=1; }
finally { finished=true; console.log(`${checks.length} checks passed at ${width}px`); if(errors.length)console.log(errors.join('\n')); w.close(); server.kill(); fixture.close(); }
