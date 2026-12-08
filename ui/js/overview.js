"use strict";
/* Overview page: live state polling and the cards (status, checks, setup, cabinet, device health). (one of the dashboard modules; classic script, loaded in the order given in dashboard.html) */
/* ---------- live state ---------- */
const HIST={cpu:[],temp:[],mem:[],load:[],fps:[],wifi:[],ct:[],ch:[]};let failures=0,lastOk=0,lastTitle=null;
async function poll(){
 try{const wasOff=failures>0;S=await api('/api/state');failures=0;lastOk=Date.now();$('conn').className='pill';$('conn').lastChild.textContent=S.demo?'Live (demo)':'Live';$('offline').classList.add('hidden');if(wasOff)announce('Back online.');pageOK('overview');render();}
 catch(e){failures++;$('conn').className='pill off';$('conn').lastChild.textContent='Offline';$('offline').classList.remove('hidden');$('offtext').textContent='Offline: cannot reach the monitor. '+(lastOk?'Showing data from '+new Date(lastOk).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'})+'.':'No data has loaded yet.');if(failures===1)announce('Dashboard offline. Cannot reach the monitor.');
  renderFleet();$('hero').className='card hero critical';$('htitle').textContent='Dashboard offline';$('hdetail').textContent='Cannot reach the monitor. It may be restarting, switched off, or the network is down.';
  $('hhelp').textContent=failures>3?'On the Pi, check:  systemctl status aed-monitor':'';}
 setTimeout(poll,document.hidden?15000:PREF.refresh*1000);}
function push(k,v){if(v==null)return;const a=HIST[k];a.push(v);if(a.length>90)a.shift()}
function setKpi(id,val,sub,lvl,spark){let el=$('k-'+id);if(!el)return;el.className='kpi '+(lvl||'');el.querySelector('.kv').textContent=val;el.querySelector('.ks').textContent=sub||'';{const lv=el.querySelector('.klv');lv.textContent=lvl==='critical'?'Problem':lvl==='warning'?'Check':'OK';lv.classList.toggle('sr',!(lvl==='critical'||lvl==='warning'))}
 if(spark&&HIST[spark])drawSpark(el.querySelector('canvas'),HIST[spark],lvl)}
const KPIS=[['last','zap','Last flash'],['period','clock','Flash period'],['fpm','activity','Flashes / min'],['cam','video','Camera'],['cpu','cpu','CPU'],['mem','layers','Memory'],['temp','temp','Pi temperature'],['wifi','wifi','Wi-Fi signal'],['disk','disk','Storage'],['sound','mic','Sound'],['alerts','bell','Alerts'],['up','activity','Monitor running']];
$('kpis').innerHTML=KPIS.map(k=>'<div class="kpi" id="k-'+k[0]+'"><div class="kt">'+ico(k[1],15)+k[2]+'<span class="klv sr"></span></div><div class="kv">-</div><div class="ks"></div><canvas></canvas></div>').join('');
const thr=(v,w,c)=>v==null?'':v>=c?'critical':v>=w?'warning':'ok';
function render(){
 const sy=S.sys||{},sd=S.system||{};
 $('site').textContent=S.site.name;$('cabsw').title=S.site.name+(S.site.location?' · '+S.site.location:'');$('ver').textContent='Version '+S.version;renderFleet();
 $('hero').className='card hero '+S.level;$('lampic').innerHTML='<svg viewBox="0 0 24 24">'+ICONS[{ok:'check',warning:'alert',critical:'alert',info:'activity'}[S.level]]+'</svg>';
 $('htitle').textContent=S.title;$('hdetail').textContent=S.detail;$('hsub').textContent=(S.level==='ok'&&S.last_flash?'Verified '+dur(S.last_flash.ago)+' ago · ':'')+'in this status since '+tm(S.since)+' ('+dur(S.for)+')';$('hhelp').textContent=S.help||'';
 $('h-r24').textContent=pct(S.ready_24h);$('h-r7').textContent=pct(S.ready_7d);
 $('pending').innerHTML=S.pending?'Changing to <b>'+esc(S.pending.title)+'</b> in a few seconds (confirming for '+S.pending.for+' s)...':'';
 document.title=(S.level==='critical'?'⚠ ':'')+S.title+' - AED Monitor';
 if(lastTitle!==null&&lastTitle!==S.title)announce('Status changed: '+S.title+'. '+S.detail);lastTitle=S.title;
 // dashboard timer
 const d=S.dashboard;$('dtimer').classList.toggle('hidden',!(d&&d.minutes_left!=null));if(d&&d.minutes_left!=null)$('dtext').textContent='Dashboard switches off in '+d.minutes_left+' min';
 // notices
 $('notices').innerHTML=S.notices.filter(n=>n.key!=='noalert').map(n=>'<div class="notice '+esc(n.level)+'">'+ico(n.level==='critical'?'xc':'alert',20)+'<div class="t"><b>'+esc(n.title)+'</b>'+esc(n.detail)+'</div>'+
  (n.key==='view'?'<button class="btn sm" data-rebase>View is fine</button>':'')+(n.key==='noalert'?'<button class="btn sm" data-go="settings">Set up</button>':'')+(n.key==='camstuck'?'<button class="btn sm" id="n-rs">Restart monitor</button>':'')+'</div>').join('');
 // tiles
 push('cpu',sy.cpu);push('temp',sy.temp);push('mem',sy.mem&&sy.mem.used_pct);push('load',sy.load&&sy.load[0]);push('fps',S.fps);push('wifi',sy.wifi_dbm);
 setKpi('last',S.last_flash?({G:'Green',R:'Red',U:'Unclear'}[S.last_flash.colour]):'none yet',S.last_flash?dur(S.last_flash.ago)+' ago · '+S.last_flash.ms+' ms long':'no flash seen yet',S.last_flash&&S.last_flash.colour==='R'?'warning':'');
 setKpi('period',S.period?S.period+' s':'-','normal: '+(CFG?CFG.detection.period_min+'-'+CFG.detection.period_max+' s':'2-10 s'),S.period&&CFG&&(S.period<CFG.detection.period_min||S.period>CFG.detection.period_max)?'warning':'');
 setKpi('fpm',S.flashes_min.G+' / '+S.flashes_min.R,'green / red flashes, last 60 s');
 const noPic=S.frame_age==null||S.frame_age>15;
 setKpi('cam',noPic?'No picture':S.fps+' fps',noPic?'check the camera':(sd.dropped?sd.dropped+' frames dropped/min':'asked for '+S.target_fps+' fps'),noPic?'critical':(sd.dropped>S.target_fps*6?'warning':'ok'),'fps');
 setKpi('cpu',sy.cpu==null?'-':sy.cpu+' %',sy.load?'load '+sy.load[0]+' · monitor '+(sy.mon&&sy.mon.cpu!=null?sy.mon.cpu+' %':'-'):'',thr(sy.cpu,70,90),'cpu');
 setKpi('mem',sy.mem?sy.mem.used_pct+' %':'-',sy.mem?sy.mem.avail_mb+' MB free'+(sy.mem.swap_used_mb>50?' · swap '+sy.mem.swap_used_mb+' MB':''):'',sy.mem?(sy.mem.avail_mb<30?'critical':sy.mem.avail_mb<60?'warning':'ok'):'','mem');
 setKpi('temp',sy.temp==null?'-':sy.temp+' °C',sd.throttled&1?'UNDER-VOLTAGE now':(sd.throttled&0x10000?'under-voltage earlier':'power OK'),sd.throttled&1?'critical':thr(sy.temp,70,80)||(sd.throttled&0x10000?'warning':''),'temp');
 const w=sy.wifi_dbm;setKpi('wifi',w==null?'-':w+' dBm',w==null?'':w>-55?'excellent':w>-67?'good':w>-75?'fair':'weak',w==null?'':w<-80?'critical':w<-70?'warning':'ok','wifi');
 setKpi('disk',sd.disk_free_mb==null?'-':(sd.disk_free_mb/1024).toFixed(1)+' GB free','',sd.disk_free_mb!=null&&sd.disk_free_mb<2048?'warning':'');
 setKpi('sound',S.audio.enabled?S.audio.beeps+' beeps':'Off',S.audio.enabled?'level '+S.audio.rms+(S.audio.tone?' · '+S.audio.tone[0]+' Hz':''):'switch on in Settings');window.AUD=S.audio.enabled?'level '+S.audio.rms:'off';
 const ar=S.alerts.results[0];setKpi('alerts',S.alerts.channels.length?S.alerts.channels.join(', '):'Not set',ar?(ar.ok?'last: ':'LAST FAILED: ')+ar.channel+' '+new Date(ar.ts*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}):'',S.alerts.channels.length?(ar&&!ar.ok?'critical':'ok'):'warning');
 setKpi('up',dur(S.uptime),'version '+S.version);
 // controls
 $('t-zoom').textContent=S.zoomed?'Zoom out':'Zoom in';$('b-find').disabled=!!S.finding||!!edit;
 $('vmsg').style.display=live&&noPic?'flex':'none';
 if(!edit)$('hint').textContent=S.finding?'Searching for the light... '+S.finding+' s. Keep the camera still.':(S.find_result||(S.roi?'The box shows where the status light is watched.':'Press Adjust box and drag around the AED status light, or press Auto-find light.'));
 renderClimate();renderChecks();renderSetup();renderCab();devSummary();renderSummary();renderCam();renderForecast();
 if(tab==='cabinets')renderCabinets();if(tab==='calls')callLive();
 if(tab==='overview'){drawOverlay();drawStrip()}}
