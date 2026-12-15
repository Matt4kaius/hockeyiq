import {downloadPrint} from './print.js';
import {api, ApiError, loadCache, saveCache, clearCache, offlineAllowed} from './access.js';

const $ = (id) => document.getElementById(id);
const escape = (value) => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const button = (label, action, primary = false) => `<button type="button" data-action="${escape(action)}"${primary ? ' class="primary"' : ''}>${escape(label)}</button>`;
const date = (s) => s ? new Date(s + 'T12:00:00').toLocaleDateString('en-US', {month:'short',day:'numeric',year:'numeric'}) : '—';
const uid = () => crypto.randomUUID();
let workspace, selection, saveForm, session, admin, pending=false, offline=false, busy=false;
let refreshFlight;
let inviteCode='', conflict=false, adminError='';
const canWrite=()=>session?.role && session.role!=='viewer';
const canSchedule=()=>['owner','organizer'].includes(session?.role);
const isOwner=()=>session?.role==='owner';
const shell=()=>document.querySelector('.shell');
const signInError=error=>{const box=$('signin-error'); if(box) box.textContent=error.message;};
function notice(message='') {$('notice').textContent=message;}
function connection() {
  $('connection').classList.toggle('warning',offline || pending);
  $('connection').textContent=conflict?'Sync conflict':pending?'Offline changes waiting to sync':offline?'Offline':'Online';
}
function applyWorkspace(next,queued=false) {
  workspace=next;
  session=next.session;
  pending=queued;
  if(!team()) selection=next.data.teams[0]?.id;
  $('access').hidden=true;
  shell().hidden=false;
  render();
}
async function forget() {
  workspace=null; session=null; admin=null; inviteCode=''; adminError='';
  pending=false; conflict=false; selection=null;
  $('dialog').close();$('fields').replaceChildren();$('print').replaceChildren();
  $('view').replaceChildren();$('team').replaceChildren();$('crumb').textContent='';notice();
  await clearCache().catch(()=>{});
}
function accessView(message='', choices=[]) {
  shell().hidden=true;
  $('access').hidden=false;
  const gate = session?.status==='pending';
  $('access').innerHTML=`
    <div class="access-card"><div class="brand"><span class="mark">H<span>↗</span></span> Hockey<span>IQ</span></div>
    <h1>${gate?'Approve this browser':'Sign in'}</h1>
    <p class="muted">${escape(message || (gate?'An organization owner can approve this browser in Organization settings.':'Open your organization workspace.'))}</p>
    <form id="signin">${gate?'':field('Email','email','','email','required autocomplete="username"')+
      field('Password','password','','password','required autocomplete="current-password"')+
      (choices.length?select('Organization','org','',choices.map(x=>[x.id,x.name])):
      field('Invitation code','code','','text','autocomplete="off"')+field('Browser name','label','','text','maxlength="80" placeholder="e.g. Rink tablet"'))}
      <p id="signin-error" role="alert"></p>
      <button class="primary">${gate?'Check approval':'Sign in'}</button>
      ${gate?button('Sign out','signout'):''}
    </form></div>`;
  $('signin').onsubmit=async e=>{
    e.preventDefault();
    const form=e.currentTarget;
    const button=form.querySelector('.primary');
    button.disabled=true;
    try {
      if(!gate) {
        const values=Object.fromEntries(new FormData(form));
        const result=await api('signin','POST',values);
        if(result.organizations) {
          accessView('Choose the organization to open.',result.organizations);
          form.querySelector('[name="password"]').value='';
          return;
        }
      }
      await refresh();
    } catch(error) {signInError(error);}
    finally {button.disabled=false;}
  };
}
function refresh() {
  if(!refreshFlight) refreshFlight=refreshOnline().finally(()=>refreshFlight=null);
  return refreshFlight;
}
async function refreshOnline() {
  if(busy) return;
  try {
    const current=await api('session');
    offline=false;
    if(current.status!=='approved') {
      await forget();session=current;accessView();return;
    }
    const saved=offlineAllowed()?await loadCache().catch(()=>null):null;
    if(saved?.pending && saved.workspace.session.device===current.device && saved.workspace.session.org===current.org && current.role!=='viewer') {
      const draft={...saved.workspace,session:current};
      try {
        const next=await api('workspace','PUT',payload(draft));
        await saveCache(next);
        conflict=false;
        applyWorkspace(next);
      } catch(error) {
        if([400,403,409].includes(error.status)) {
          conflict=true;
          applyWorkspace(draft,true);
          notice(error.message+' Export the saved copy or discard the pending edits to reload.');
        } else throw error;
      }
    } else {
      conflict=false;
      const next=await api('workspace');
      if(offlineAllowed()) await saveCache(next).catch(()=>{});
      else await clearCache().catch(()=>{});
      applyWorkspace(next);
    }
    if(location.hash==='#organization'&&!conflict) await fetchAdmin();
  } catch(error) {
    if(error instanceof ApiError) {
      if(error.status===401||error.status===403) {
        await forget();
        accessView();
      } else if(!workspace) accessView(error.message);
      else notice(error.message);
      return;
    }
    const saved=offlineAllowed()?await loadCache().catch(()=>null):null;
    if(saved?.workspace.session.offlineUntil>Date.now()) {
      offline=true;
      applyWorkspace(saved.workspace,saved.pending);
    } else accessView('Connect to the internet and sign in to open HockeyIQ.');
  }
}
function payload(value) {
  return {revision:value.revision,data:value.data,org:value.session.org,device:value.session.device};
}
async function storeWorkspace() {
  if(conflict) throw new Error('Resolve the sync conflict before editing.');
  try {
    const next=await api('workspace','PUT',payload(workspace));
    offline=false;
    if(offlineAllowed()) await saveCache(next).catch(()=>{});
    applyWorkspace(next);
  } catch(error) {
    if(error instanceof ApiError || !offlineAllowed() || workspace.session.offlineUntil<=Date.now()) throw error;
    await saveCache(workspace,true);
    offline=true;
    pending=true;
    connection();
  }
}
async function fetchAdmin() {
  if(!isOwner()||offline) return;
  try {admin=await api('admin');adminError='';}
  catch(error) {admin=null;adminError=error.message;}
  if(location.hash==='#organization') render();
}
function organizationView() {
  let body=heading(session.name,session.email+' · '+session.role);
  body+=panel('Offline access',`<p class="empty">${offlineAllowed()?'This browser can open a saved copy for up to eight hours after its last online check.':'Enable offline access on a trusted browser to use HockeyIQ at the rink.'}</p>`,
    offline?'' : button(offlineAllowed()?'Turn off offline access':'Enable offline access','offline-toggle'));
  if(conflict) body+=panel('Pending offline edits','<p class="empty">Export your saved copy before discarding changes.</p>',
    button('Export saved copy','export-draft')+button('Discard pending edits','discard-draft'));
  if(!isOwner()) return body;
  body+=panel('Stripe subscription',`<p class="empty">${session.billingHold?'Billing on hold · Contact the HockeyIQ operator':session.paid?'Active paid plan':'Free workspace · Automatic OCR requires the paid plan'}</p>`,
    offline?'':(!session.paid&&!session.billingHold?button('Subscribe','checkout',true):'')+(session.billingCustomer?button('Manage billing','portal'):''));
  if(offline) return body;
  if(!admin) return body+panel('Organization access',`<p class="empty">${escape(adminError||'Loading members and browsers…')}</p>`,button('Refresh','admin-refresh'));
  body+=panel('People',table(['Email','Role',''],admin.members.map(m=>[escape(m.email),escape(m.role),m.role==='owner'?'':button('Change role','role/'+m.id)])),button('Create invitation','invite',true));
  if(inviteCode) body+=panel('Invitation code',`<p class="empty">Share this one-time code directly with the invitee within 24 hours. <strong>${escape(inviteCode)}</strong></p>`);
  return body+panel('Browsers',table(['Name','Email','Status',''],admin.devices.map(d=>[escape(d.label),escape(d.email),escape(d.status),
    d.id===session.device?'This browser':(d.status==='pending'?button('Approve','approve/'+d.id):'')+button('Revoke','revoke/'+d.id)])),button('Refresh','admin-refresh'));
}

