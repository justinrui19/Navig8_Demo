import React,{useEffect,useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {AnimatePresence,motion,useReducedMotion} from 'motion/react';
import {Aperture,ArrowUpRight,Check,ChevronRight,Circle,Focus,Layers,Maximize2,Radio,Settings2,ShieldCheck,Video,X,Usb,Play,Square,Camera,MoveUpRight} from 'lucide-react';
import type {Channel,Detection,HapticOutput,Hello,MotorStatus,Presentation,State} from './types';
import './style.css';
import {Calibration} from './Calibration';
import {Checkerboard,Board} from './Patterns';
import {projectCorridor} from './corridor';
import {Sessions} from './Sessions';
import {PlaybackControls,type PlaybackState} from './Playback';

const empty:Channel={strength:0,on_ms:0,off_ms:0,pulses:0,track_id:0,pattern:'off',reason:'',band:'none',anchor_pts_us:0,expires_pts_us:0};
function title(s:string){if(s==='pole_bollard')return 'Pole / bollard';return s.replaceAll('_',' ').replace(/^./,x=>x.toUpperCase());}
// Recordings made before motor output was added have no status, so they stay labelled as simulation.
function motorSummary(output?:HapticOutput){
 if(!output?.enabled)return 'Haptic simulation';
 if(output.left?.state==='starting'||output.right?.state==='starting')return 'Motors starting';
 const faults=(['left','right'] as const).filter(side=>output[side]?.state!=='ready');
 return !faults.length?'Motors on':faults.length===2?'Check motors':`Check ${faults[0]} motor`;
}
function motorDetail(motor?:MotorStatus){return !motor?'Not reported':motor.error||(motor.state==='ready'?'Driving':'Starting');}
async function api(path:string,body?:unknown){const r=await fetch('/api/'+path,{method:body?'POST':'GET',headers:body?{'Content-Type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined});const data=await r.json();if(!r.ok)throw Error(data.detail||'Request failed');return data;}
function Logo(){return <svg width="33" height="33" viewBox="0 0 40 40" fill="none" aria-hidden="true"><rect width="40" height="40" rx="12" fill="#1d1d1f"/><path d="M12 28V13l16 14V12" stroke="white" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round"/><circle cx="28" cy="12" r="3" fill="#92b9ff"/></svg>;}
function Motor({side,channel,pts,available,paused=false,rate=1}:{side:'left'|'right';channel:Channel;pts:number;available:boolean;paused?:boolean;rate?:number}){
 const ref=useRef<HTMLDivElement>(null);const reduced=useReducedMotion();
 useEffect(()=>{let raf=0;const start=performance.now();function paint(){const t=Math.max(0,(pts-channel.anchor_pts_us)/1000+(paused?0:(performance.now()-start)*rate)),period=channel.on_ms+channel.off_ms;const active=available&&channel.strength>0&&(channel.pattern==='double'?t<390&&(t<120||t>=270):period>0&&t%period<channel.on_ms);ref.current?.style.setProperty('--pulse',active&&!reduced&&!paused?'1':'0');ref.current?.style.setProperty('--phase',String(period?t%period/period:0));if(!paused)raf=requestAnimationFrame(paint);}paint();return()=>cancelAnimationFrame(raf);},[channel,pts,available,reduced,paused,rate]);
 const intensity=available?Math.round(channel.strength*100):0;
 const bars=Array.from({length:48},(_,i)=>{const t=i/24*1000,period=channel.on_ms+channel.off_ms;const on=period>0&&(channel.pattern==='double'?t<120||t>=270&&t<390:t%period<channel.on_ms);return <line key={i} x1={i*3+2} x2={i*3+2} y1={on?22-intensity*.14:21} y2={on?22+intensity*.14:23}/>;});
 return <section className={'motor '+(intensity>=85?'urgent':intensity?'active':'')} ref={ref} aria-label={`${side} vibration`}>
  <div className="motor-top"><span className="eyebrow">{side} channel</span><span className={'status-dot '+(available?'':'gray')}/></div>
  <div className="motor-art"><div className="ripple r3"/><div className="ripple r2"/><div className="ripple r1"/><div className="motor-core"><div className="motor-slots"><i/><i/><i/></div><span>{side==='left'?'L':'R'}</span></div></div>
  <div className="motor-value">{intensity}<span>%</span></div><div className="motor-caption">{!available?'Awaiting perception':intensity?'Requested intensity':'No active warning'}</div>
  <div className="level-meter">{Array.from({length:10},(_,i)=><i key={i} className={i<intensity/10?'filled':''}/>)}</div>
  <div className="waveform"><svg viewBox="0 0 146 44" aria-label="Two-second pulse pattern">{bars}</svg>{intensity>0&&<span className="waveform-cursor"/>}</div>
  <div className="motor-reason">{intensity?<><span className="reason-dot"/>{title(channel.reason)}<small>{channel.band==='unknown'?'Range unavailable':channel.band==='near'&&channel.range_available===false?'Near · range unavailable':title(channel.band)}</small></>:<><span className="reason-dot quiet"/>Quiet<small>Hazard location, not a turn</small></>}</div>
 </section>;
}
function App(){
 const video=useRef<HTMLCanvasElement>(null),worker=useRef<Worker|null>(null),states=useRef<State[]>([]),stage=useRef<HTMLDivElement>(null),experience=useRef<HTMLDivElement>(null),snapshotResolve=useRef<((b:Blob)=>void)|null>(null);
 const [hello,setHello]=useState<Hello|null>(null),[connected,setConnected]=useState(false),[message,setMessage]=useState('Connect your Luckfox to begin.'),[state,setState]=useState<State|null>(null),[presentation,setPresentation]=useState<Presentation|null>(null),[fresh,setFresh]=useState(false),[drawer,setDrawer]=useState(''),[error,setError]=useState(''),[recording,setRecording]=useState<string|null>(null),[mode,setMode]=useState('live'),[assetsOpen,setAssetsOpen]=useState(false),[starting,setStarting]=useState(false),[recordings,setRecordings]=useState<any[]>([]),[now,setNow]=useState(performance.now()),[corridor,setCorridor]=useState(true),[snapshot,setSnapshot]=useState<string>('');
 const [stats,setStats]=useState<Record<string,number>>({}),[patternVisible,setPatternVisible]=useState(false),[presenting,setPresenting]=useState(false);
 const [playback,setPlayback]=useState<PlaybackState|null>(null),pausedReplay=useRef(false);
 const [connectionPaused,setConnectionPaused]=useState(true);
 const [exportJob,setExportJob]=useState<any>(null);
 useEffect(()=>{if(exportJob?.state!=='running')return;const timer=setInterval(()=>api('export/job').then(setExportJob).catch(e=>setError(String(e))),600);return()=>clearInterval(timer);},[exportJob?.state]);
 const lastFrame=useRef(0),lastState=useRef(0),helloIdentity=useRef(''),sourceKind=useRef('live');const reduced=useReducedMotion();
 useEffect(()=>{const query=new URLSearchParams(location.search),requested=query.get('session');const start=Number(query.get('t'));if(requested)api('source',{mode:'recording',asset_id:requested}).then(()=>start>0?api('playback',{action:'seek',position_s:start}):undefined).catch(e=>setError(String(e)));if(query.has('library'))setDrawer('recordings');},[]);
 useEffect(()=>{
  const w=new Worker(new URL('./video.worker.ts',import.meta.url),{type:'module'});worker.current=w;
  const canvas=video.current!.transferControlToOffscreen();w.postMessage({type:'init',canvas,url:`${location.protocol==='https:'?'wss':'ws'}://${location.host}/ws/session`},[canvas]);
  const ro=new ResizeObserver(entries=>{const r=entries[0].contentRect;w.postMessage({type:'resize',width:Math.round(r.width*devicePixelRatio),height:Math.round(r.height*devicePixelRatio)});});ro.observe(stage.current!);
  w.onmessage=event=>{const m=event.data;
   if(m.type==='message'){const h=m.header;if(h.kind==='hello'){const identity=[h.session_id,h.model?.sha256,h.model?.id,h.calibration?.id,h.ranging_mode].join('/');setHello(h);if(identity!==helloIdentity.current)states.current=[];helloIdentity.current=identity;}if(h.kind==='bridge'){setConnected(h.connected);setMessage(h.message);if(!h.connected&&sourceKind.current!=='recording'){setFresh(false);setState(null);}}if(h.kind==='state'){states.current.push(h);if(states.current.length>80)states.current.shift();lastState.current=performance.now();}if(h.kind==='source_changed'){setMode(h.mode);sourceKind.current=h.mode;states.current=[];setState(null);if(h.mode!=='recording'){setPlayback(null);pausedReplay.current=false;}}if(h.kind==='stats')setStats(h);if(h.kind==='error')setError(h.message);if(h.kind==='playback_status'){setPlayback(h);pausedReplay.current=h.paused;sourceKind.current='recording';setMode('recording');}}
   if(m.type==='presented'){const p=m.presentation as Presentation;setPresentation(p);lastFrame.current=performance.now();if(['live','board-image','recording'].includes(p.source)){setMode(p.source);sourceKind.current=p.source;if(p.source!=='recording'){pausedReplay.current=false;setPlayback(null);}}const matching=states.current.filter(s=>s.session_id===p.session_id&&s.source_generation===p.source_generation&&s.source===p.source&&s.capture_pts_us<=p.pts&&p.pts-s.capture_pts_us<=200000);setState(matching.at(-1)||null);setFresh(true);}
   if(m.type==='error')setError(m.message);if(m.type==='disconnected'){setConnected(false);setFresh(false);setState(null);}if(m.type==='reset'){states.current=[];setState(null);setFresh(false);lastFrame.current=lastState.current=0;}
   if(m.type==='snapshot'){snapshotResolve.current?.(m.blob);snapshotResolve.current=null;}
  };
  const timer=setInterval(()=>{setNow(performance.now());if(pausedReplay.current)return;if(performance.now()-lastFrame.current>500)setFresh(false);if(performance.now()-lastState.current>500)setState(null);},100);
  const pollStatus=()=>api('status').then(s=>{setConnected(s.connected);setConnectionPaused(s.device_connection_paused);setRecording(s.recording);setStarting(s.starting);if(!s.connected){setMessage(s.message);if(sourceKind.current!=='recording'){setFresh(false);setState(null);}}}).catch(()=>{setConnected(false);setConnectionPaused(true);if(sourceKind.current!=='recording'){setFresh(false);setState(null);}});pollStatus();const poll=setInterval(pollStatus,2000);
  return()=>{clearInterval(timer);clearInterval(poll);ro.disconnect();w.terminate();};
 },[]);
 useEffect(()=>{if(drawer==='recordings')api('recordings').then(setRecordings).catch(e=>setError(e.message));},[drawer]);
 useEffect(()=>{
  if(!drawer)return;
  const previousFocus=document.activeElement as HTMLElement|null;
  const panel=document.querySelector<HTMLElement>('.drawer');
  const background=[document.querySelector<HTMLElement>('.app-header'),document.querySelector<HTMLElement>('main')];
  background.forEach(el=>{if(el)el.inert=true;});
  const focusable=()=>Array.from(panel?.querySelectorAll<HTMLElement>('button:not(:disabled),a[href],input:not(:disabled),select:not(:disabled),textarea:not(:disabled),[tabindex="0"]')||[]).filter(el=>el.getClientRects().length>0);
  focusable()[0]?.focus();
  const trap=(e:KeyboardEvent)=>{
   if(e.key!=='Tab')return;
   const elements=focusable(),first=elements[0],last=elements.at(-1);
   if(!first){e.preventDefault();return;}
   if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus();}
   else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus();}
  };
  panel?.addEventListener('keydown',trap);
  return()=>{panel?.removeEventListener('keydown',trap);background.forEach(el=>{if(el)el.inert=false;});previousFocus?.focus();};
 },[drawer]);

 function togglePresentation(){if(presenting){setPresenting(false);if(document.fullscreenElement)document.exitFullscreen().catch(()=>{});}else{setPresenting(true);experience.current?.requestFullscreen().catch(()=>{});}}
 useEffect(()=>{function key(e:KeyboardEvent){if(e.key==='Escape'){setDrawer('');setAssetsOpen(false);setPresenting(false);}if(e.key==='f'&&!drawer&&!['INPUT','TEXTAREA'].includes((e.target as HTMLElement).tagName))togglePresentation();}window.addEventListener('keydown',key);return()=>window.removeEventListener('keydown',key);},[presenting,drawer]);
 useEffect(()=>{const change=()=>{if(!document.fullscreenElement)setPresenting(false);};document.addEventListener('fullscreenchange',change);return()=>document.removeEventListener('fullscreenchange',change);},[]);
 async function choose(mode:string,asset_id=''){try{await api('source',{mode,asset_id});setMode(mode);setAssetsOpen(false);setState(null);setFresh(false);}catch(e){setError(String(e));}}
 const fieldActive=mode==='live'&&hello?.field_mode&&state?.field_recording?.enabled&&!['stopped','stopped_with_error','incomplete'].includes(state.field_recording.state);
 async function toggleRecording(){try{if(fieldActive){await api('field/finish',{});return;}const r=await api('recording',{action:recording?'stop':'start'});setRecording(recording?null:r.id);}catch(e){setError(String(e));}}
 async function controlPlayback(action:string,values:Record<string,number>={}){try{await api('playback',{action,...values});if(action==='close'){setPlayback(null);pausedReplay.current=false;setMode('live');}/* WebSocket status is authoritative; an older HTTP response must not rewind a completed seek. */}catch(e){setError(String(e));}}
 async function exportClip(){if(!playback)return;try{setExportJob(await api(`recordings/${encodeURIComponent(playback.id)}/export`,{start_s:Math.max(0,Math.min(playback.position_s,playback.duration_s-30)),duration_s:Math.min(30,playback.duration_s)}));}catch(e){setError(String(e));}}
 async function capture():Promise<Blob>{return new Promise((resolve,reject)=>{const finish=(blob:Blob)=>{clearTimeout(timeout);resolve(blob);};snapshotResolve.current=finish;const timeout=setTimeout(()=>{if(snapshotResolve.current===finish)snapshotResolve.current=null;reject(Error('No fresh camera frame. Keep the live feed connected.'));},5000);worker.current?.postMessage({type:'snapshot'});});}
 const available=fresh&&state!==null&&(mode==='recording'||connected);
 const detections=available?state?.detections||[]:[],hazards=detections.filter(d=>d.relevant);
 const requestedStrength=(d:Detection)=>Math.max(...Object.values(state?.haptics||{}).map(c=>c.track_id===d.track_id?c.strength:0),0);
 const primary=[...hazards].sort((a,b)=>requestedStrength(b)-requestedStrength(a)||(a.range_m??99)-(b.range_m??99)||b.confidence-a.confidence)[0];
 const rect=presentation?.rect||{x:0,y:0,w:1,h:1};
 const guide=projectCorridor(hello?.calibration,state?.calibrated||false),guidePoints=guide.map(p=>p.map(v=>v*1000).join(',')).join(' ');
 const sourceLabel=mode==='recording'?'Saved recording':mode==='board-image'?'Test image':'Live camera';
 const channels=available&&state?state.haptics:{left:empty,right:empty};
 const output=state?.haptic_output;
 const crossing=detections.find(d=>d.class_name==="crosswalk");
 const statusText=!available?'Perception unavailable':hazards.length?`${hazards.length} relevant ${hazards.length===1?'obstacle':'obstacles'}`:crossing?'Marked crosswalk detected':'No active warning';
 return <div className="app-shell">
  <header className="app-header"><a className="brand" href="/" aria-label="Navig8"><Logo/><span>navig8</span><span className="brand-divider"/><span className="brand-caption">Obstacle detection</span></a><div className="header-right"><span className="simulation-tag"><Layers size={13}/> {motorSummary(output)}</span><button className={'device-chip '+(connected?'online':'')} onClick={()=>setDrawer('settings')}><span className="status-dot"/>{connected?'Luckfox connected':'Device offline'}<ChevronRight size={13}/></button></div></header>
  <main>
   <div className="page-heading"><div><h1>{mode==='recording'?'Recorded session':mode==='board-image'?'Test image':'Live camera'}</h1><p>Obstacles detected on the device, and the left and right haptic requests they produce.</p></div><div className="view-controls"><div className="segmented" aria-label="Camera source"><button className={mode==='live'?'selected':''} onClick={()=>choose('live')}><Video size={15}/>Live camera</button><button className={mode==='board-image'?'selected':''} onClick={()=>setAssetsOpen(!assetsOpen)}><Layers size={15}/>Test image</button><button className={mode==='recording'?'selected':''} onClick={()=>setDrawer('recordings')}><Play size={15}/>Recordings</button></div><button className="icon-button" aria-label="Open settings" onClick={()=>setDrawer('settings')}><Settings2 size={18}/></button></div></div>
   <div className={'experience-layout'+(presenting?' presenting':'')} ref={experience}>
    <Motor side="left" channel={channels.left} pts={presentation?.pts||0} available={available} paused={mode==='recording'&&playback?.paused} rate={playback?.speed||1}/>
    <div className="camera-column">
     <div className={'camera-stage '+(!fresh?'stale':'')} ref={stage}>
      <canvas className="video-canvas" ref={video} aria-label="SC3336 camera view"/>{patternVisible&&<div className="stage-pattern"><Board/></div>}
      <div className="stage-top"><span className="source-chip"><span className={'status-dot '+(!fresh?'gray':'')}/>{sourceLabel}<span className="chip-separator"/>{mode==='recording'?'Playback':'On-device'}</span><span className="camera-chip"><Aperture size={13}/>{mode==='live'?'SC3336':'Board inference'}</span></div>
      {fresh&&corridor&&<svg className="corridor" style={{left:`${rect.x*100}%`,top:`${rect.y*100}%`,width:`${rect.w*100}%`,height:`${rect.h*100}%`}} viewBox="0 0 1000 1000" preserveAspectRatio="none" aria-hidden="true"><defs><linearGradient id="corridor-fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#fff" stopOpacity="0"/><stop offset="1" stopColor="#fff" stopOpacity=".07"/></linearGradient></defs><polygon points={guidePoints} fill="url(#corridor-fill)"/><path d={`M ${guide[0][0]*1000} ${guide[0][1]*1000} L ${guide[3][0]*1000} ${guide[3][1]*1000} M ${guide[1][0]*1000} ${guide[1][1]*1000} L ${guide[2][0]*1000} ${guide[2][1]*1000}`} stroke="white" strokeOpacity=".25" strokeWidth="1.5" strokeDasharray="6 8"/></svg>}
      {detections.map(d=>{const [x1,y1,x2,y2]=d.box;return <div key={d.track_id} className={'detection '+(d.relevant?'relevant ':'context ')+(d.track_id===primary?.track_id?'primary ':'')+(d.tracking?'tracked ':'')+(d.band==='near'?'near ':'')+(rect.y+y1*rect.h<.07?'label-inside':'')} style={{left:`${(rect.x+x1*rect.w)*100}%`,top:`${(rect.y+y1*rect.h)*100}%`,width:`${(x2-x1)*rect.w*100}%`,height:`${(y2-y1)*rect.h*100}%`}}><span className="detection-label">{title(d.class_name)}<span>{d.range_m!==null?`~${d.range_m.toFixed(1)} m`:d.relevant?'Range unavailable':''}</span></span><i className="corner tl"/><i className="corner tr"/><i className="corner bl"/><i className="corner br"/></div>;})}
      {!fresh&&<div className="camera-empty"><div className="empty-orbit"><Focus size={36} strokeWidth={1}/></div><h2>{presentation?'Waiting for video':'No video source'}</h2><p>{connected?'The camera is starting.':'Open a recorded session, or connect the device over USB.'}</p>{!connected&&<div className="button-row"><button className="connect-button" onClick={()=>setDrawer('recordings')}><Play size={15}/>Open recordings<ChevronRight size={15}/></button><button className="stage-button" disabled={starting} onClick={()=>{setStarting(true);api('device/start',{}).catch(e=>{setError(e.message);setStarting(false);});}}><Usb size={16}/>{starting?'Starting…':'Connect device'}</button></div>}</div>}
      <div className="stage-bottom"><div className={'awareness-chip '+(primary?.band==='near'?'warning':'')}><span className="status-dot"/>{fresh&&primary?`${title(primary.class_name)} ${primary.side==='both'?'ahead':`on the ${primary.side}`}`:statusText}</div><div className="stage-actions"><button className={'stage-button '+(recording||fieldActive?'recording':'')} onClick={toggleRecording} disabled={!connected||mode==='recording'} aria-label={fieldActive?'Finish on-device recording':recording?'Stop recording':'Record session'}>{recording||fieldActive?<Square size={13} fill="currentColor"/>:<Circle size={13}/>}<span>{fieldActive?'Finish walk':recording?'Recording':'Record'}</span></button><button className="stage-button icon" aria-label={presenting?'Exit full screen':'Full screen experience'} onClick={togglePresentation}><Maximize2 size={16}/></button></div></div>
     </div>
     <div className="camera-footnote"><span><ShieldCheck size={14}/>{mode==='recording'?'Video, detections and haptic requests were recorded on the board.':'Detection runs on the board. This computer only displays it.'}</span><span>{mode==='recording'&&playback?.paused?'Paused':fresh?`${Math.round(presentation?.fps||0)} fps`:'— fps'}<i/> {fresh&&state?`${Math.round(state.timings.inference_ms)} ms ${mode==='recording'?'recorded inference':'inference'}`:'— ms inference'}</span></div>
     {mode==='live'&&hello?.field_mode&&state?.field_recording&&<div className="field-recording-note" role="status">{fieldActive?`Saving to SD · ${state.field_recording.segments} segments`:`SD recording ${state.field_recording.state==='stopped'?'finished':'stopped'}`}{state.field_recording.error&&` · ${title(state.field_recording.error)}`}<span>{hello.ranging_mode==='advisory'?'Walking mode · distance unavailable':'Fixed-mount range estimates'}</span></div>}
     {mode==='recording'&&playback&&<><PlaybackControls state={playback} onControl={controlPlayback} onExport={exportClip} exporting={exportJob?.state==='running'}/>{exportJob&&<div className="clip-status" role="status"><span>{exportJob.message}</span>{exportJob.url&&<a href={exportJob.url} download>Save clip<ArrowUpRight size={12}/></a>}</div>}</>}
    </div>
    <Motor side="right" channel={channels.right} pts={presentation?.pts||0} available={available} paused={mode==='recording'&&playback?.paused} rate={playback?.speed||1}/>
   </div>
   <div className="insight-strip"><div className="insight-icon"><Radio size={20}/></div><div><strong>{fresh&&primary?`${title(primary.class_name)} · ${primary.band==='unknown'?'distance unavailable':title(primary.band)}`:'No active warning'}</strong><p>{fresh&&primary?'Pulse strength and rate come from the board’s current warning.':'Left and right pulses indicate where an obstacle is. Both indicate an obstacle ahead.'}</p></div><button className="text-button" onClick={()=>setDrawer('how')}>How it works<ArrowUpRight size={14}/></button></div>
   <footer><span>Navig8</span><div><span className="tiny-dot"/>{motorSummary(output)}<button onClick={()=>setDrawer('recordings')}>Recordings<ChevronRight size={12}/></button></div></footer>
  </main>
  <AnimatePresence>{assetsOpen&&<motion.div className="asset-menu" initial={{opacity:0,y:5}} animate={{opacity:1,y:0}} exit={{opacity:0,y:5}} transition={{duration:.15}}><div className="eyebrow">RUN ON LUCKFOX</div>{hello?.assets?.length?hello.assets.map(a=><button key={a.id} onClick={()=>choose('board-image',a.id)}><Layers size={16}/><span>{a.name}<small>Runs on the board’s NPU</small></span><ChevronRight size={15}/></button>):<p>Connect the board to run a test image.</p>}</motion.div>}</AnimatePresence>
  <AnimatePresence>{drawer&&<><motion.div className="scrim" initial={{opacity:0}} animate={{opacity:1}} exit={{opacity:0}} onClick={()=>setDrawer('')}/><motion.aside className={'drawer '+(drawer==='recordings'?'sessions-drawer':'')} role="dialog" aria-modal="true" aria-label={title(drawer)} initial={{x:reduced?0:440,opacity:0}} animate={{x:0,opacity:1}} exit={{x:reduced?0:440,opacity:0}} transition={{type:'spring',bounce:0,duration:.35}}><div className="drawer-header"><h2>{drawer==='settings'?'Device':drawer==='how'?'How the signals work':drawer==='recordings'?'Recordings':title(drawer)}</h2><button className="icon-button" aria-label="Close panel" onClick={()=>setDrawer('')}><X size={20}/></button></div>
   {drawer==='settings'&&<><div className="settings-device"><div className="device-symbol"><Aperture size={24}/></div><strong>Luckfox Pico Max</strong><p>RV1106 · SC3336</p><span className={'connection-label '+(connected?'online':'')}>{connected?'Connected via USB':'Waiting for USB'}</span></div><div className="settings-group"><h3>Perception</h3><dl><dt>Model</dt><dd>{hello?.model.name||'Not connected'}</dd><dt>Inference</dt><dd>On device · INT8</dd><dt>Decision rate</dt><dd>{stats.decision_fps?`${stats.decision_fps.toFixed(1)} / s`:'—'}</dd><dt>Presentation buffer</dt><dd>{Math.round(presentation?.buffer_ms||0)} ms</dd><dt>Distance</dt><dd>{state?.calibrated?'Calibrated estimate':hello?.ranging_mode==='advisory'?'Walking · un-ranged':'Calibration needed'}</dd></dl></div>{output?.enabled&&<div className="settings-group"><h3>Vibration motors</h3><dl><dt>Left</dt><dd>{motorDetail(output.left)}</dd><dt>Right</dt><dd>{motorDetail(output.right)}</dd></dl></div>}<div className="settings-group"><h3>Detected classes</h3><div className="capabilities">{(hello?.model.trained_classes||[]).map(c=><span key={c}><Check size={12}/>{title(c)}</span>)}</div>{!hello&&<p className="setting-note">No model loaded.</p>}</div><div className="settings-group"><h3>Camera & display</h3><label className="switch-row">Show relevance corridor<input type="checkbox" checked={corridor} onChange={e=>setCorridor(e.target.checked)}/></label><button className="settings-action" disabled={!fresh||mode!=='live'} onClick={()=>setDrawer('calibration')}><Camera size={16}/>Calibrate distance<ChevronRight size={15}/></button></div><div className="settings-group"><button className="settings-action" onClick={()=>api('device/stop',{}).catch(e=>setError(e.message))}>Stop Navig8 & restore stock camera</button></div>{!connected&&<p className="setting-note">{message}</p>}</>}
   {drawer==='how'&&<>{[['01','Location','Left means a hazard on the left. Right means a hazard on the right. Both mean ahead.'],['02','Urgency','A closer, calibrated obstacle requests stronger, more frequent pulses. When distance is unavailable the request stays at the lowest strength. A tracked near obstacle keeps its strength while it still appears close.'],['03','Crosswalks','A confirmed marked crossing requests two gentle pulses. It does not indicate permission to cross.']].map(([n,h,p])=><div className="how-row" key={n}><span>{n}</span><div><h3>{h}</h3><p>{p}</p></div></div>)}<p className="setting-note">The left and right panels show the vibration requested for each motor. With the device connected, the live camera also drives the motors. Quiet output does not guarantee a clear path.</p></>}
   {drawer==='recordings'&&<Sessions connected={connected} usbEnabled={!connectionPaused} onPlay={id=>{choose('recording',id);setDrawer('');}}/>}
   {drawer==='calibration'&&<Calibration capture={capture} showPattern={setPatternVisible}/>}
  </motion.aside></>}</AnimatePresence>
  <AnimatePresence>{error&&<motion.div className="toast" role="alert" initial={{y:20,opacity:0}} animate={{y:0,opacity:1}} exit={{opacity:0}}><span>{error}</span><button aria-label="Dismiss error" onClick={()=>setError('')}><X size={15}/></button></motion.div>}</AnimatePresence>
 </div>;
}
const page=new URLSearchParams(location.search).get('test');
createRoot(document.getElementById('root')!).render(page==='checkerboard'?<Checkerboard/>:<App/>);