$('notices').onclick=async e=>{if(e.target.dataset.rebase!==undefined){await api('/api/rebase',{});toast('OK. The current view is now the reference.')}
 if(e.target.id==='n-rs')restartMonitor()};
/* ---------- readiness-first overview ---------- */
let BEEPS=[];
const WORD={ok:'OK',warning:'Check',critical:'Problem',info:'Starting'};
function chkCard(title,lvl,badge,val,sub,extra){return'<div class="card chk '+lvl+'"><div class="ch"><span>'+title+'</span><span class="cb '+lvl+'">'+esc(badge)+'</span></div><div class="cv">'+val+'</div><div class="cs">'+sub+'</div>'+(extra||'')+'</div>'}
const worst=a=>a.includes('critical')?'critical':a.includes('warning')?'warning':a.includes('ok')?'ok':'none';
function daysTxt(d){return d<0?'expired '+(-d)+' d ago':d===0?'expires today':'in '+d+' days'}
function renderChecks(){if(!S)return;const sy=S.sys||{},sd=S.system||{},ex=S.expiry||{},lf=S.last_flash;
 const c1=chkCard('AED status light',S.level,WORD[S.level]||'',lf?({G:'Green flash',R:'Red flash',U:'Colour unclear'}[lf.colour]):'No flash yet',lf?'Last flash '+dur(lf.ago)+' ago'+(S.period?' · every '+S.period+' s':''):'Waiting for the status light');
 let c2;if(!S.audio.enabled)c2=chkCard('Beeps','info','Off','Microphone off','Switch it on in Settings','<button class="btn sm" data-set="sound">Sound settings</button>');
 else{const last=BEEPS[0],n24=BEEPS.filter(x=>x.ts>S.now-86400).length,cap=BEEPS.length>=200&&n24>=200,now=last&&S.now-last.ts<120;
  c2=chkCard('Beeps',now?'warning':'ok',now?'Beeping':'Quiet',last?'Last beep '+dur(S.now-last.ts)+' ago':'No beeps heard',(S.audio.window?'Last chirp window: '+S.audio.window.count+' of '+S.audio.window.of+' caught · ':'')+(cap?'200+':n24)+' in the last 24 h')}
 const p=ex.pads||{},b=ex.battery||{};let c3;
 if(p.days==null&&b.days==null)c3=chkCard('Pads & battery','none','Not set','Enter the dates','You get a reminder before they expire.','<button class="btn sm" data-set="site">Enter dates</button>');
 else{const items=[['Pads',p],['Battery',b]].filter(x=>x[1].days!=null).sort((x,y)=>x[1].days-y[1].days),n=items[0],o=items[1];
  c3=chkCard('Pads & battery',worst(items.map(x=>x[1].level)),n[1].days<=0?'Expired':n[1].days+' days',n[0]+' '+daysTxt(n[1].days),o?o[0]+' '+daysTxt(o[1].days):(p.days==null?'Battery date only':'Pad date not set'))}
 const uv=sd.throttled&1,uv2=sd.throttled&0x10000,hot=sy.temp!=null&&sy.temp>=80,dr=S.door||{};
 let cl=uv||hot?'critical':uv2||(sy.temp!=null&&sy.temp>=70)?'warning':'ok',cb=uv||hot?'Problem':uv2?'Check':'OK',cv=uv?'Power problem':'Power OK';
 const cn=(S.notices||[]).filter(n=>/^climate(temp|hum|dew)$/.test(n.key));
 if(cn.length&&cl!=='critical'){const crit=cn.some(n=>n.level==='critical');cl=crit?'critical':'warning';cb=crit?'Problem':'Check';cv=cn[0].title}
 const hm=t=>dtf(t,{hour:'2-digit',minute:'2-digit'}),openLong=(S.notices||[]).some(n=>n.key==='dooropen');
 let doorTxt='door sensor not set up';
 if(dr.enabled){if(dr.state==='open'){doorTxt='door OPEN since '+hm(dr.since)+(dr.open_for>=60?' ('+dur(dr.open_for)+')':'');if(cl==='ok'){cl=openLong?'warning':'info';cb=openLong?'Check':'Open';cv=openLong?'Door left open':'Door open'}}
  else if(dr.state==='closed')doorTxt='door closed'+(dr.last_open?' · last opened '+hm(dr.last_open):'');else doorTxt='door sensor starting'}
 const c4=chkCard('Cabinet',cl,cb,cv,(S.climate&&S.climate.enabled&&S.climate.t!=null?S.climate.t.toFixed(1)+' °C · '+Math.round(S.climate.h)+' % · ':(sy.temp!=null?'Pi '+sy.temp+' °C · ':''))+(sy.wifi_dbm!=null?'Wi-Fi '+sy.wifi_dbm+' dBm · ':'')+doorTxt);
 $('checks').innerHTML=c1+c2+c3+c4}
