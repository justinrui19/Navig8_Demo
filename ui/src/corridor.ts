type Point=[number,number];
const fallback:Point[]=[[.321,.55],[.679,.55],[.82,1],[.18,1]];

// Presentation geometry only. Warning relevance is selected on the board.
export function projectCorridor(profile:Record<string,unknown>|undefined,calibrated:boolean):Point[]{
 if(!calibrated||!profile||!Array.isArray(profile.homography)||profile.homography.length!==9)return fallback;
 const [a,b,c,d,e,f,g,h,i]=profile.homography.map(Number);
 const inverse=[e*i-f*h,c*h-b*i,b*f-c*e,f*g-d*i,a*i-c*g,c*d-a*f,d*h-e*g,b*g-a*h,a*e-b*d];
 const determinant=a*inverse[0]+b*inverse[3]+c*inverse[6];
 if(!Number.isFinite(determinant)||Math.abs(determinant)<1e-10)return fallback;
 const near=Number(profile.min_m),far=Math.min(3,Number(profile.max_m));
 if(!(near>0&&far>=near))return fallback;
 const world:Point[]=[[-.6,far],[.6,far],[.6,near],[-.6,near]];
 const result=world.map(([x,z]):Point=>{
  const denominator=inverse[6]*x+inverse[7]*z+inverse[8];
  let u=(inverse[0]*x+inverse[1]*z+inverse[2])/denominator,v=(inverse[3]*x+inverse[4]*z+inverse[5])/denominator;
  if(Array.isArray(profile.intrinsics)&&profile.intrinsics.length===4){
   const [fx,fy,cx,cy]=profile.intrinsics.map(Number),distortion=Array.isArray(profile.distortion)?profile.distortion.map(Number):[];
   const [k1=0,k2=0,p1=0,p2=0,k3=0]=distortion,ux=(u-cx)/fx,uy=(v-cy)/fy,r=ux*ux+uy*uy,radial=1+k1*r+k2*r*r+k3*r*r*r;
   u=(ux*radial+2*p1*ux*uy+p2*(r+2*ux*ux))*fx+cx;v=(uy*radial+p1*(r+2*uy*uy)+2*p2*ux*uy)*fy+cy;
  }return [u,v];
 });
 return result.every(p=>p.every(Number.isFinite))?result:fallback;
}
