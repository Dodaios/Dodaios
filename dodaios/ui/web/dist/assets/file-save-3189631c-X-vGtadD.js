import{d as D,g as W}from"./react-CnzsbBC0.js";var w={exports:{}},R={},j={exports:{}},_={};/**
 * @license React
 * use-sync-external-store-shim.production.js
 *
 * Copyright (c) Meta Platforms, Inc. and affiliates.
 *
 * This source code is licensed under the MIT license found in the
 * LICENSE file in the root directory of this source tree.
 */var U;function z(){if(U)return _;U=1;var u=D();function i(e,r){return e===r&&(e!==0||1/e===1/r)||e!==e&&r!==r}var f=typeof Object.is=="function"?Object.is:i,S=u.useState,m=u.useEffect,v=u.useLayoutEffect,p=u.useDebugValue;function h(e,r){var n=r(),o=S({inst:{value:n,getSnapshot:r}}),t=o[0].inst,d=o[1];return v(function(){t.value=n,t.getSnapshot=r,l(t)&&d({inst:t})},[e,n,r]),m(function(){return l(t)&&d({inst:t}),e(function(){l(t)&&d({inst:t})})},[e]),p(n),n}function l(e){var r=e.getSnapshot;e=e.value;try{var n=r();return!f(e,n)}catch{return!0}}function a(e,r){return r()}var c=typeof window>"u"||typeof window.document>"u"||typeof window.document.createElement>"u"?a:h;return _.useSyncExternalStore=u.useSyncExternalStore!==void 0?u.useSyncExternalStore:c,_}var V;function M(){return V||(V=1,j.exports=z()),j.exports}/**
 * @license React
 * use-sync-external-store-shim/with-selector.production.js
 *
 * Copyright (c) Meta Platforms, Inc. and affiliates.
 *
 * This source code is licensed under the MIT license found in the
 * LICENSE file in the root directory of this source tree.
 */var q;function I(){if(q)return R;q=1;var u=D(),i=M();function f(a,c){return a===c&&(a!==0||1/a===1/c)||a!==a&&c!==c}var S=typeof Object.is=="function"?Object.is:f,m=i.useSyncExternalStore,v=u.useRef,p=u.useEffect,h=u.useMemo,l=u.useDebugValue;return R.useSyncExternalStoreWithSelector=function(a,c,e,r,n){var o=v(null);if(o.current===null){var t={hasValue:!1,value:null};o.current=t}else t=o.current;o=h(function(){function g(s){if(!x){if(x=!0,b=s,s=r(s),n!==void 0&&t.hasValue){var y=t.value;if(n(y,s))return E=y}return E=s}if(y=E,S(b,s))return y;var O=r(s);return n!==void 0&&n(y,O)?(b=s,y):(b=s,E=O)}var x=!1,b,E,L=e===void 0?null:e;return[function(){return g(c())},L===null?void 0:function(){return g(L())}]},[c,e,r,n]);var d=m(a,o[0],o[1]);return p(function(){t.hasValue=!0,t.value=d},[d]),l(d),d},R}var k;function A(){return k||(k=1,w.exports=I()),w.exports}var C=A();const $=W(C);var G=async(u,i={})=>{Array.isArray(i)&&(i=i[0]);const f=document.createElement("a");let S=u;"body"in u&&(S=await(async function(p,h){const l=p.getReader(),a=new ReadableStream({start:r=>(async function n(){return l.read().then(({done:o,value:t})=>{if(!o)return r.enqueue(t),n();r.close()})})()}),c=new Response(a),e=await c.blob();return l.releaseLock(),new Blob([e],{type:h})})(u.body,u.headers.get("content-type"))),f.download=i.fileName||"Untitled",f.href=URL.createObjectURL(await S);const m=()=>{typeof v=="function"&&v()},v=i.legacySetup&&i.legacySetup(m,()=>v(reject),f);return f.addEventListener("click",()=>{setTimeout(()=>URL.revokeObjectURL(f.href),3e4),m()}),f.click(),null};const B=Object.freeze(Object.defineProperty({__proto__:null,default:G},Symbol.toStringTag,{value:"Module"}));export{B as f,M as r,$ as u,C as w};