const CLIMK=[['ct','temp','Temperature'],['ch','drop','Humidity'],['cdew','info','Dew point'],['crng','activity','Last 24 hours']];
$('climkpis').innerHTML=CLIMK.map(k=>'<div class="kpi" id="k-'+k[0]+'"><div class="kt">'+ico(k[1],15)+k[2]+'<span class="klv sr"></span></div><div class="kv">-</div><div class="ks"></div><canvas></canvas></div>').join('');
function renderClimate(){const c=S&&S.climate;if(!c)return;const on=c.enabled;$('climkpis').classList.toggle('hidden',!on);$('clim-off').classList.toggle('hidden',on);
 if(!on){$('clim-state').innerHTML='';$('clim-state').className='pill';$('clim-off').innerHTML='The temperature and humidity sensor is not set up. Fit the sensor, then switch it on in <button class="btn sm" data-set="climate">Climate sensor settings</button>.';return}
 const L=c.limits||{};let lt='',lh='';
 if(c.t!=null){lt=c.t>=L.temp_high_crit||c.t<=L.temp_low_crit?'critical':c.t>=L.temp_high_warn||c.t<=L.temp_low_warn?'warning':'ok';lh=c.h>=L.hum_high_crit?'critical':c.h>=L.hum_high_warn?'warning':'ok'}
 const dl=c.dew!=null&&c.t!=null&&c.t-c.dew<=2?'warning':c.dew!=null?'ok':'';
 const w=worst([lt,lh,dl].filter(Boolean)),stale=c.age!=null&&c.age>180,err=c.t==null||stale;
 const st=$('clim-state');st.className='pill';st.innerHTML='<i style="background:var(--'+(err?'warning':w==='critical'?'critical':w==='warning'?'warning':'ok')+')"></i>'+(c.t==null?(c.error?'Sensor problem':'Starting'):stale?'No recent reading':w==='critical'?'Out of range':w==='warning'?'Check':'In range');
 push('ct',c.t);push('ch',c.h);
 const none=c.error?'sensor problem':'waiting';
 setKpi('ct',c.t==null?'-':c.t.toFixed(1)+' °C',c.t==null?none:'allowed '+L.temp_low_crit+' to '+L.temp_high_crit+' °C',stale?'warning':lt,'ct');
 setKpi('ch',c.h==null?'-':Math.round(c.h)+' %',c.h==null?none:'limit '+L.hum_high_crit+' %',stale?'warning':lh,'ch');
 setKpi('cdew',c.dew==null?'-':c.dew.toFixed(1)+' °C',c.dew==null?'':(c.t-c.dew<=2?'condensation risk':(c.t-c.dew).toFixed(1)+' °C below the air'),dl);
 setKpi('crng',c.min24==null?'-':c.min24.toFixed(1)+' to '+c.max24.toFixed(1)+' °C','lowest and highest');
 if(c.error&&c.t==null)$('clim-off').classList.remove('hidden'),$('clim-off').textContent=c.error;else if(c.error&&stale)$('clim-off').classList.remove('hidden'),$('clim-off').textContent=c.error}
