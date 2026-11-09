/* Choose a reading surface for the owner's ink; never change their chosen ink or opacity. */
(function(root){
  function luminance(rgb){const c=rgb.map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4});return .2126*c[0]+.7152*c[1]+.0722*c[2]}
  function contrast(a,b){const x=luminance(a),y=luminance(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05)}
  function palette(hex,alpha,textView){
    const ink=[1,3,5].map(i=>parseInt(hex.slice(i,i+2),16));
    const ratio=bg=>contrast(ink.map((v,i)=>v*alpha+bg[i]*(1-alpha)),bg);
    const candidates=[[22,28,25],[248,240,221]];
    let background=candidates.sort((a,b)=>ratio(b)-ratio(a))[0];
    if(ratio(background)<4.5)background=[[0,0,0],[255,255,255]].sort((a,b)=>ratio(b)-ratio(a))[0];
    const dark=luminance(background)<.2;
    return {background,contrast:ratio(background),accent:dark?(textView?'#c8ec8b':'#dec08a'):(textView?'#36551d':'#754812'),accentInk:dark?'#202a17':'#ffffff'};
  }
  const api={luminance,contrast,palette};
  if(typeof module==='object'&&module.exports)module.exports=api;
  else root.FloydReadability=api;
})(typeof window==='undefined'?this:window);
