/// <reference lib="webworker" />
export {};
const scope=self as unknown as DedicatedWorkerGlobalScope;
let canvas:OffscreenCanvas,ctx:OffscreenCanvasRenderingContext2D|null;
let decoder:VideoDecoder|null=null, socket:WebSocket|null=null, configured=false, needKey=true;
let width=960,height=540, offset=Infinity, bufferMs=140, generation=-1, lastArrival=0, lastPresented=0, presentationCount=0,lastFps=0,fps=0;
let source='live', frames:{image:VideoFrame|ImageBitmap;header:any;pts:number}[]=[];
let sessionId='',streamEpoch=0;
let replayRate=1,replayPaused=false;
const headers=new Map<number,any>();let snapshotFrame:VideoFrame|ImageBitmap|null=null;
let snapshotHeader:any=null;
function reset(){streamEpoch++;decoder?.close();decoder=null;configured=false;needKey=true;for(const f of frames)f.image.close();frames=[];snapshotFrame?.close();snapshotFrame=null;snapshotHeader=null;headers.clear();offset=Infinity;generation=-1;lastPresented=0;lastArrival=0;lastFps=performance.now();presentationCount=0;fps=0;bufferMs=140;}
function keyframe(){if(socket?.readyState===1)socket.send(JSON.stringify({op:'keyframe'}));}
function fail(message:string){scope.postMessage({type:'error',message});}
function parseNals(bytes:Uint8Array){const nals:Uint8Array[]=[];let start=-1;for(let i=0;i+3<bytes.length;i++){let n=0;if(bytes[i]===0&&bytes[i+1]===0){if(bytes[i+2]===1)n=3;else if(bytes[i+2]===0&&bytes[i+3]===1)n=4;}if(n){if(start>=0)nals.push(bytes.subarray(start,i));start=i+n;i+=n-1;}}if(start>=0)nals.push(bytes.subarray(start));return nals;}
function addFrame(image:VideoFrame|ImageBitmap,header:any){frames.push({image,header,pts:header.capture_pts_us});frames.sort((a,b)=>a.pts-b.pts);while(frames.length>12)frames.shift()!.image.close();}
function decodeVideo(header:any,payload:Uint8Array){
 if(typeof VideoDecoder==='undefined'){fail('This browser needs WebCodecs. Open Navig8 in Chrome or Edge.');return;}
 const nals=parseNals(payload),sps=nals.find(n=>(n[0]&31)===7),isKey=nals.some(n=>(n[0]&31)===5);
 if(!configured){if(!sps||!isKey){keyframe();return;}let codec='avc1.'+Array.from(sps.slice(1,4)).map(v=>v.toString(16).padStart(2,'0')).join('');
  decoder=new VideoDecoder({output(frame){const h=headers.get(frame.timestamp);headers.delete(frame.timestamp);if(h)addFrame(frame,h);else frame.close();},error(e){fail(e.message);reset();keyframe();}});
  decoder.configure({codec,codedWidth:header.width,codedHeight:header.height,optimizeForLatency:true,hardwareAcceleration:'prefer-hardware'});configured=true;needKey=true;
 }
 if(needKey&&!isKey)return;if(isKey)needKey=false;
 if(decoder!.decodeQueueSize>12){reset();keyframe();return;}
 headers.set(header.capture_pts_us,header);while(headers.size>50)headers.delete(headers.keys().next().value!);
 try{decoder!.decode(new EncodedVideoChunk({type:isKey?'key':'delta',timestamp:header.capture_pts_us,data:payload}));}catch(e){fail(String(e));reset();keyframe();}
}
async function receive(raw:ArrayBuffer){
 const view=new DataView(raw);if(raw.byteLength<8)return;const nh=view.getUint32(0),np=view.getUint32(4);if(nh>65536||np>4194304||8+nh+np!==raw.byteLength)return;
 const header=JSON.parse(new TextDecoder().decode(new Uint8Array(raw,8,nh))),payload=new Uint8Array(raw,8+nh,np);
 if(header.kind==='playback_status'){
  if(replayRate!==header.speed||replayPaused!==header.paused){offset=Infinity;for(const f of frames)f.image.close();frames=[];}
  replayRate=header.speed||1;replayPaused=header.paused;
 }
 if(header.kind==='decoder_reset'){reset();scope.postMessage({type:'reset'});return;}
 if(header.session_id&&header.session_id!==sessionId){reset();sessionId=header.session_id;scope.postMessage({type:'reset'});}
 if(header.kind==='video'||header.kind==='image'){
  if(generation!==header.source_generation||source!==header.source){reset();generation=header.source_generation;source=header.source;scope.postMessage({type:'reset'});}
  if(header.source!=='recording'){replayRate=1;replayPaused=false;}
  const now=performance.now()*1000;offset=Math.min(offset,now-header.capture_pts_us/replayRate);lastArrival=performance.now();
  if(header.kind==='video')decodeVideo(header,payload);
  else{const epoch=streamEpoch,image=await createImageBitmap(new Blob([payload as BlobPart],{type:'image/jpeg'}));if(epoch===streamEpoch)addFrame(image,header);else image.close();}
 }else{
  if(header.kind==='state'&&header.timings&&Number.isFinite(offset)){
   // The video clock offset already includes capture/encoder/transport time.
   // Buffer only the additional time required for perception to catch up.
   const behindVideoMs=(performance.now()*1000-header.capture_pts_us/replayRate-offset)/1000;
   bufferMs=Math.max(80,Math.min(180,behindVideoMs+20));
  }
  scope.postMessage({type:'message',header});
 }
}
function connect(url:string){socket=new WebSocket(url);socket.binaryType='arraybuffer';socket.onmessage=e=>{receive(e.data).catch(e=>fail(String(e)));};socket.onclose=()=>{reset();scope.postMessage({type:'disconnected'});setTimeout(()=>connect(url),1500);};socket.onerror=()=>socket?.close();}
function draw(){
 if(ctx&&frames.length&&Number.isFinite(offset)){
  let target=(performance.now()*1000-offset-bufferMs*1000)*replayRate,index=-1;for(let i=0;i<frames.length;i++)if(frames[i].pts<=target)index=i;
  if(index>=0){for(let i=0;i<index;i++)frames.shift()!.image.close();const f=frames.shift()!;const iw=f.header.width,ih=f.header.height,s=Math.min(width/iw,height/ih),w=iw*s,h=ih*s,x=(width-w)/2,y=(height-h)/2;
   ctx.fillStyle='#101114';ctx.fillRect(0,0,width,height);ctx.drawImage(f.image,x,y,w,h);
   snapshotFrame?.close();snapshotFrame=f.image;snapshotHeader=f.header;lastPresented=performance.now();presentationCount++;if(lastPresented-lastFps>1000){fps=presentationCount*1000/(lastPresented-lastFps);lastFps=lastPresented;presentationCount=0;}
   scope.postMessage({type:'presented',presentation:{pts:f.pts,frame_id:f.header.frame_id,session_id:f.header.session_id,source_generation:f.header.source_generation,rect:{x:x/width,y:y/height,w:w/width,h:h/height},fps,buffer_ms:bufferMs,source:f.header.source}});
  }
 }
 if(typeof requestAnimationFrame==='function')requestAnimationFrame(draw);else setTimeout(draw,16);
}
scope.onmessage=async event=>{
 const m=event.data;
 if(m.type==='init'){canvas=m.canvas;ctx=canvas.getContext('2d',{alpha:false});connect(m.url);draw();}
 if(m.type==='resize'){
  width=m.width;height=m.height;canvas.width=width;canvas.height=height;
  // Resizing clears a canvas. Redraw the retained real frame even while paused.
  if(ctx&&snapshotFrame&&snapshotHeader){const h=snapshotHeader,s=Math.min(width/h.width,height/h.height),w=h.width*s,v=h.height*s,x=(width-w)/2,y=(height-v)/2;ctx.fillStyle='#101114';ctx.fillRect(0,0,width,height);ctx.drawImage(snapshotFrame,x,y,w,v);scope.postMessage({type:'presented',presentation:{pts:h.capture_pts_us,frame_id:h.frame_id,session_id:h.session_id,source_generation:h.source_generation,rect:{x:x/width,y:y/height,w:w/width,h:v/height},fps,buffer_ms:bufferMs,source:h.source}});}
 }
 if(m.type==='snapshot'){
  const image=frames.at(-1)?.image||snapshotFrame;
  if(!image||performance.now()-lastArrival>500)return;
  const iw=image instanceof VideoFrame?image.displayWidth:image.width,ih=image instanceof VideoFrame?image.displayHeight:image.height;
  const c=new OffscreenCanvas(iw,ih);c.getContext('2d')!.drawImage(image,0,0);const blob=await c.convertToBlob({type:'image/jpeg',quality:.95});scope.postMessage({type:'snapshot',blob,width:iw,height:ih});
 }
};
