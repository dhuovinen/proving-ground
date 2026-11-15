// Check the speed cube animation specs against the Python facelet model.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const geometry=require('../reviewer/cube-geometry.js');
const moves=require('../reviewer/speedcube-moves.js');
const sources=JSON.parse(fs.readFileSync(0,'utf8'));
const key=pose=>JSON.stringify([pose.position,pose.normal]);
const slots=new Map(Array.from({length:54},(_,i)=>[key(geometry.pose(i)),i]));
function rotate(vector,axis,angle){
  const [x,y,z]=vector,c=Math.cos(angle*Math.PI/180),s=Math.sin(angle*Math.PI/180);
  const result=axis==='x'?[x,c*y-s*z,s*y+c*z]:axis==='y'?[c*x+s*z,y,-s*x+c*z]:[c*x-s*y,s*x+c*y,z];
  return result.map(value=>Math.round(value)||0);
}
for(const [token,expected] of Object.entries(sources)){
  for(const reverse of [false,true]){
    const spec=moves.spec(token,reverse),observed=Array(54).fill(null);
    for(let source=0;source<54;source++){
      let pose=geometry.pose(source);
      if(spec.layers.includes(pose.position[spec.axisIndex]))
        pose={position:rotate(pose.position,spec.axis,spec.angle),normal:rotate(pose.normal,spec.axis,spec.angle)};
      observed[slots.get(key(pose))]=source;
    }
    const want=reverse?expected.inverse:expected.forward;
    assert.deepEqual(observed,want,`${token}${reverse?' (reversed)':''} animates differently from the model`);
  }
  assert.equal(moves.inverse(moves.inverse(token)),token);
}
console.log(`checked ${Object.keys(sources).length} moves`);