function renderSetup(){if(!S)return;const ex=S.expiry||{},st=S.site||{};
 const items=[[S.zoll?'Camera taught the ZOLL window':'Status light found',S.zoll?!!S.zoll.taught:!!S.roi,'camera',S.zoll?'Run zolltrain.py on the Pi':'Find the light'],['Alerts set up',S.alerts.channels.length>0,'channels','Set up alerts'],['Cabinet details entered',!!(st.location&&st.aed_model),'site','Enter details'],
  ['Pad and battery dates entered',!!((ex.pads||{}).date&&(ex.battery||{}).date),'site','Enter dates'],['Microphone listening for beeps',!!S.audio.enabled,'sound','Sound settings']];
 const n=items.filter(x=>x[1]).length;$('setup').classList.toggle('hidden',n===items.length);if(n===items.length)return;
 $('setup').innerHTML='<h2>Finish setting up this cabinet · '+n+' of '+items.length+' done</h2><div class="pbar"><i style="width:'+(n/items.length*100)+'%"></i></div><ul class="todo">'+
  items.map(x=>'<li class="'+(x[1]?'done':'')+'"><span class="tick"></span>'+esc(x[0])+(x[1]?'':'<button class="btn sm" data-set="'+x[2]+'">'+x[3]+'</button>')+'</li>').join('')+'</ul>'}