const team = () => workspace?.data.teams.find(t => t.id === selection);
const findGame = (id) => team()?.games.find(g => g.id === id);
const gameLink = g => `<a class="link" href="#game/${escape(g.id)}">${escape(g.opponent)}</a>`;
const completed = () => team().games.filter(g => g.status === 'Final').sort((a,b) => b.date.localeCompare(a.date));
const types = ['Goal for','Goal against','Shot for','Shot against','Save','Faceoff win','Faceoff loss','Penalty','Shift','Note'];
const strengths = ['Even strength','Power play','5-on-3','Penalty kill','3-on-5'];
const stat = (g, type) => g.events.filter(e => e.type === type).length;
const score = g => [g.official?.gf ?? stat(g,'Goal for'), g.official?.ga ?? stat(g,'Goal against')];
const scoreText = g => g.status === 'Scheduled' ? '—' : score(g).join(' – ');
const versionStatus = g => g.official?.verified ? 'Verified' : g.official ? 'Review required' : 'Unverified';
const order = (a,b) => a.period - b.period || b.clock.localeCompare(a.clock);
function opportunities(g) {
  let pp = 0, pk = 0, last;
  for (const e of g.events.filter(e => e.type === 'Shift').sort(order)) {
    const current = strengths.indexOf(e.strength);
    const group = current === 1 || current === 2 ? 'pp' : current === 3 || current === 4 ? 'pk' : '';
    if (group !== last) {
      if (group === 'pp') pp++;
      if (group === 'pk') pk++;
    }
    last = group;
  }
  return {pp, pk};
}
const table = (labels, rows, message = 'No records yet.') => rows.length
  ? `<div class="table-wrap"><table><thead><tr>${labels.map(s=>`<th scope="col">${escape(s)}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${row.map(s=>`<td>${s}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`
  : `<p class="empty">${escape(message)}</p>`;
const panel = (title, body, actions = '') => `<section class="panel"><div class="card-head"><h2>${escape(title)}</h2>${actions}</div>${body}</section>`;
const heading = (title, detail, actions = '') => `<div class="heading"><div><h1>${escape(title)}</h1><p>${escape(detail)}</p></div><div class="actions">${actions}</div></div>`;
const cards = (items) => `<div class="cards">${items.map(([label,value])=>`<div class="card"><span class="muted">${escape(label)}</span><strong>${escape(value)}</strong></div>`).join('')}</div>`;
const gamesTable = games => table(['Opponent','Date','Rink','Status','Score',''], games.map(g=>[gameLink(g),date(g.date),escape(g.rink),`<span class="pill ${g.status === 'Final' ? 'final' : ''}">${escape(g.status)}</span>`,`<span class="score">${scoreText(g)}</span>`,`<a class="link" href="#game/${escape(g.id)}">Open →</a>`]));
const roster = () => table(['#','Player','Position',''],team().players.map(p=>[escape(p.number),escape(p.name),escape(p.position),canSchedule()?button('Edit',`player/${p.number}`):'']));
const weekendTable = () => table(['Event','Start date','Type','Games',''],team().weekends.map(e=>[escape(e.name),date(e.date),escape(e.type),team().games.filter(g=>g.weekend===e.id).map(gameLink).join(', ') || '—',canSchedule()?button('Edit',`weekend/${e.id}`):'']));
const playerName = number => team().players.find(p => String(p.number) === String(number))?.name || (number ? '#' + number : '—');
const eventRows = events => events.map(e=>[e.period,escape(e.clock),escape(e.type),escape(playerName(e.player)),escape(e.strength),
  [e.detail,e.line?'Line: '+e.line:'',...[e.assist,e.assist2].filter(Boolean).map(n=>'Assist: '+playerName(n)),e.author].filter(Boolean).map(escape).join(' · ')]);
const eventLabels = ['Period','Clock','Event','Player','Strength','Details'];
const sortedGames = () => [...team().games].sort((a,b)=>b.date.localeCompare(a.date));
function gameView(g) {
  const {pp,pk} = opportunities(g);
  return `<p style="margin-bottom:12px"><a class="link" href="#games">← Games</a></p>` +
    heading(g.opponent, `${team().name} · ${date(g.date)} · ${g.rink || 'Rink TBD'} · ${g.status}`,
      (canSchedule()?button('Edit game',`game/${g.id}`):canWrite()?button('Game status',`status/${g.id}`):'') + (canWrite()?button('Log event',`event/${g.id}`,true):'')) +
    cards([['Score',scoreText(g)],['Detected PP opportunities',pp],['Detected PK opportunities',pk],['Official totals',versionStatus(g)]]) +
    panel('Game log',table([...eventLabels,''], [...g.events].sort(order).map(e=>[...eventRows([e])[0],canWrite() && !(session.role==='scorekeeper'&&e.type==='Note')?button('Edit',`event/${g.id}/${e.id}`):''])),
      canWrite()&&!offline?button('Verify totals',`official/${g.id}`):'') +
    panel('Score sheets', `<p class="empty">Print a six-page score sheet or attach an original and its transcription.</p>` +
      table(['Source','Transcription'], (g.sources || []).map(s=>[`<a class="link" download="${escape(s.name)}" href="${escape(s.url)}">${escape(s.name)}</a>`,escape(s.text)])),
      `<div class="actions">${button('Blank PDF',`print/${g.id}/blank`)}${button('Filled PDF',`print/${g.id}`)}${canWrite()&&!offline?button('Attach source',`source/${g.id}`):''}</div>`);
}
function leaderRows() {
  return team().players.map(p=>{
    let goals = 0, assists = 0, wins = 0, losses = 0;
    for (const g of completed()) for (const e of g.events) {
      if (e.type === 'Goal for' && +e.player === p.number && e.player !== '') goals++;
      if (e.type === 'Goal for' && [e.assist,e.assist2].some(n=>n !== undefined && n !== '' && +n === p.number)) assists++;
      if (e.type === 'Faceoff win' && String(e.player) === String(p.number)) wins++;
      if (e.type === 'Faceoff loss' && String(e.player) === String(p.number)) losses++;
    }
    return {p,goals,assists,wins,losses};
  }).sort((a,b)=>(b.goals+b.assists)-(a.goals+a.assists));
}
function goalieRows() {
  const games = completed();
  return games.flatMap((g,index)=>{
    const tagged = g.events.filter(e=>e.player !== '' && team().players.some(p=>p.position==='Goalie' && String(p.number)===String(e.player)) && ['Save','Goal against'].includes(e.type));
    return [...new Set(tagged.map(e=>e.player))].flatMap(n=>[...new Set(tagged.filter(e=>e.player===n).map(e=>e.period))].sort((a,b)=>a-b).map(period=>{
      const group=tagged.filter(e=>e.player===n && e.period===period);
      const saves=group.filter(e=>e.type==='Save').length;
      const goals=group.length-saves;
      return [games.length-index,gameLink(g),escape(playerName(n)),period,saves,goals,(saves/group.length*100).toFixed(1)+'%'];
    }));
  });
}
function linesTable() {
  const counts = new Map();
  for(const g of completed()) for(const e of g.events.filter(e=>e.type==='Shift' && e.line)) {
    counts.set(e.line,(counts.get(e.line)||0)+1);
  }
  return table(['Line combination','Logged shifts'],[...counts].sort((a,b)=>b[1]-a[1]).map(([name,n])=>[escape(name),n]));
}
function render() {
  if (!workspace) return;
  connection();
  $('add-team').hidden=!canSchedule();
  const [page,id] = (location.hash.slice(1) || 'overview').split('/');
  for (const a of document.querySelectorAll('aside nav a')) {
    if (a.hash === '#' + (page === 'game' ? 'games' : page)) a.setAttribute('aria-current','page');
    else a.removeAttribute('aria-current');
  }
  $('team').innerHTML = workspace.data.teams.map(t=>`<option value="${escape(t.id)}"${t.id===selection?' selected':''}>${escape(t.name)}</option>`).join('');
  $('crumb').textContent = team() ? 'Team Operations / ' + team().name : session.name;
  if(page==='organization') {$('view').innerHTML=organizationView();return;}
  if(!team()) {
    $('view').innerHTML=heading('Team workspace',canSchedule()?'Add a team to get started.':'Your organization has no teams yet.',canSchedule()?button('Add team','team',true):'');
    return;
  }
  const final = completed();
  const wins = final.filter(g=>score(g)[0]>score(g)[1]).length;
  const losses = final.filter(g=>score(g)[0]<score(g)[1]).length;
  const record = [wins,losses,final.length-wins-losses].join('–');
  const total = i => final.reduce((n,g)=>n+score(g)[i],0);
  const summaries = [['Record (W–L–T)',record],['Goals for',total(0)],['Goals against',total(1)],['Roster size',team().players.length]];
  const g = findGame(id);
  const pages = {
    overview: () => `<section class="hero"><h1>${escape(team().name)}</h1><p>Manage your schedule, roster, and game stats.</p>${canSchedule()?button('＋ Schedule game','game',true):''}</section>` + cards(summaries) +
      panel('Upcoming games',gamesTable(team().games.filter(g=>g.status==='Scheduled').sort((a,b)=>a.date.localeCompare(b.date)).slice(0,5)), '<a class="link" href="#games">All games →</a>') +
      panel('Recent results',gamesTable(final.slice(0,4))),
    games: () => heading('Games','Schedule fixtures and track game activity.',canSchedule()?button('＋ Schedule game','game',true):'') + panel('Schedule & results',gamesTable(sortedGames())),
    game: () => g ? gameView(g) : heading('Game unavailable','Choose a game from the selected team.'),
    roster: () => heading('Roster','Manage skaters and goaltenders.',canSchedule()?button('＋ Add player','player',true):'') + panel('Players',roster()),
    events: () => heading('Events','Manage friendly weekends and tournaments.',canSchedule()?button('＋ Add event','weekend',true):'') + panel('Weekends & tournaments',weekendTable()),
    reports: () => {
      const tabs = [['team','Team'],['players','Players'],['goalies','Goalies'],['lines','Lines']];
      const tab = tabs.some(([key])=>key===id) ? id : 'team';
      const content = {
        team: () => cards(summaries) + panel('Final results',gamesTable(final)) + panel('Event results',table(['Event','Played','Goals for','Goals against'],team().weekends.map(w=>{
          const games=final.filter(g=>g.weekend===w.id);
          return [escape(w.name),games.length,games.reduce((n,g)=>n+score(g)[0],0),games.reduce((n,g)=>n+score(g)[1],0)];
        }))),
        players: () => panel('Player leaders',table(['Player','G','A','PTS','FO wins','FO losses',''],leaderRows().map(({p,goals,assists,wins,losses})=>[escape(p.name),goals,assists,goals+assists,wins,losses,button('Report card',`report/player/${p.number}`)]))),
        goalies: () => panel('Completed games by period',table(['Game #','Opponent','Goalie','Period','Saves','GA','SV%'],goalieRows()),team().players.filter(p=>p.position==='Goalie').map(p=>button(p.name,`report/goalie/${p.number}`)).join('')),
        lines: () => panel('Line rankings by logged shifts',linesTable())
      };
      return heading('Reports','Season totals, player performance, and line usage.',tab==='team'||tab==='lines'?button('Download PDF',`report/${tab}`):'') +
        `<nav class="tabs" aria-label="Report type">${tabs.map(([key,label])=>`<a href="#reports/${key}"${key===tab?' aria-current="page"':''}>${label}</a>`).join('')}</nav>` + content[tab]();
    }
  };
  $('view').innerHTML = (Object.hasOwn(pages,page) ? pages[page] : pages.overview)();
}
const field = (label,name,value='',type='text',attrs='required') => `<label class="field">${escape(label)}<input name="${name}" type="${type}" value="${escape(value)}" ${attrs}></label>`;
const select = (label,name,value,options) => `<label class="field">${escape(label)}<select name="${name}">${options.map(([key,text])=>`<option value="${escape(key)}"${String(key)===String(value)?' selected':''}>${escape(text)}</option>`).join('')}</select></label>`;
const options = values => values.map(v=>[v,v]);
const players = () => [['','Unassigned'],...team().players.map(p=>[p.number,`#${p.number} ${p.name}`])];
let externalForm=false;
function editor(title,fields,callback,external=false) {
  externalForm=external;
  $('form-title').textContent=title;
  $('fields').innerHTML=fields;
  $('form-error').textContent='';
  saveForm = callback;
  $('dialog').showModal();
}
const readFile = file => new Promise((resolve,reject)=>{
  const reader=new FileReader();
  reader.onload=()=>resolve(reader.result);
  reader.onerror=()=>reject(new Error('Could not read source file.'));
  reader.readAsDataURL(file);
});
function printGame(g,blank) {
  const rows = blank ? [] : [...g.events].sort(order);
  const sets = [rows.filter(e=>e.type.includes('Goal') || e.type==='Penalty'), ...[1,2,3].map(p=>rows.filter(e=>e.period===p)),rows.filter(e=>e.period>3),rows.filter(e=>e.type==='Note')];
  $('print').innerHTML=['Scoring & penalties','Period 1 log','Period 2 log','Period 3 log','Overtime log','Coaching notes'].map((title,i)=>{
    const data = eventRows(sets[i]);
    while (data.length<13) data.push(Array(6).fill('&nbsp;'));
    return `<section class="print-page"><h1>HockeyIQ score sheet</h1><p>${escape(team().name)} vs ${escape(g.opponent)} · ${date(g.date)}${blank?'':' · '+escape(scoreText(g))}</p><h2>${title}</h2>${table(eventLabels,data)}<p>PP = Power play · PK = Penalty kill · GA = Goals against · FO = Faceoff · SV = Save</p></section>`;
  }).join('');
  downloadPrint($('print'),`hockeyiq-${blank?'blank':'filled'}-${g.date}.pdf`,true);
}
function printReport(kind,n) {
  const p = team().players.find(p=>String(p.number)===n);
  const final = completed();
  let body;
  if(kind==='team') {
    const sums=[0,1].map(i=>final.reduce((total,g)=>total+score(g)[i],0));
    body=table(['Team','Games played','Goals for','Goals against'],[[escape(team().name),final.length,...sums]]) +
      table(['Opponent','Date','Score'],final.slice(0,12).map(g=>[escape(g.opponent),date(g.date),scoreText(g)]));
  } else if(kind==='lines') body=linesTable();
  else if(kind==='goalie' && p) body=table(['Games with entries','Saves','Goals against','Save percentage'],[(()=>{
    const rows=goalieRows().filter(row=>row[2]===escape(p.name));
    const saves=rows.reduce((total,row)=>total+row[4],0);
    const ga=rows.reduce((total,row)=>total+row[5],0);
    return [new Set(rows.map(r=>r[0])).size,saves,ga,saves+ga?(100*saves/(saves+ga)).toFixed(1)+'%':'—'];
  })()]);
  else if(p) {
    const s=leaderRows().find(s=>s.p===p);
    body=table(['Goals','Assists','Points','Faceoff wins','Faceoff losses'],[[s.goals,s.assists,s.goals+s.assists,s.wins,s.losses]]);
  } else return;
  $('print').innerHTML=`<section class="report-page"><h1>${kind==='lines'?'Line rankings':'HockeyIQ report card'}</h1><h2>${escape(p?.name || team().name)}</h2>${body}</section>`;
  downloadPrint($('print'),`hockeyiq-${kind}-report.pdf`,false);
}
document.addEventListener('click', e=>{
  const b=e.target.closest('[data-action]');
  if (!b) return;
  const [action,id,sub]=b.dataset.action.split('/');
  if(action==='signout') {
    if(pending&&!confirm('Sign out and discard pending offline edits?')) return;
    api('signout','POST',{}).then(forget).then(()=>{location.hash='';accessView();}).catch(error=>{
      if(workspace) notice('Reconnect to sign out. '+error.message);
      else signInError(error);
    });
    return;
  }
  if(!workspace) return;
  if(action==='sync-now') {refresh();return;}
  if(action==='admin-refresh') {fetchAdmin();return;}
  if(action==='offline-toggle') {
    (async()=>{
      if(offlineAllowed()) {
        if(pending) throw new Error('Sync or discard pending edits first.');
        await clearCache();localStorage.removeItem('hockeyiq-offline');
      } else {
        const latest=await api('workspace');
        await saveCache(latest);
        localStorage.setItem('hockeyiq-offline','enabled');
        applyWorkspace(latest);
      }
      render();
    })().catch(error=>notice(error.message));
    return;
  }
  if(action==='export-draft') {
    const url=URL.createObjectURL(new Blob([JSON.stringify(workspace.data,null,2)],{type:'application/json'}));
    const a=document.createElement('a');a.href=url;a.download='hockeyiq-offline-edits.json';a.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
    return;
  }
  if(action==='discard-draft' && confirm('Discard pending offline edits and reload the server copy?')) {
    clearCache().then(()=>{pending=false;conflict=false;notice();return refresh();}).catch(error=>notice(error.message));
    return;
  }
  if(['checkout','portal'].includes(action)) {
    b.disabled=true;
    api(action,'POST',{}).then(result=>location.assign(result.url)).catch(error=>notice(error.message)).finally(()=>b.disabled=false);
    return;
  }
  if(['approve','revoke'].includes(action)) {
    if(action==='revoke' && !confirm('Revoke this browser and end its sessions?')) return;
    b.disabled=true;
    api('admin/device','POST',{id,status:action==='approve'?'approved':'revoked'}).then(fetchAdmin).catch(error=>notice(error.message)).finally(()=>b.disabled=false);
    return;
  }
  const roleOptions=options(['organizer','coach','scorekeeper','viewer']);
  if(action==='invite') editor('Create invitation',field('Email','email','','email')+select('Role','role','viewer',roleOptions),
    async d=>{inviteCode=(await api('admin/invite','POST',d)).code;},true);
  if(action==='role') {
    const member=admin?.members.find(m=>m.id===id);
    if(member) editor('Change role',select(member.email,'role',member.role,roleOptions),
      d=>api('admin/role','POST',{...d,id}),true);
  }
  const g=findGame(id);
  const t=team();
  if(action==='status' && g) editor('Game status',select('Status','status',g.status,options(['Scheduled','In progress','Final'])),d=>Object.assign(g,d));
  if(action==='close') $('dialog').close();
  if(action==='team') editor('Add team',field('Team name','name','','text','required maxlength="80"'),d=>{
    const newTeam={id:uid(),name:d.name,players:[],games:[],weekends:[]};
    workspace.data.teams.push(newTeam);
    return newTeam.id;
  });
  if(action==='game') editor(g?'Edit game':'Schedule game',
    field('Opponent','opponent',g?.opponent,'text','required maxlength="100"') + field('Date','date',g?.date,'date') +
    field('Rink','rink',g?.rink,'text','maxlength="100"') +
    select('Event','weekend',g?.weekend,[['','Standalone game'],...t.weekends.map(w=>[w.id,w.name])]) +
    select('Status','status',g?.status,options(['Scheduled','In progress','Final'])),
    d=>{if(g) Object.assign(g,d); else t.games.push({...d,id:uid(),events:[]});});
  if(action==='player') {
    const p=t.players.find(p=>String(p.number)===id);
    editor(p?'Edit player':'Add player',field('Name','name',p?.name,'text','required maxlength="100"')+
      field('Jersey number','number',p?.number,'number','required min="0" max="99"')+
      select('Position','position',p?.position,options(['Forward','Defense','Goalie'])),d=>{
        const number=+d.number;
        if(t.players.some(other=>other!==p&&other.number===number)) throw new Error('That jersey number is already in use.');
        if(p) {
          for(const game of t.games) for(const event of game.events) for(const key of ['player','assist','assist2']) {
            if(String(event[key])===String(p.number)) event[key]=String(number);
          }
          Object.assign(p,{...d,number});
        } else t.players.push({...d,number});
      });
  }
  if(action==='weekend') {
    const w=t.weekends.find(w=>w.id===id);
    editor(w?'Edit event':'Add event',field('Event name','name',w?.name,'text','required maxlength="100"')+
      field('Start date','date',w?.date,'date')+select('Type','type',w?.type,options(['Tournament','Friendly weekend'])),
      d=>{if(w) Object.assign(w,d); else t.weekends.push({...d,id:uid()});});
  }
  if(action==='event' && g) {
    const entry=g.events.find(e=>e.id===sub);
    editor(entry?'Edit event':'Log game event',select('Event type','type',entry?.type,options(session.role==='scorekeeper'?types.filter(type=>type!=='Note'):types))+
      field('Period','period',entry?.period||1,'number','required min="1" max="20"')+
      field('Time remaining (MM:SS)','clock',entry?.clock||'00:00','text','required pattern="[0-9]{2}:[0-5][0-9]"')+
      select('Player','player',entry?.player,players())+
      select('Primary assist (goal for)','assist',entry?.assist,players())+
      select('Secondary assist (goal for)','assist2',entry?.assist2,players())+
      select('Strength','strength',entry?.strength,options(strengths))+
      field('Line combination (shift)','line',entry?.line,'text','maxlength="100"')+
      field('Details or note attribution','detail',entry?.detail,'text','maxlength="300"'),d=>{
        if(d.type==='Goal for') {
          const involved=[d.player,d.assist,d.assist2].filter(Boolean);
          if(new Set(involved).size!==involved.length) throw new Error('Choose distinct players for scorer and assists.');
        } else d.assist=d.assist2='';
        const changes={...d,period:+d.period};
        if(entry) Object.assign(entry,changes);
        else g.events.push({...changes,id:uid()});
        if(g.official) g.official.verified=false;
        if(g.status==='Scheduled') g.status='In progress';
      });
  }
  if(action==='official' && g && !offline) {
    const [gf,ga]=score(g), {pp,pk}=opportunities(g);
    editor('Verify official totals',
      field('Goals for','gf',gf,'number','required min="0" max="250"')+
      field('Goals against','ga',ga,'number','required min="0" max="250"')+
      field('Power play opportunities','pp',g.official?.pp??pp,'number','required min="0" max="250"')+
      field('Penalty kill opportunities','pk',g.official?.pk??pk,'number','required min="0" max="250"'),
      d=>{
        (g.officialHistory ||= []).push({previous:g.official || null,verifiedAt:new Date().toISOString()});
        g.official={gf:+d.gf,ga:+d.ga,pp:+d.pp,pk:+d.pk,verified:true};
      });
  }
  if(action==='source' && g) editor('Attach original score sheet',
    field('Image or PDF','file','','file','required accept="image/png,image/jpeg,image/webp,application/pdf"')+
    '<label class="field">Review transcription<textarea name="text" maxlength="20000"></textarea></label>'+
    '<button type="button" data-action="ocr">Read score sheet</button><p id="ocr-feedback" role="status"></p>',async d=>{
      const file=d.file;
      if(!['image/png','image/jpeg','image/webp','application/pdf'].includes(file.type)||file.size>5_000_000) throw new Error('Use a PNG, JPEG, WebP, or PDF up to 5 MB.');
      const url=await readFile(file);
      (g.sources ||= []).push({name:file.name,url,text:d.text,addedAt:new Date().toISOString()});
    });
  if(action==='ocr') {
    const file=$('fields').querySelector('[name="file"]').files[0];
    const feedback=$('ocr-feedback');
    if(!file||file.size>5_000_000) {feedback.textContent='Choose an image or PDF up to 5 MB.';return;}
    b.disabled=true;$('submit').disabled=true;feedback.textContent='Reading score sheet…';
    readFile(file).then(url=>api('ocr','POST',{url})).then(result=>{
      const text=$('fields').querySelector('textarea');
      if(text) text.value=result.text;
      feedback.textContent='Review and correct the transcription before saving.';
    }).catch(error=>feedback.textContent=error.message).finally(()=>{b.disabled=false;$('submit').disabled=false;});
  }
  if(action==='print' && g) printGame(g,sub==='blank');
  if(action==='report') printReport(id,sub);
});
$('editor').addEventListener('submit',async e=>{
  e.preventDefault();
  if(busy) return;
  busy=true;
  $('submit').disabled=true;
  $('form-error').textContent='';
  const prior=structuredClone(workspace);
  try {
    const nextTeam=await saveForm(Object.fromEntries(new FormData(e.target)));
    if(externalForm) await fetchAdmin();
    else await storeWorkspace();
    if(typeof nextTeam==='string') {selection=nextTeam;location.hash='overview';}
    $('dialog').close();
    render();
  } catch(error) {
    workspace=prior;
    if([401,403].includes(error.status)&&!externalForm) {
      const current=await api('session').catch(()=>null);
      if(!current||current.status!=='approved') {
        $('dialog').close();await forget();accessView();return;
      }
    }
    const trigger=$('dialog').dataset.trigger;
    if(trigger) {
      const values=[...e.target.elements].filter(f=>f.name&&f.type!=='file').map(f=>[f.name,f.value]);
      $('dialog').close();
      document.querySelector(`[data-action="${CSS.escape(trigger)}"]`)?.click();
      for(const [name,value] of values) if(e.target.elements[name]) e.target.elements[name].value=value;
    }
    $('form-error').textContent=error.message;
  } finally {busy=false;$('submit').disabled=false;}
});
document.addEventListener('click',e=>{
  const trigger=e.target.closest('[data-action]');
  if(trigger && $('dialog').open && !trigger.closest('dialog')) $('dialog').dataset.trigger=trigger.dataset.action;
});
$('team').addEventListener('change',e=>{
  selection=e.target.value;
  if(location.hash.startsWith('#game/')) location.hash='games';
  render();
});
window.addEventListener('hashchange',()=>{
  render();
  if(location.hash==='#organization'&&workspace) fetchAdmin();
});
window.addEventListener('online',refresh);
window.addEventListener('offline',()=>{offline=true;render();});
window.addEventListener('focus',()=>{if(!$('dialog').open) refresh();});
setInterval(()=>{if(offline&&navigator.onLine&&!$('dialog').open) refresh();},15000);
setInterval(()=>{
  if(offline && workspace?.session.offlineUntil<=Date.now()) {
    $('dialog').close();workspace=null;accessView('Reconnect to renew offline access.');
  }
},60000);
if('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(()=>{});
await refresh();
