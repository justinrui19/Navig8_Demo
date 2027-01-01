import React,{useEffect,useState} from 'react';
import {Pause,Play,SkipBack,X,Download} from 'lucide-react';
import {clock} from './Sessions';
export interface PlaybackState {id:string;position_s:number;duration_s:number;paused:boolean;ended:boolean;speed:number}
export function PlaybackControls({state,onControl,onExport,exporting=false}:{state:PlaybackState;onControl:(action:string,values?:Record<string,number>)=>void;onExport:()=>void;exporting?:boolean}){
 const [scrub,setScrub]=useState<number|null>(null);
 useEffect(()=>{setScrub(null);},[state.id]);
 const commit=()=>{if(scrub!==null){onControl('seek',{position_s:scrub});setScrub(null);}};
 return <div className="playback-controls" aria-label="Saved session playback">
  <button className="icon-button" aria-label={state.paused?'Play recording':'Pause recording'} onClick={()=>onControl(state.paused?'play':'pause')}>{state.paused?<Play size={17} fill="currentColor"/>:<Pause size={17}/>}</button>
  <button className="icon-button" aria-label="Restart recording" onClick={()=>onControl('seek',{position_s:0})}><SkipBack size={16}/></button>
  <span className="playback-time">{clock(scrub??state.position_s)}</span>
  <input aria-label="Recording position" type="range" min="0" max={state.duration_s||1} step="0.1" value={scrub??state.position_s} onChange={e=>setScrub(Number(e.target.value))} onPointerUp={commit} onKeyUp={commit} onBlur={commit}/>
  <span className="playback-time">{clock(state.duration_s)}</span>
  <select aria-label="Playback speed" value={state.speed} onChange={e=>onControl('speed',{speed:Number(e.target.value)})}><option value="0.5">0.5×</option><option value="1">1×</option><option value="2">2×</option></select>
  <button className="icon-button" aria-label={exporting?'Exporting clip':'Export 30-second clip'} disabled={exporting} onClick={onExport}><Download size={16}/></button>
  <button className="icon-button" aria-label="Close recording" onClick={()=>onControl('close')}><X size={16}/></button>
 </div>;
}
