// Check speed cube colour detection: nearest colours and the 9-of-each balanced assignment.
const assert=require('node:assert/strict');
const scan=require('../reviewer/speedcube-scan.js');

const base={W:[230,230,220],Y:[216,207,48],R:[184,34,44],O:[239,122,38],G:[33,156,80],B:[28,85,184]};
for(const [color,rgb] of Object.entries(base))assert.equal(scan.nearest(rgb),color,`${color} should read as itself`);

// A shuffled cube under uneven light, with the centres calibrating each colour.
let seed=7;const random=()=>(seed=(seed*16807)%2147483647)/2147483647;
const truth=[...'WRGYOB'].flatMap(c=>Array(9).fill(c));
for(let i=truth.length-1;i>0;i--){const j=Math.floor(random()*(i+1));[truth[i],truth[j]]=[truth[j],truth[i]];}
for(let f=0;f<6;f++){const k=truth.indexOf('WRGYOB'[f],0);const c=9*f+4;[truth[c],truth[k]]=[truth[k],truth[c]];}
// Re-fix centres after the swaps above.
const counts={};truth.forEach(c=>counts[c]=(counts[c]||0)+1);
assert.deepEqual(Object.values(counts).sort(),[9,9,9,9,9,9]);
for(let f=0;f<6;f++)assert.equal(truth[9*f+4],'WRGYOB'[f]);
const light=f=>[0.7,0.85,1,0.8,1.1,0.75][f];
const samples=truth.map((c,i)=>base[c].map(v=>Math.min(255,v*light(Math.floor(i/9))*(0.9+0.2*random()))));
const fixed={};for(let f=0;f<6;f++)fixed[9*f+4]='WRGYOB'[f];
const refs={};for(let f=0;f<6;f++)refs['WRGYOB'[f]]=samples[9*f+4];
const result=scan.assignBalanced(samples,fixed,refs);
const used={};result.forEach(c=>used[c]=(used[c]||0)+1);
assert.deepEqual(Object.values(used).sort(),[9,9,9,9,9,9],'each colour is used exactly 9 times');
const wrong=result.filter((c,i)=>c!==truth[i]).length;
assert.ok(wrong<=2,`${wrong} stickers misread`);

// Grid sampling reads the middle of each cell.
const width=90,height=90,data=new Uint8ClampedArray(width*height*4);
for(let y=0;y<height;y++)for(let x=0;x<width;x++){const k=(y*width+x)*4,cell=Math.floor(y/30)*3+Math.floor(x/30);data.set([cell*20,0,0,255],k);}
const ctx={getImageData:(x,y,w,h)=>{const out=new Uint8ClampedArray(w*h*4);for(let j=0;j<h;j++)for(let i=0;i<w;i++)out.set(data.subarray(((y+j)*width+x+i)*4,((y+j)*width+x+i)*4+4),(j*w+i)*4);return{data:out};}};
assert.deepEqual(scan.sampleGrid(ctx,{x:0,y:0,size:90}).map(c=>c[0]),[0,20,40,60,80,100,120,140,160]);
console.log('scan checks passed');