function renderCab(){if(!S)return;const st=S.site||{};
 const rows=[['Name',st.name],['Location',st.location],['AED',st.aed_model],['Serial',st.aed_serial],['Installed',st.installed],['Last service',st.last_service],['Service contact',st.contact]].filter(r=>r[1]);
 $('cab').innerHTML=rows.map(r=>'<span>'+r[0]+'</span><b>'+esc(r[1])+'</b>').join('')+(rows.length<3?'<span></span><b class="muted" style="font-weight:400">Add the location, AED model and service details in Settings, so everyone knows which cabinet this is.</b>':'')}
function devSummary(){if(!S)return;const sy=S.sys||{},ks=[...document.querySelectorAll('#kpis .kpi')].filter(k=>k.id!=='k-alerts').map(k=>k.classList.contains('critical')?'critical':k.classList.contains('warning')?'warning':'ok'),w=worst(ks);
 const st=$('dh-state');st.className='pill';st.style.cssText='';st.innerHTML='<i style="background:var(--'+(w==='critical'?'critical':w==='warning'?'warning':'ok')+')"></i>'+(w==='critical'?'Problem':w==='warning'?'Needs a look':'All systems healthy');
 $('dh-fps').textContent=(S.fps||0)+' fps';$('dh-cpu').textContent='CPU '+(sy.cpu==null?'-':sy.cpu+' %');$('dh-temp').textContent=sy.temp==null?'Temp -':sy.temp+' °C';$('dh-net').textContent=sy.wifi_dbm!=null?'Wi-Fi '+sy.wifi_dbm+' dBm':'Wired / no Wi-Fi'}
document.addEventListener('click',e=>{const g=e.target.closest('[data-set]');if(g){secId=g.dataset.set;showTab('settings')}});

/* ---------- summary strip and camera status card ---------- */
const CAMK=[['cs','video','Speed'],['cm','activity','Last 5 min'],['ca','clock','Newest picture'],['cr','crop','Picture size'],['cd','alert','Frames dropped'],['cx','refresh','Camera restarts']];
$('camkpis').innerHTML=CAMK.map(k=>'<div class="kpi" id="k-'+k[0]+'"><div class="kt">'+ico(k[1],15)+k[2]+'<span class="klv sr"></span></div><div class="kv">-</div><div class="ks"></div><canvas></canvas></div>').join('');
function renderCam(){const c=S&&S.camera;if(!c)return;const sd=S.system||{};
 const noPic=S.frame_age==null||S.frame_age>15,slow=c.fps<c.target_fps*0.8,lvl=noPic?'critical':slow?'warning':'ok';
 $('cam-state').innerHTML='<i style="background:var(--'+(lvl==='ok'?'ok':lvl)+')"></i>'+(noPic?'No picture':slow?'Running slow':'Running well');
 setKpi('cs',noPic?'No picture':c.fps+' fps','asked for '+c.target_fps+' fps',lvl,'fps');
 setKpi('cm',c.fps_avg==null?'-':c.fps_avg+' fps',c.fps_min==null?'':'lowest '+c.fps_min+' fps',c.fps_min!=null&&c.fps_min<c.target_fps*0.6?'warning':'');
 setKpi('ca',S.frame_age==null?'-':S.frame_age+' s','since the picture last changed',noPic?'critical':S.frame_age>5?'warning':'ok');
 setKpi('cr',c.width&&c.height?c.width+' x '+c.height:'-',c.format+(S.zoomed?' · zoomed in':'')+(c.flip?' · flipped':'')+(c.shutter?' · shutter '+c.shutter:''));
 setKpi('cd',String(c.dropped),'since start · '+(sd.dropped||0)+' in the last minute',sd.dropped>c.target_fps*6?'warning':'');
 setKpi('cx',String(Math.max(c.starts-1,0)),c.started?'last start '+dur(S.now-c.started)+' ago':'',c.starts-1>=3?'warning':'')}
