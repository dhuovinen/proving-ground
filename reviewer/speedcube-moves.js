/* Speed cube training: how to animate a move in standard notation.
   Uses the same display coordinates as cube-geometry.js (x right, y down, z towards the viewer). */
(function (root) {
  'use strict';
  // family -> [axis, layers on that axis, sign of a clockwise quarter turn]
  const families = {
    U:['y',[-1],-1], D:['y',[1],1], R:['x',[1],1], L:['x',[-1],-1], F:['z',[1],1], B:['z',[-1],-1],
    M:['x',[0],-1], E:['y',[0],1], S:['z',[0],1],
    u:['y',[-1,0],-1], d:['y',[1,0],1], r:['x',[1,0],1], l:['x',[-1,0],-1], f:['z',[1,0],1], b:['z',[-1,0],-1],
    x:['x',[-1,0,1],1], y:['y',[-1,0,1],-1], z:['z',[-1,0,1],1]
  };
  const powers = {'':1, '2':2, "'":-1};
  const names = {U:'Up',D:'Down',R:'Right',L:'Left',F:'Front',B:'Back',M:'Middle',E:'Equator',S:'Standing',
    u:'Up two layers',d:'Down two layers',r:'Right two layers',l:'Left two layers',f:'Front two layers',b:'Back two layers',
    x:'Whole cube (like R)',y:'Whole cube (like U)',z:'Whole cube (like F)'};
  function spec(token, reverse=false) {
    const family = token[0], power = token.slice(1);
    if (!(family in families) || !(power in powers)) throw new Error('Unknown move ' + token);
    const [axis, layers, sign] = families[family];
    const turns = powers[power] * (reverse ? -1 : 1);
    return {axis, axisIndex:{x:0,y:1,z:2}[axis], layers, angle:sign*90*turns,
            rotation:'xyz'.includes(family), name:names[family]};
  }
  function inverse(token) {
    const power = token.slice(1);
    return token[0] + (power === '2' ? '2' : power === "'" ? '' : "'");
  }
  const api = {spec, inverse};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.SpeedcubeMoves = api;
})(typeof window !== 'undefined' ? window : globalThis);
