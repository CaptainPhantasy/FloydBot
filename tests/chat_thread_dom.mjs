// End-to-end chat thread flow against a real FloydBot server and a fixture model, driven in jsdom.
// jsdom has no layout engine: this proves behavior, DOM structure and the CSS cascade, not pixels.
import http from 'node:http';
import {spawn} from 'node:child_process';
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
  if (/break once/i.test(intent) && !broke) { broke=true; res.writeHead(500,{'Content-Type':'application/json'}); return res.end('{"error":{"message":"fixture outage"}}'); }
  if (/show code/i.test(intent)) return send([textChunk('Here you go:\n\n```python\nprint("hi")\n```'),done()]);
  if (/very long/i.test(intent)) return send(Array.from({length:30},(_,i)=>textChunk('word'+i+' ')).concat([done()]),300);
  if (/slow/i.test(intent)) return send(['Thinking ','it ','over ','slowly.'].map(textChunk).concat([done()]),400);
  return send([textChunk('Reply to: '+intent.trim().slice(0,60)),done()]);
});
await new Promise(r=>fixture.listen(0,'127.0.0.1',r));
const dataDir=await mkdtemp(path.join(tmpdir(),'fb-data-')), workspace=await mkdtemp(path.join(tmpdir(),'fb-work-'));
const server=spawn(python,['-m','floydbot.server','--port','0','--data-dir',dataDir],{cwd:repo,stdio:['ignore','pipe','pipe']});
let base='';
await new Promise((resolve,reject)=>{const t=setTimeout(()=>reject(Error('no start')),15000);server.stdout.on('data',c=>{const m=String(c).match(/http:\/\/127\.0\.0\.1:(\d+)/);if(m){base='http://127.0.0.1:'+m[1];clearTimeout(t);resolve();}});});
const api=async(u,d)=>{const r=await fetch(base+u,{method:d===undefined?'GET':'POST',headers:{'Content-Type':'application/json'},body:d===undefined?undefined:JSON.stringify(d)});const j=await r.json();if(!r.ok)throw Error(j.error);return j;};
const provider=await api('/api/providers',{name:'Fixture',kind:'openai',base_url:'http://127.0.0.1:'+fixture.address().port+'/v1',model:'fixture'});
await api('/api/settings',{workspace,provider_id:provider.id,run_limits:{max_steps:10,max_seconds:60}});

const vc=new VirtualConsole(); vc.on('jsdomError',e=>{ if(!/Could not parse CSS|Not implemented: (window.scrollTo|HTMLCanvas)/.test(e.message)) errors.push('jsdom: '+e.message); });
vc.on('error',e=>errors.push('console: '+e));
const dom=await JSDOM.fromURL(base+'/',{runScripts:'dangerously',resources:'usable',pretendToBeVisual:true,virtualConsole:vc,beforeParse(w){
  w.fetch=(u,o)=>fetch(new URL(u,base),o);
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
  await until(()=>thread().some(n=>n.classList.contains('assistant')&&n.textContent.includes('Reply to: Hello there')),20000,'first reply'); await settle();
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
  check('Streamed reply settles into a normal bot bubble',!$('#conversation .live-message')&&thread().at(-1).dataset.side==='bot');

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
  check('No page errors',errors.length===0);
} catch(e){ console.log('FAIL',e.message); errors.length&&console.log(errors.join('\n')); process.exitCode=1; }
finally { finished=true; console.log(`${checks.length} checks passed at ${width}px`); if(errors.length)console.log(errors.join('\n')); w.close(); server.kill(); fixture.close(); }
