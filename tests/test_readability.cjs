const assert=require('node:assert/strict');
const {contrast,palette}=require('../platform/web/readability.js');
assert.equal(contrast([0,0,0],[255,255,255]),21);
assert.equal(contrast([42,42,42],[42,42,42]),1);
assert.ok(Math.abs(contrast([119,119,119],[255,255,255])-4.478)<.001);
for(const [ink,textView] of [['#f3ebdb',false],['#24332c',false],['#e5e9e0',true],['#777777',false]]){
 const p=palette(ink,1,textView);
 assert.ok(p.contrast>=4.5,`${ink}: ${p.contrast}`);
 const accent=p.accent.match(/[0-9a-f]{2}/gi).map(x=>Number.parseInt(x,16));
 assert.ok(contrast(accent,p.background)>=4.5,`action contrast: ${ink}`);
}
assert.equal(palette('#f3ebdb',0,false).contrast,1,'zero opacity remains the owner’s choice');
console.log('PASS: known WCAG ratios, light/dark/custom ink surfaces, action colors, unrestricted opacity.');
