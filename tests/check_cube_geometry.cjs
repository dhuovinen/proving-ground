// Check reviewer geometry against independent frozen engine permutations.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const geometry=require('../reviewer/cube-geometry.js');
const permutations=JSON.parse(fs.readFileSync(0,'utf8'));
const key=pose=>JSON.stringify([pose.position,pose.normal]);
const slots=new Map(Array.from({length:54},(_,i)=>[key(geometry.pose(i)),i]));
function rotate(vector,axis,angle){
  const [x,y,z]=vector,c=Math.cos(angle*Math.PI/180),s=Math.sin(angle*Math.PI/180);
  const result=axis==='x'?[x,c*y-s*z,s*y+c*z]:axis==='y'?[c*x+s*z,y,-s*x+c*z]:[c*x-s*y,s*x+c*y,z];
  return result.map(value=>Math.round(value)||0);
}
assert.equal(slots.size,54);
assert.equal(permutations.length,27);
assert.equal(geometry.moveFamilies.length*3,27);
for(let id=0;id<permutations.length;id++){
  const turn=geometry.turn(id),observed=Array(54).fill(null);
  const cubies=new Set();
  for(let source=0;source<54;source++){
    let pose=geometry.pose(source);
    if(pose.position[turn.axisIndex]===turn.layer){
      cubies.add(pose.position.join(','));
      pose={position:rotate(pose.position,turn.axis,turn.angle),normal:rotate(pose.normal,turn.axis,turn.angle)};
    }
    const destination=slots.get(key(pose));
    assert.notEqual(destination,undefined,`F${id} has an invalid visual endpoint`);
    observed[destination]=source;
  }
  assert.equal(cubies.size,turn.layer===0?8:9,`F${id} has the wrong visible layer size`);
  assert.deepEqual(observed,permutations[id],`F${id} visual rotation differs from the engine`);
  assert.equal(geometry.turn(id,true).angle,-turn.angle);
}
console.log('PASS: all 27 animated turns match frozen permutations; nine outer or eight visible middle cubies');
