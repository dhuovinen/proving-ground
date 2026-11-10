/* Reviewer-only display geometry. State transformations remain in the service. */
(function (root) {
  'use strict';
  const faces = ['U', 'R', 'F', 'D', 'L', 'B'];
  const turns = [
    {axis:'y',layer:-1,sign:-1,plane:'Top',face:'U'},
    {axis:'x',layer:1,sign:1,plane:'Right',face:'R'},
    {axis:'z',layer:1,sign:1,plane:'Front',face:'F'},
    {axis:'y',layer:1,sign:1,plane:'Bottom',face:'D'},
    {axis:'x',layer:-1,sign:-1,plane:'Left',face:'L'},
    {axis:'z',layer:-1,sign:-1,plane:'Back',face:'B'},
    {axis:'x',layer:0,sign:-1,plane:'Middle (left–right)',face:'M'},
    {axis:'y',layer:0,sign:1,plane:'Middle (top–bottom)',face:'E'},
    {axis:'z',layer:0,sign:1,plane:'Middle (front–back)',face:'S'}
  ];
  function pose(index) {
    const face=Math.floor(index/9), row=Math.floor(index%9/3), col=index%3;
    const positions=[[col-1,-1,row-1],[1,row-1,1-col],[col-1,row-1,1],
                     [col-1,1,1-row],[-1,row-1,col-1],[1-col,row-1,-1]];
    const normals=[[0,-1,0],[1,0,0],[0,0,1],[0,1,0],[-1,0,0],[0,0,-1]];
    return {position:positions[face],normal:normals[face],face:faces[face]};
  }
  function turn(id, reverse=false) {
    const spec=turns[Math.floor(id/3)];
    const power=[1,2,-1][id%3];
    return {...spec,angle:spec.sign*90*power*(reverse?-1:1),
            axisIndex:{x:0,y:1,z:2}[spec.axis],
            notation:spec.face+['','2','′'][id%3]};
  }
  const geometry={faces,moveFamilies:turns.map(turn=>turn.face),pose,turn};
  if(typeof module!=='undefined'&&module.exports)module.exports=geometry;
  else root.CubeGeometry=geometry;
})(typeof window!=='undefined'?window:globalThis);