function renderSummary(){if(!S)return;const ex=S.expiry||{},ar=S.alerts.results[0],n=S.net||{},ts=n.tailscale;
 const chip=(l,v,lvl)=>'<div class="sumchip '+(lvl||'')+'"><span>'+esc(l)+'</span><b>'+esc(v)+'</b></div>';
 const exp=(l,x)=>chip(l,!x||x.days==null?'not set':daysTxt(x.days),!x||x.level==='none'?'':x.level);
 $('sumbar').innerHTML=chip('Status',S.title,S.level)+chip('Running for',dur(S.uptime))+
  chip('Last flash',S.last_flash?dur(S.last_flash.ago)+' ago':'none yet',S.last_flash?'ok':'warning')+
  chip('Last alert',ar?(ar.ok?'':'FAILED ')+ar.channel+' '+new Date(ar.ts*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}):'none sent',ar&&!ar.ok?'critical':'')+
  exp('Pads',ex.pads)+exp('Battery',ex.battery)+
  chip('Remote access',ts?(ts.online?'Tailscale '+ts.ip:'Tailscale offline'):'Tailscale not set',ts?(ts.online?'ok':'warning'):'warning')+
  (n.host?chip('Device',n.host):'')}

/* ---------- what to expect next ---------- */
function eta(s){return s>=0?'in '+dur(s):dur(-s)+' late'}
function clock(sec){return new Date((S.now+sec)*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'})}
function renderForecast(){const f=S&&S.forecast;if(!f)return;
 const chip=(l,v,sub,lvl)=>'<div class="sumchip '+(lvl||'')+'"><span>'+esc(l)+'</span><b>'+esc(v)+'</b><small>'+esc(sub||'')+'</small></div>',c=[];
 const fl=f.flash;
 c.push(fl?chip('Next status flash',fl.overdue?'Missing':eta(fl.eta),fl.overdue?'last seen '+dur(fl.late)+' ago':'about every '+fl.period+' s',fl.overdue?'critical':'ok'):chip('Next status flash','Learning','needs a few flashes'));
 const b=f.beep;
 if(!b)c.push(chip('Next AED chirp','Sound is off','turn on in Settings, Sound','info'));
 else if(b.kind==='quiet')c.push(chip('Next AED chirp','None expected','the AED reports ready','ok'));
 else if(b.kind==='none_yet')c.push(chip('Next AED chirp','Learning','waiting for the first chirp','info'));
 else if(b.kind==='chirp')c.push(chip('Next AED chirp',eta(b.eta),b.count+' of '+b.of+' heard, one every '+b.step+' s','warning'));
 else c.push(chip('Next chirp burst',b.overdue?'Overdue by '+dur(-b.eta):eta(b.eta),(b.eta>0?'about '+clock(b.eta)+' · ':'')+'every '+dur(b.interval)+(b.basis==='typical'?' (typical)':' (measured)'),b.overdue?'critical':'warning'));
 const hb=f.heartbeat;c.push(hb?chip('Next daily check message',eta(hb.eta),'around '+String(hb.hour).padStart(2,'0')+':00','info'):chip('Next daily check message','Off','set in Alert rules'));
 $('fcbar').innerHTML=c.join('');$('fc-basis').textContent='estimates'}

/* ---------- fleet chips, cabinet switcher dot, menu badge ---------- */
function fleetState(){if(failures>0||!S)return'offline';return S.level==='ok'?'ready':(S.level==='info'?'starting':'attention')}
function renderFleet(){const f=fleetState(),n={ready:+(f==='ready'),attention:+(f==='attention'),offline:+(f==='offline')};
 $('f-ready').firstChild.textContent=n.ready;$('f-att').firstChild.textContent=n.attention;$('f-off').firstChild.textContent=n.offline;
 const lv=f==='offline'?'critical':S?S.level:'info';$('cabdot').className='sdot '+lv;
 const nb=$('nb-overview'),bad=f==='attention'||f==='offline';nb.hidden=!bad;nb.className='nbadge '+(f==='offline'||(S&&S.level==='critical')?'critical':'warning');nb.innerHTML=bad?'<span class="sr">needs attention</span>':''}
